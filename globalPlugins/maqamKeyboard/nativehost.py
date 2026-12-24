# -*- coding: UTF-8 -*-
"""Maqamusic's native audio host — runs in a SEPARATE PROCESS.

Why a separate process?
-----------------------
1. SAFETY. This add-on runs inside NVDA. If a VST plug-in crashes — and plug-ins
   crash — an in-process host would take the screen reader down with it, leaving
   a blind user with no way to use their computer. Out here, a crash kills only
   this helper; NVDA keeps talking and Maqamusic falls back to its own engine.

2. BITNESS. A child process can be started with whichever interpreter matches
   the plug-ins, so 32-bit VST2 plug-ins stay reachable from 64-bit NVDA by
   pointing Maqamusic at a 32-bit python.exe.

3. ROBUSTNESS. A wedged plug-in can be killed and the helper relaunched without
   touching NVDA.

The BASS libraries ship inside this add-on (globalPlugins/maqamKeyboard/native).
BASS is proprietary and free for non-commercial use; see THIRD_PARTY_LICENSES.txt
at the add-on root. This helper loads them at run time.

Protocol: one JSON object per line on stdin, one JSON object per line on stdout.

Standalone: imports nothing from the add-on, so it can be run directly:
    python nativehost.py --selftest
"""

import json
import os
import sys

try:
    import ctypes
    from ctypes import (c_int, c_uint, c_float, c_void_p, c_char_p, c_wchar_p,
                        byref)
    _HAVE_CTYPES = True
except Exception:
    ctypes = None
    _HAVE_CTYPES = False


# ---------------------------------------------------------------------------
# Constants (BASS / BASSMIDI / BASS_VST)
# ---------------------------------------------------------------------------

BASS_SAMPLE_FLOAT   = 256
BASS_STREAM_DECODE  = 0x200000
BASS_UNICODE        = 0x80000000
BASS_DEVICE_DEFAULT = -1

BASS_ATTRIB_FREQ = 1
BASS_ATTRIB_VOL  = 2
BASS_ATTRIB_PAN  = 3

# BASS global config options (BASS_SetConfig) — used to cut latency right down.
BASS_CONFIG_BUFFER       = 0     # playback buffer length, ms
BASS_CONFIG_UPDATEPERIOD = 1     # how often BASS fills the buffer, ms
BASS_CONFIG_UPDATETHREADS = 24   # number of update threads
BASS_CONFIG_DEV_BUFFER   = 27    # device output buffer, ms (WASAPI/low-latency)
BASS_CONFIG_DEV_PERIOD   = 28    # device update period, ms

# How many MIDI channels we rotate through so overlapping notes can each hold
# their OWN pitch bend (a maqam quarter tone). Channel 9 is GM percussion, so we
# skip it for melodic voices. Without per-voice channels, a new note's bend
# overwrites the bend of notes still sounding — which makes microtonal notes
# (e.g. Rast's half-flat third) play as the plain equal-tempered pitch.
_VST_POLY_CHANNELS = [c for c in range(16) if c != 9]
# Wide enough for both the microtone (a quarter tone) AND the live pitch wheel,
# which can reach the user's bend range (up to 12 semitones). Resolution at 12
# semitones is still ~0.0015 of a semitone, far finer than the ear.
_VST_BEND_SEMIS = 12

# MIDI event types (BASSMIDI + BASS_VST_ProcessEvent share these numbers)
MIDI_EVENT_NOTE       = 1
MIDI_EVENT_PROGRAM    = 2
MIDI_EVENT_PITCH      = 4
MIDI_EVENT_PITCHRANGE = 5
MIDI_EVENT_MODULATION = 11
MIDI_EVENT_VOLUME     = 12
MIDI_EVENT_PAN        = 13
MIDI_EVENT_EXPRESSION = 14
MIDI_EVENT_SUSTAIN    = 15
MIDI_EVENT_NOTESOFF   = 21
MIDI_EVENT_REVERB     = 27
MIDI_EVENT_CHORUS     = 28

BASS_VST_KEEP_CHANS      = 0x00000001
BASS_VST_ERROR_NOINPUTS  = 3000   # no inputs → it's an instrument, not an effect

# DX8 effects built into core BASS — used to give any VST instrument a real
# reverb on its output, regardless of whether the plug-in itself supports one.
BASS_FX_DX8_REVERB = 8


if _HAVE_CTYPES:
    class BASS_DX8_REVERB(ctypes.Structure):
        _fields_ = [
            ("fInGain", ctypes.c_float),          # dB, -96..0
            ("fReverbMix", ctypes.c_float),       # dB, -96..0 (0 = full wet)
            ("fReverbTime", ctypes.c_float),      # ms, 0.001..3000
            ("fHighFreqRTRatio", ctypes.c_float), # 0.001..0.999
        ]
else:
    BASS_DX8_REVERB = None


def _lo_hi(a, b):
    """MAKEWORD(a, b): low byte a, high byte b — the encoding ProcessEvent wants."""
    return (int(a) & 0xFF) | ((int(b) & 0xFF) << 8)


def dll_bitness(path):
    """Return 32, 64, or 0 (unknown) for a Windows DLL by reading its PE header
    directly — no BASS, no external module, works anywhere. This is how we decide
    whether a plug-in needs the 64-bit host or the 32-bit bridge."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"MZ":
                return 0
            f.seek(0x3C)
            pe_off = int.from_bytes(f.read(4), "little")
            f.seek(pe_off)
            if f.read(4) != b"PE\x00\x00":
                return 0
            machine = int.from_bytes(f.read(2), "little")
    except Exception:
        return 0
    if machine == 0x8664:      # IMAGE_FILE_MACHINE_AMD64
        return 64
    if machine == 0x014C:      # IMAGE_FILE_MACHINE_I386
        return 32
    if machine == 0xAA64:      # ARM64 — treat as "64-bit world"
        return 64
    return 0


if _HAVE_CTYPES:
    class BASS_VST_PARAM_INFO(ctypes.Structure):
        # matches bass_vst.h exactly
        _fields_ = [
            ("name", ctypes.c_char * 16),
            ("unit", ctypes.c_char * 16),
            ("display", ctypes.c_char * 16),
            ("defaultValue", ctypes.c_float),
        ]

    class BASS_VST_INFO(ctypes.Structure):
        _fields_ = [
            ("channelHandle", ctypes.c_uint),
            ("uniqueID", ctypes.c_uint),
            ("effectName", ctypes.c_char * 80),
            ("effectVersion", ctypes.c_uint),
            ("effectVstVersion", ctypes.c_uint),
            ("hostVstVersion", ctypes.c_uint),
            ("productName", ctypes.c_char * 80),
            ("vendorName", ctypes.c_char * 80),
            ("vendorVersion", ctypes.c_uint),
            ("chansIn", ctypes.c_uint),
            ("chansOut", ctypes.c_uint),
            ("initialDelay", ctypes.c_uint),
            ("hasEditor", ctypes.c_uint),
            ("editorWidth", ctypes.c_uint),
            ("editorHeight", ctypes.c_uint),
            ("aeffect", ctypes.c_void_p),
            ("isInstrument", ctypes.c_uint),
            ("dspHandle", ctypes.c_uint),
        ]
else:
    BASS_VST_PARAM_INFO = None
    BASS_VST_INFO = None


class NativeEngine(object):
    """Wraps BASS + BASSMIDI + BASS_VST and drives VST instruments/effects.

    A loaded instrument becomes a BASS stream we play; notes are triggered with
    BASS_VST_ProcessEvent. Effects attach to that stream (or the shared output)
    with BASS_VST_ChannelSetDSP, so a whole effect chain sits in front of the
    speakers as in a DAW.
    """

    def __init__(self):
        self.bass = None
        self.bassmidi = None
        self.bassvst = None
        self.ready = False
        self.error = ""
        self.search_paths = []
        self._vst = {}     # vid -> {"h", "info", "fx":[fxid], }
        self._fx = {}      # fxid -> {"host", "chan", "vsth"}
        self._next_id = 1
        self._sample_rate = 44100

    # -- discovery -------------------------------------------------------
    def candidate_dirs(self, extra=None):
        dirs = []
        if extra:
            dirs.extend([d for d in extra if d])
        here = os.path.dirname(os.path.abspath(__file__))
        # Load the DLL set that matches THIS interpreter's bitness. A 32-bit host
        # must load 32-bit BASS from native32/; a 64-bit host loads native/.
        my_bits = 64 if _HAVE_CTYPES and ctypes.sizeof(ctypes.c_void_p) == 8 else 32
        if my_bits == 32:
            dirs.append(os.path.join(here, "native32"))
        dirs.append(os.path.join(here, "native"))
        dirs.append(here)
        for env in ("MAQAMUSIC_NATIVE_DIR", "BASS_DIR"):
            v = os.environ.get(env)
            if v:
                dirs.append(v)
        return [d for d in dirs if d and os.path.isdir(d)]

    def _try_load(self, dirname, filename):
        path = os.path.join(dirname, filename)
        if not os.path.isfile(path):
            return None
        try:
            try:
                os.add_dll_directory(dirname)
            except Exception:
                pass
            return ctypes.CDLL(path)
        except Exception:
            return None

    def load(self, extra_dirs=None):
        if not _HAVE_CTYPES:
            self.error = "ctypes unavailable"
            return self.status()
        dirs = self.candidate_dirs(extra_dirs)
        self.search_paths = dirs
        for d in dirs:
            b = self._try_load(d, "bass.dll")
            if b is None:
                continue
            self.bass = b
            self.bassmidi = self._try_load(d, "bassmidi.dll")
            self.bassvst = self._try_load(d, "bass_vst.dll")
            break
        if self.bass is None:
            self.error = ("bass.dll not found. Looked in: %s"
                          % (", ".join(dirs) if dirs else "(no folders)"))
            return self.status()
        try:
            self._declare()
            # Cut latency hard BEFORE init. BASS defaults to a ~500 ms buffer with
            # a 100 ms update period, which feels very sluggish when playing live.
            # A small buffer + short update period makes notes sound promptly.
            try:
                self.bass.BASS_SetConfig(BASS_CONFIG_DEV_PERIOD, 5)
                self.bass.BASS_SetConfig(BASS_CONFIG_DEV_BUFFER, 30)
                self.bass.BASS_SetConfig(BASS_CONFIG_UPDATEPERIOD, 5)
                self.bass.BASS_SetConfig(BASS_CONFIG_BUFFER, 40)
            except Exception:
                pass
            if not self.bass.BASS_Init(BASS_DEVICE_DEFAULT, self._sample_rate,
                                       0, 0, None):
                code = self.bass.BASS_ErrorGetCode()
                if code != 14:   # 14 = already initialised, fine
                    self.error = "BASS_Init failed (code %d)" % code
                    return self.status()
            self.ready = True
        except Exception as e:
            self.error = "initialising BASS: %s" % e
        return self.status()

    def _declare(self):
        b = self.bass
        b.BASS_Init.argtypes = [c_int, c_uint, c_uint, c_void_p, c_void_p]
        b.BASS_Init.restype = c_int
        try:
            b.BASS_SetConfig.argtypes = [c_uint, c_uint]
            b.BASS_SetConfig.restype = c_int
        except Exception:
            pass
        b.BASS_ErrorGetCode.restype = c_int
        b.BASS_Free.restype = c_int
        b.BASS_ChannelPlay.argtypes = [c_uint, c_int]
        b.BASS_ChannelPlay.restype = c_int
        b.BASS_ChannelStop.argtypes = [c_uint]
        b.BASS_ChannelStop.restype = c_int
        b.BASS_StreamFree.argtypes = [c_uint]
        b.BASS_StreamFree.restype = c_int
        b.BASS_ChannelSetAttribute.argtypes = [c_uint, c_uint, c_float]
        b.BASS_ChannelSetAttribute.restype = c_int
        try:
            b.BASS_ChannelSetFX.argtypes = [c_uint, c_uint, c_int]
            b.BASS_ChannelSetFX.restype = c_uint
            b.BASS_ChannelRemoveFX.argtypes = [c_uint, c_uint]
            b.BASS_ChannelRemoveFX.restype = c_int
            b.BASS_FXSetParameters.argtypes = [c_uint, c_void_p]
            b.BASS_FXSetParameters.restype = c_int
        except Exception:
            pass
        if self.bassvst is not None:
            v = self.bassvst
            v.BASS_VST_ChannelCreate.argtypes = [c_uint, c_uint, c_wchar_p, c_uint]
            v.BASS_VST_ChannelCreate.restype = c_uint
            v.BASS_VST_ChannelSetDSP.argtypes = [c_uint, c_wchar_p, c_uint, c_int]
            v.BASS_VST_ChannelSetDSP.restype = c_uint
            v.BASS_VST_ChannelRemoveDSP.argtypes = [c_uint, c_uint]
            v.BASS_VST_ChannelRemoveDSP.restype = c_int
            v.BASS_VST_ChannelFree.argtypes = [c_uint]
            v.BASS_VST_ChannelFree.restype = c_int
            v.BASS_VST_GetParamCount.argtypes = [c_uint]
            v.BASS_VST_GetParamCount.restype = c_int
            v.BASS_VST_GetParam.argtypes = [c_uint, c_int]
            v.BASS_VST_GetParam.restype = c_float
            v.BASS_VST_SetParam.argtypes = [c_uint, c_int, c_float]
            v.BASS_VST_SetParam.restype = c_int
            v.BASS_VST_GetParamInfo.argtypes = [c_uint, c_int,
                                                ctypes.POINTER(BASS_VST_PARAM_INFO)]
            v.BASS_VST_GetParamInfo.restype = c_int
            v.BASS_VST_GetInfo.argtypes = [c_uint, ctypes.POINTER(BASS_VST_INFO)]
            v.BASS_VST_GetInfo.restype = c_int
            v.BASS_VST_ProcessEvent.argtypes = [c_uint, c_uint, c_uint, c_uint]
            v.BASS_VST_ProcessEvent.restype = c_int
            v.BASS_VST_GetProgramCount.argtypes = [c_uint]
            v.BASS_VST_GetProgramCount.restype = c_int
            v.BASS_VST_SetProgram.argtypes = [c_uint, c_int]
            v.BASS_VST_SetProgram.restype = c_int
            v.BASS_VST_GetProgramName.argtypes = [c_uint, c_int]
            v.BASS_VST_GetProgramName.restype = c_char_p
            v.BASS_VST_SetBypass.argtypes = [c_uint, c_int]
            v.BASS_VST_SetBypass.restype = c_int
            v.BASS_VST_Resume.argtypes = [c_uint]
            v.BASS_VST_Resume.restype = c_int

    def status(self):
        return {
            "ready": bool(self.ready),
            "bass": self.bass is not None,
            "bassmidi": self.bassmidi is not None,
            "bassvst": self.bassvst is not None,
            "error": self.error,
            "searched": self.search_paths,
            "bits": 64 if _HAVE_CTYPES and ctypes.sizeof(ctypes.c_void_p) == 8 else 32,
        }

    def _err(self):
        try:
            return self.bass.BASS_ErrorGetCode()
        except Exception:
            return -1

    # -- scanning --------------------------------------------------------
    def scan_vst(self, folder):
        out = []
        if not folder or not os.path.isdir(folder):
            return out
        for root, dirs, files in os.walk(folder):
            if root[len(folder):].count(os.sep) > 3:
                dirs[:] = []
                continue
            for fn in files:
                low = fn.lower()
                if low.endswith(".dll") or low.endswith(".vst3"):
                    out.append(os.path.join(root, fn))
        out.sort()
        return out

    def probe_vst(self, path):
        """Determine whether a DLL is a VST, its name, and whether it's an
        instrument — without committing to playing it."""
        if not self.ready or self.bassvst is None:
            return {"ok": False, "error": "BASS_VST unavailable"}
        if not os.path.isfile(path):
            return {"ok": False, "error": "not found"}
        try:
            vh = self.bassvst.BASS_VST_ChannelSetDSP(0, path, BASS_UNICODE, 0)
            if vh:
                info = BASS_VST_INFO()
                nm = ""
                is_inst = 0
                if self.bassvst.BASS_VST_GetInfo(vh, byref(info)):
                    nm = info.effectName.decode("utf-8", "replace")
                    is_inst = int(info.isInstrument)
                self.bassvst.BASS_VST_ChannelRemoveDSP(0, vh)
                return {"ok": True, "name": nm or os.path.basename(path),
                        "instrument": bool(is_inst), "vst": True}
            code = self._err()
            if code == BASS_VST_ERROR_NOINPUTS:
                return {"ok": True, "name": os.path.basename(path),
                        "instrument": True, "vst": True}
            return {"ok": False, "error": "not a usable VST (code %d)" % code}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- instruments -----------------------------------------------------
    def vst_load_instrument(self, path):
        if not self.ready or self.bassvst is None:
            return {"ok": False, "error": "BASS_VST is not available"}
        if not os.path.isfile(path):
            return {"ok": False, "error": "plug-in not found: %s" % path}
        try:
            h = self.bassvst.BASS_VST_ChannelCreate(
                self._sample_rate, 2, path, BASS_UNICODE | BASS_SAMPLE_FLOAT)
            if not h:
                code = self._err()
                hint = ""
                if code == 2:
                    hint = (" — this looks like an effect, not an instrument; "
                            "add it to the effects chain instead")
                return {"ok": False,
                        "error": "could not load (code %d)%s" % (code, hint)}
            vid = self._next_id
            self._next_id += 1
            info = self._read_info(h)
            # per-instrument voice state: a rotating channel pool so overlapping
            # notes each keep their own pitch bend, plus a map from (channel,key)
            # so note-off releases exactly the voice that was started.
            self._vst[vid] = {"h": h, "info": info, "fx": [],
                              "rr": 0, "voices": {}, "vol": 1.0}
            # give EVERY melodic channel the same wide bend range up front, so a
            # per-note cents offset always lands, whichever channel it uses
            for ch in _VST_POLY_CHANNELS:
                self._set_bend_range(h, ch, _VST_BEND_SEMIS)
            self.bass.BASS_ChannelPlay(h, 0)
            return {"ok": True, "id": vid, "info": info,
                    "params": self.vst_params(vid),
                    "programs": self.vst_program_names(vid)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _read_info(self, h):
        d = {"name": "", "vendor": "", "product": "", "instrument": False,
             "hasEditor": False, "programCount": 0, "uniqueID": 0}
        try:
            info = BASS_VST_INFO()
            if self.bassvst.BASS_VST_GetInfo(h, byref(info)):
                d["name"] = info.effectName.decode("utf-8", "replace")
                d["vendor"] = info.vendorName.decode("utf-8", "replace")
                d["product"] = info.productName.decode("utf-8", "replace")
                d["instrument"] = bool(info.isInstrument)
                d["hasEditor"] = bool(info.hasEditor)
                d["uniqueID"] = int(info.uniqueID)
        except Exception:
            pass
        try:
            d["programCount"] = max(0, self.bassvst.BASS_VST_GetProgramCount(h))
        except Exception:
            pass
        return d

    # -- parameters ------------------------------------------------------
    def _params_for(self, h):
        out = []
        try:
            n = self.bassvst.BASS_VST_GetParamCount(h)
            for i in range(max(0, n)):
                val = float(self.bassvst.BASS_VST_GetParam(h, i))
                name = unit = disp = ""
                try:
                    pi = BASS_VST_PARAM_INFO()
                    if self.bassvst.BASS_VST_GetParamInfo(h, i, byref(pi)):
                        name = pi.name.decode("utf-8", "replace").strip()
                        unit = pi.unit.decode("utf-8", "replace").strip()
                        disp = pi.display.decode("utf-8", "replace").strip()
                except Exception:
                    pass
                out.append({"index": i,
                            "name": name or ("Parameter %d" % (i + 1)),
                            "unit": unit, "display": disp, "value": val})
        except Exception:
            pass
        return out

    def vst_params(self, vid):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return []
        return self._params_for(rec["h"])

    def vst_set_param(self, vid, index, value):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            v = max(0.0, min(1.0, float(value)))
            self.bassvst.BASS_VST_SetParam(rec["h"], int(index), v)
            return {"ok": True, "value": v}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- programs (presets) ---------------------------------------------
    def vst_program_names(self, vid):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return []
        h = rec["h"]
        out = []
        try:
            n = self.bassvst.BASS_VST_GetProgramCount(h)
            for i in range(max(0, n)):
                nm = self.bassvst.BASS_VST_GetProgramName(h, i)
                out.append(nm.decode("utf-8", "replace") if nm
                           else "Program %d" % (i + 1))
        except Exception:
            pass
        return out

    def vst_set_program(self, vid, index):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            ok = self.bassvst.BASS_VST_SetProgram(rec["h"], int(index))
            return {"ok": bool(ok), "params": self.vst_params(vid)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- playing (microtonal) -------------------------------------------
    def _set_bend_range(self, h, midi_ch, semitones):
        try:
            self.bassvst.BASS_VST_ProcessEvent(h, int(midi_ch),
                                               MIDI_EVENT_PITCHRANGE,
                                               int(semitones))
        except Exception:
            pass

    def vst_note(self, vid, note, velocity, midi_ch=0, cents=0.0):
        """Play (velocity>0) or release (velocity==0) a note. Each sounding note
        gets its OWN MIDI channel so its pitch bend (the maqam quarter tone) is
        independent of every other note. This is what makes Rast's half-flat
        third actually play as a half-flat instead of the plain key."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        h = rec["h"]
        voices = rec["voices"]
        try:
            note = int(note)
            if not velocity:
                # release: find the channel(s) this note is sounding on
                entry = voices.pop(note, None)
                if entry is None:
                    self.bassvst.BASS_VST_ProcessEvent(
                        h, 0, MIDI_EVENT_NOTE, _lo_hi(note, 0))
                    return {"ok": True}
                entries = entry if isinstance(entry, list) else [entry]
                for ch, _bc in entries:
                    self.bassvst.BASS_VST_ProcessEvent(
                        h, ch, MIDI_EVENT_NOTE, _lo_hi(note, 0))
                return {"ok": True}
            # note-on: pick a channel that has NO sounding voice, so we never
            # reset the pitch bend of a note still ringing (which would shift a
            # held note — a drone or a sustained tone). Only if every channel is
            # busy do we fall back to the rotation.
            busy = set()
            for entry in voices.values():
                for c, _bc in (entry if isinstance(entry, list) else [entry]):
                    busy.add(c)
            ch = None
            n = len(_VST_POLY_CHANNELS)
            for k in range(n):
                cand = _VST_POLY_CHANNELS[(rec["rr"] + k) % n]
                if cand not in busy:
                    ch = cand
                    rec["rr"] = (rec["rr"] + k + 1) % n
                    break
            if ch is None:                     # all channels busy: reuse oldest
                ch = _VST_POLY_CHANNELS[rec["rr"] % n]
                rec["rr"] = (rec["rr"] + 1) % n
            # combined bend = this note's microtone + the live pitch wheel, both
            # expressed through the one channel pitch-bend. Storing the base cents
            # lets the wheel re-bend this voice later without losing the microtone.
            base_cents = float(cents)
            wheel_semis = float(rec.get("wheel", 0.0))
            total_cents = base_cents + wheel_semis * 100.0
            frac = max(-1.0, min(1.0, total_cents / (100.0 * _VST_BEND_SEMIS)))
            bend = int(round(8192 + frac * 8191))
            self.bassvst.BASS_VST_ProcessEvent(h, ch, MIDI_EVENT_PITCH,
                                               max(0, min(16383, bend)))
            self.bassvst.BASS_VST_ProcessEvent(
                h, ch, MIDI_EVENT_NOTE, _lo_hi(note, int(velocity)))
            # remember channel + base cents per voice, for note-off and for the
            # wheel to re-bend. A repeated note-on of the same pitch stacks voices.
            entry = (ch, base_cents)
            if note in voices:
                prev = voices[note]
                voices[note] = (prev if isinstance(prev, list) else [prev]) + [entry]
            else:
                voices[note] = entry
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_program_change(self, vid, program, midi_ch=0):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            self.bassvst.BASS_VST_ProcessEvent(rec["h"], int(midi_ch),
                                               MIDI_EVENT_PROGRAM, int(program))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_cc(self, vid, controller, value, midi_ch=0):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        ev = {7: MIDI_EVENT_VOLUME, 10: MIDI_EVENT_PAN, 11: MIDI_EVENT_EXPRESSION,
              1: MIDI_EVENT_MODULATION, 64: MIDI_EVENT_SUSTAIN,
              91: MIDI_EVENT_REVERB, 93: MIDI_EVENT_CHORUS}.get(int(controller))
        if ev is None:
            return {"ok": False, "error": "unsupported controller"}
        try:
            self.bassvst.BASS_VST_ProcessEvent(rec["h"], int(midi_ch), ev,
                                               int(value))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_all_notes_off(self, vid, midi_ch=0):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            # always clear every melodic channel — voices are spread across them
            for ch in _VST_POLY_CHANNELS:
                self.bassvst.BASS_VST_ProcessEvent(rec["h"], ch,
                                                   MIDI_EVENT_NOTESOFF, 0)
            rec["voices"] = {}
            rec["rr"] = 0
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_pitch_wheel(self, vid, semitones):
        """The live pitch wheel (arrow-key bend): bend every sounding voice by
        `semitones`, ON TOP OF each note's own microtone. We recompute each
        channel's combined bend = its stored base cents + the wheel, so the
        quarter tone is preserved while the wheel slides."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            rec["wheel"] = float(semitones)
            wheel_cents = float(semitones) * 100.0
            for entry in rec["voices"].values():
                entries = entry if isinstance(entry, list) else [entry]
                for ch, base_cents in entries:
                    total = base_cents + wheel_cents
                    frac = max(-1.0, min(1.0, total / (100.0 * _VST_BEND_SEMIS)))
                    bend = int(round(8192 + frac * 8191))
                    self.bassvst.BASS_VST_ProcessEvent(
                        rec["h"], ch, MIDI_EVENT_PITCH, max(0, min(16383, bend)))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_set_volume(self, vid, vol):
        rec = self._vst.get(vid)
        if not rec:
            return {"ok": False}
        try:
            self.bass.BASS_ChannelSetAttribute(rec["h"], BASS_ATTRIB_VOL,
                                               max(0.0, min(1.0, float(vol))))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_set_pan(self, vid, pan):
        rec = self._vst.get(vid)
        if not rec:
            return {"ok": False}
        try:
            self.bass.BASS_ChannelSetAttribute(rec["h"], BASS_ATTRIB_PAN,
                                               max(-1.0, min(1.0, float(pan))))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_reverb(self, vid, amount):
        """Apply a real reverb to the instrument's OUTPUT using BASS's built-in
        DX8 reverb — so reverb works even when the plug-in has none of its own.
        amount is 0..1 (0 removes it)."""
        rec = self._vst.get(vid)
        if not rec:
            return {"ok": False}
        h = rec["h"]
        try:
            amt = max(0.0, min(1.0, float(amount)))
            fx = rec.get("reverb_fx", 0)
            if amt <= 0.0:
                if fx:
                    self.bass.BASS_ChannelRemoveFX(h, fx)
                    rec["reverb_fx"] = 0
                return {"ok": True, "amount": 0.0}
            if not fx:
                fx = self.bass.BASS_ChannelSetFX(h, BASS_FX_DX8_REVERB, 0)
                if not fx:
                    return {"ok": False,
                            "error": "could not create reverb (code %d)"
                            % self._err()}
                rec["reverb_fx"] = fx
            # map amount to musically useful reverb: more mix + longer tail
            p = BASS_DX8_REVERB()
            p.fInGain = 0.0
            p.fReverbMix = -96.0 + amt * 90.0      # -96 (dry) .. -6 dB (wet)
            p.fReverbTime = 200.0 + amt * 1600.0   # 0.2 .. 1.8 s
            p.fHighFreqRTRatio = 0.001
            self.bass.BASS_FXSetParameters(fx, ctypes.byref(p))
            return {"ok": True, "amount": amt}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- effects chain ---------------------------------------------------
    def fx_add(self, path, host_vid=0, priority=0):
        if not self.ready or self.bassvst is None:
            return {"ok": False, "error": "BASS_VST unavailable"}
        if not os.path.isfile(path):
            return {"ok": False, "error": "effect not found"}
        chan = 0
        if host_vid:
            rec = self._vst.get(host_vid)
            if not rec:
                return {"ok": False, "error": "no such instrument"}
            chan = rec["h"]
        try:
            vh = self.bassvst.BASS_VST_ChannelSetDSP(chan, path, BASS_UNICODE,
                                                     int(priority))
            if not vh:
                return {"ok": False,
                        "error": "could not attach effect (code %d)" % self._err()}
            fxid = self._next_id
            self._next_id += 1
            info = self._read_info(vh)
            self._fx[fxid] = {"host": host_vid, "chan": chan, "vsth": vh}
            if host_vid:
                self._vst[host_vid]["fx"].append(fxid)
            return {"ok": True, "id": fxid, "info": info,
                    "params": self._params_for(vh)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def fx_params(self, fxid):
        rec = self._fx.get(fxid)
        if not rec:
            return {"ok": False, "params": []}
        return {"ok": True, "params": self._params_for(rec["vsth"])}

    def fx_set_param(self, fxid, index, value):
        rec = self._fx.get(fxid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            v = max(0.0, min(1.0, float(value)))
            self.bassvst.BASS_VST_SetParam(rec["vsth"], int(index), v)
            return {"ok": True, "value": v}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def fx_bypass(self, fxid, state):
        rec = self._fx.get(fxid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            self.bassvst.BASS_VST_SetBypass(rec["vsth"], 1 if state else 0)
            return {"ok": True, "bypassed": bool(state)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def fx_remove(self, fxid):
        rec = self._fx.pop(fxid, None)
        if not rec or self.bassvst is None:
            return {"ok": True}
        try:
            self.bassvst.BASS_VST_ChannelRemoveDSP(rec["chan"], rec["vsth"])
        except Exception:
            pass
        host = rec.get("host")
        if host and host in self._vst:
            try:
                self._vst[host]["fx"].remove(fxid)
            except ValueError:
                pass
        return {"ok": True}

    # -- lifecycle -------------------------------------------------------
    def vst_free(self, vid):
        rec = self._vst.pop(vid, None)
        if not rec:
            return {"ok": True}
        for fxid in list(rec.get("fx", [])):
            self.fx_remove(fxid)
        if self.bassvst is not None:
            try:
                self.bassvst.BASS_VST_ChannelFree(rec["h"])
            except Exception:
                pass
        return {"ok": True}

    def shutdown(self):
        for fxid in list(self._fx):
            self.fx_remove(fxid)
        for vid in list(self._vst):
            self.vst_free(vid)
        if self.bass is not None and self.ready:
            try:
                self.bass.BASS_Free()
            except Exception:
                pass
        self.ready = False


# ---------------------------------------------------------------------------
# Request loop
# ---------------------------------------------------------------------------

def handle(engine, msg):
    cmd = msg.get("cmd")
    if cmd == "ping":
        return {"ok": True, "pong": True}
    if cmd == "load":
        return {"ok": True, "status": engine.load(msg.get("dirs"))}
    if cmd == "status":
        return {"ok": True, "status": engine.status()}
    if cmd == "dll_bitness":
        return {"ok": True, "bitness": dll_bitness(msg.get("path", ""))}
    if cmd == "scan_vst":
        return {"ok": True, "plugins": engine.scan_vst(msg.get("folder"))}
    if cmd == "probe_vst":
        return engine.probe_vst(msg.get("path"))
    if cmd == "vst_load":
        return engine.vst_load_instrument(msg.get("path"))
    if cmd == "vst_params":
        return {"ok": True, "params": engine.vst_params(msg.get("id"))}
    if cmd == "vst_set":
        return engine.vst_set_param(msg.get("id"), msg.get("index"),
                                    msg.get("value"))
    if cmd == "vst_programs":
        return {"ok": True, "programs": engine.vst_program_names(msg.get("id"))}
    if cmd == "vst_set_program":
        return engine.vst_set_program(msg.get("id"), msg.get("index"))
    if cmd == "vst_note":
        return engine.vst_note(msg.get("id"), msg.get("note"),
                               msg.get("velocity", 100),
                               msg.get("ch", 0), msg.get("cents", 0.0))
    if cmd == "vst_program_change":
        return engine.vst_program_change(msg.get("id"), msg.get("program"),
                                         msg.get("ch", 0))
    if cmd == "vst_cc":
        return engine.vst_cc(msg.get("id"), msg.get("controller"),
                             msg.get("value"), msg.get("ch", 0))
    if cmd == "vst_all_notes_off":
        return engine.vst_all_notes_off(msg.get("id"), msg.get("ch", 0))
    if cmd == "vst_volume":
        return engine.vst_set_volume(msg.get("id"), msg.get("value"))
    if cmd == "vst_pan":
        return engine.vst_set_pan(msg.get("id"), msg.get("value"))
    if cmd == "vst_reverb":
        return engine.vst_reverb(msg.get("id"), msg.get("value"))
    if cmd == "vst_pitch_wheel":
        return engine.vst_pitch_wheel(msg.get("id"), msg.get("semitones"))
    if cmd == "vst_free":
        return engine.vst_free(msg.get("id"))
    if cmd == "fx_add":
        return engine.fx_add(msg.get("path"), msg.get("host", 0),
                             msg.get("priority", 0))
    if cmd == "fx_params":
        return engine.fx_params(msg.get("id"))
    if cmd == "fx_set":
        return engine.fx_set_param(msg.get("id"), msg.get("index"),
                                   msg.get("value"))
    if cmd == "fx_bypass":
        return engine.fx_bypass(msg.get("id"), msg.get("state"))
    if cmd == "fx_remove":
        return engine.fx_remove(msg.get("id"))
    if cmd == "quit":
        engine.shutdown()
        return {"ok": True, "bye": True}
    return {"ok": False, "error": "unknown command %r" % cmd}


def main():
    if "--selftest" in sys.argv:
        e = NativeEngine()
        st = e.load()
        print(json.dumps({"selftest": True, "status": st}, indent=2))
        return 0
    engine = NativeEngine()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            resp = {"ok": False, "error": "bad json: %s" % e}
        else:
            try:
                resp = handle(engine, msg)
            except Exception as e:
                resp = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
            if msg.get("cmd") == "quit":
                out.write(json.dumps(resp) + "\n")
                out.flush()
                break
        out.write(json.dumps(resp) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
