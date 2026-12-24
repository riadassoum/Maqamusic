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

Protocol: one UTF-8 JSON object per line on stdin, one per line on stdout. A
request that carries an "id_" gets exactly one reply with the same "id_". A request
without one is fire and forget (live notes) and is never answered.

Threads: BASS_VST wants every call for a plug-in on the thread that created it,
and plug-ins expect that thread to pump window messages. So the main thread owns
BASS and the message pump, and a small reader thread only queues requests.

Standalone: imports nothing from the add-on, so it can be run directly:
    python nativehost.py --selftest
"""

import base64
import collections
import json
import os
import sys
import threading
import time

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
BASS_CONFIG_DEV_PERIOD   = 53    # device update period, ms

# How many MIDI channels we rotate through so overlapping notes can each hold
# their OWN pitch bend (a maqam quarter tone). Channel 9 is GM percussion, so we
# skip it for melodic voices. Without per-voice channels, a new note's bend
# overwrites the bend of notes still sounding — which makes microtonal notes
# (e.g. Rast's half-flat third) play as the plain equal-tempered pitch.
_VST_POLY_CHANNELS = [c for c in range(16) if c != 9]
# The bend range we ask for, and assume. Two semitones is what a plug-in uses when
# nobody tells it otherwise, and many VST2 instruments ignore the request to change
# it: scaling for a wider range there would shrink every quarter tone to almost
# nothing. A wider range can be chosen for an instrument known to follow it.
_VST_BEND_SEMIS = 2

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
MIDI_EVENT_SOUNDOFF   = 16
MIDI_EVENT_NOTESOFF   = 18
MIDI_EVENT_REVERB     = 23
MIDI_EVENT_CHORUS     = 24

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


def _param_info(raw):
    """(name, unit, display) from a buffer BASS_VST_GetParamInfo has written into.
    The caller filled it with 0xAA, so the last changed byte tells the layout."""
    raw = bytes(raw)
    used = len(raw.rstrip(b"\xaa"))
    size = 24 if 72 < used <= 76 else 16

    def text(i):
        part = raw[i * size:(i + 1) * size].split(b"\0")[0]
        return part.decode("utf-8", "replace").strip()
    return text(0), text(1), text(2)


# BASS error codes a user can do something about.
_LOAD_ERRORS = {
    2: "Windows could not open the file; it may need another file that is not "
       "installed",
    41: "it is not a VST2 plug-in that this helper can use",
    3001: "it is an effect, not an instrument",
}


def _load_error(code):
    return "%s (code %d)" % (_LOAD_ERRORS.get(code, "the plug-in would not load"),
                             code)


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
            raw = f.read(4)
            if len(raw) < 4:
                return 0
            f.seek(int.from_bytes(raw, "little"))
            if f.read(4) != b"PE\x00\x00":
                return 0
            machine = int.from_bytes(f.read(2), "little")
    except Exception:
        return 0
    if machine == 0x8664:      # IMAGE_FILE_MACHINE_AMD64
        return 64
    if machine == 0x014C:      # IMAGE_FILE_MACHINE_I386
        return 32
    # ARM64 and anything else: neither helper can load it, so say "unknown"
    return 0


if _HAVE_CTYPES:
    # BASS_VST_GetParamInfo fills three fixed text fields and a float. The current
    # DLLs use 24 bytes a field, older ones 16, and some clear a reserved tail as
    # well, so it gets a generous buffer and _param_info works out the layout.
    BASS_VST_PARAM_INFO = ctypes.c_ubyte * 512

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
        self.device = BASS_DEVICE_DEFAULT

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
            if not self.bass.BASS_Init(self.device, self._sample_rate,
                                       0, 0, None):
                code = self.bass.BASS_ErrorGetCode()
                if code != 14:   # 14 = already initialised, fine
                    if code in (3, 23):
                        self.error = "no sound device is available (code %d)" % code
                    else:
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
            v.BASS_VST_GetParamInfo.argtypes = [c_uint, c_int, c_void_p]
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
            v.BASS_VST_GetProgram.argtypes = [c_uint]
            v.BASS_VST_GetProgram.restype = c_int
            v.BASS_VST_GetChunk.argtypes = [c_uint, c_int, ctypes.POINTER(c_uint)]
            v.BASS_VST_GetChunk.restype = c_void_p
            v.BASS_VST_SetChunk.argtypes = [c_uint, c_int, c_char_p, c_uint]
            v.BASS_VST_SetChunk.restype = c_int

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
            return {"ok": False, "error": _load_error(code)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- instruments -----------------------------------------------------
    def vst_load_instrument(self, path, replace=None):
        """Load an instrument. `replace` names one to free, but only once the new
        one has loaded, so a failed load never costs the user a working sound."""
        if not self.ready or self.bassvst is None:
            return {"ok": False, "error": "BASS_VST is not available"}
        if not os.path.isfile(path):
            return {"ok": False, "error": "plug-in not found: %s" % path}
        try:
            h = self.bassvst.BASS_VST_ChannelCreate(
                self._sample_rate, 2, path, BASS_UNICODE | BASS_SAMPLE_FLOAT)
            if not h:
                return {"ok": False, "error": _load_error(self._err())}
            vid = self._next_id
            self._next_id += 1
            info = self._read_info(h)
            # per-instrument voice state. "voices" maps a voice id to its
            # (channel, key, cents); "free" holds the channels with no sounding
            # voice, longest-silent first, so a fading note is re-bent last.
            self._vst[vid] = {"h": h, "info": info, "fx": [],
                              "voices": collections.OrderedDict(),
                              "free": collections.deque(_VST_POLY_CHANNELS),
                              "wheel": 0.0, "range": _VST_BEND_SEMIS}
            # give EVERY melodic channel the same wide bend range up front, so a
            # per-note cents offset always lands, whichever channel it uses
            for ch in _VST_POLY_CHANNELS:
                self._set_bend_range(h, ch, _VST_BEND_SEMIS)
            self.bass.BASS_ChannelPlay(h, 0)
            if replace is not None:
                self.vst_free(replace)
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
    def _param(self, h, i):
        val = float(self.bassvst.BASS_VST_GetParam(h, i))
        name = unit = disp = ""
        try:
            raw = BASS_VST_PARAM_INFO(*([0xAA] * 512))
            if self.bassvst.BASS_VST_GetParamInfo(h, i, raw):
                name, unit, disp = _param_info(raw)
        except Exception:
            pass
        return {"index": i, "name": name or ("Parameter %d" % (i + 1)),
                "unit": unit, "display": disp, "value": val}

    def _params_for(self, h):
        out = []
        try:
            for i in range(max(0, self.bassvst.BASS_VST_GetParamCount(h))):
                out.append(self._param(h, i))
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
            return {"ok": True, "param": self._param(rec["h"], int(index))}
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

    def _event(self, h, ch, event, param):
        return self.bassvst.BASS_VST_ProcessEvent(h, ch, event, param)

    def _bend(self, rec, ch, cents):
        """Set a channel's pitch: a note's own cents plus the live wheel."""
        total = cents + rec["wheel"] * 100.0
        frac = max(-1.0, min(1.0, total / (100.0 * rec["range"])))
        self._event(rec["h"], ch, MIDI_EVENT_PITCH,
                    max(0, min(16383, int(round(8192 + frac * 8192)))))

    def _release(self, rec, voice):
        entry = rec["voices"].pop(voice, None)
        if entry is not None:
            ch, key, _cents = entry
            self._event(rec["h"], ch, MIDI_EVENT_NOTE, _lo_hi(key, 0))
            rec["free"].append(ch)

    def vst_note(self, vid, note, velocity, midi_ch=0, cents=0.0, voice=None):
        """Play (velocity>0) or release (velocity==0) a note. Each sounding note
        gets its OWN MIDI channel so its pitch bend (the maqam quarter tone) is
        independent of every other note. This is what makes Rast's half-flat
        third actually play as a half-flat instead of the plain key.

        `voice` says WHICH note is meant: E half-flat and E are the same MIDI key,
        so the key alone cannot tell them apart. Without one, the key is used."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            note = int(note)
            if voice is None:
                voice = ("key", note)
            # a repeated note-on replaces the sounding voice; it must not stack
            self._release(rec, voice)
            if not velocity:
                return {"ok": True}
            if not rec["free"]:                 # every channel busy: end the oldest
                self._release(rec, next(iter(rec["voices"])))
            ch = rec["free"].popleft()
            rec["voices"][voice] = (ch, note, float(cents))
            self._bend(rec, ch, float(cents))
            self._event(rec["h"], ch, MIDI_EVENT_NOTE,
                        _lo_hi(note, max(1, min(127, int(velocity)))))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_bend_range(self, vid, semitones):
        """The pitch-bend range this instrument uses, in semitones."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        rec["range"] = max(1, min(96, int(semitones)))
        for ch in _VST_POLY_CHANNELS:
            self._set_bend_range(rec["h"], ch, rec["range"])
        for ch, _key, cents in rec["voices"].values():
            self._bend(rec, ch, cents)
        return {"ok": True, "range": rec["range"]}

    def _channels(self, midi_ch):
        """Notes are spread over many channels, so a message for "the instrument"
        (no channel given) has to reach all of them."""
        return list(range(16)) if midi_ch is None else [int(midi_ch) & 15]

    def vst_program_change(self, vid, program, midi_ch=None):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            for ch in self._channels(midi_ch):
                self._event(rec["h"], ch, MIDI_EVENT_PROGRAM, int(program))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_cc(self, vid, controller, value, midi_ch=None):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        ev = {7: MIDI_EVENT_VOLUME, 10: MIDI_EVENT_PAN, 11: MIDI_EVENT_EXPRESSION,
              1: MIDI_EVENT_MODULATION, 64: MIDI_EVENT_SUSTAIN,
              91: MIDI_EVENT_REVERB, 93: MIDI_EVENT_CHORUS}.get(int(controller))
        if ev is None:
            return {"ok": False, "error": "unsupported controller"}
        try:
            for ch in self._channels(midi_ch):
                self._event(rec["h"], ch, ev, max(0, min(127, int(value))))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_all_notes_off(self, vid):
        """Silence the instrument: release every voice we know of, lift the
        sustain pedal, and tell all sixteen channels to stop, tails included."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            for voice in list(rec["voices"]):
                self._release(rec, voice)
            for ch in range(16):
                self._event(rec["h"], ch, MIDI_EVENT_SUSTAIN, 0)
                self._event(rec["h"], ch, MIDI_EVENT_NOTESOFF, 0)
                self._event(rec["h"], ch, MIDI_EVENT_SOUNDOFF, 0)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_pitch_wheel(self, vid, semitones):
        """The live pitch wheel (arrow-key bend): bend every sounding voice by
        `semitones`, ON TOP OF each note's own microtone, so the quarter tone is
        preserved while the wheel slides."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False}
        try:
            rec["wheel"] = float(semitones)
            for ch, _key, cents in rec["voices"].values():
                self._bend(rec, ch, cents)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -- whole sound: save and restore -----------------------------------
    def vst_get_state(self, vid):
        """Everything needed to bring this exact sound back: the plug-in's own
        data block when it offers one, otherwise its preset and every control."""
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False, "error": "no such instrument"}
        h = rec["h"]
        try:
            state = {"uid": rec["info"].get("uniqueID", 0),
                     "name": rec["info"].get("name", ""),
                     "program": self.bassvst.BASS_VST_GetProgram(h),
                     "range": rec["range"]}
            size = c_uint(0)
            ptr = self.bassvst.BASS_VST_GetChunk(h, 0, byref(size))
            if ptr and size.value:
                state["chunk"] = base64.b64encode(
                    ctypes.string_at(ptr, size.value)).decode("ascii")
            else:
                state["params"] = [
                    float(self.bassvst.BASS_VST_GetParam(h, i))
                    for i in range(max(0, self.bassvst.BASS_VST_GetParamCount(h)))]
            return {"ok": True, "state": state}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def vst_set_state(self, vid, state):
        rec = self._vst.get(vid)
        if not rec or self.bassvst is None:
            return {"ok": False, "error": "no such instrument"}
        h = rec["h"]
        try:
            if state.get("uid") != rec["info"].get("uniqueID", 0):
                return {"ok": False,
                        "error": "this sound belongs to another instrument"}
            self.vst_all_notes_off(vid)
            if state.get("chunk"):
                data = base64.b64decode(state["chunk"])
                if not self.bassvst.BASS_VST_SetChunk(h, 0, data, len(data)):
                    return {"ok": False, "error": "the plug-in refused the sound"}
            else:
                self.bassvst.BASS_VST_SetProgram(h, int(state.get("program", 0)))
                for i, value in enumerate(state.get("params") or []):
                    self.bassvst.BASS_VST_SetParam(h, i, float(value))
            self.vst_bend_range(vid, state.get("range", _VST_BEND_SEMIS))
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
        # an effect works on an instrument's output; alone it would load, report
        # success and change nothing
        rec = self._vst.get(host_vid)
        if not rec:
            return {"ok": False, "error": "load an instrument first"}
        chan = rec["h"]
        try:
            vh = self.bassvst.BASS_VST_ChannelSetDSP(chan, path, BASS_UNICODE,
                                                     int(priority))
            if not vh:
                return {"ok": False,
                        "error": _load_error(self._err())}
            fxid = self._next_id
            self._next_id += 1
            info = self._read_info(vh)
            self._fx[fxid] = {"host": host_vid, "chan": chan, "vsth": vh}
            rec["fx"].append(fxid)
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
            return {"ok": True, "param": self._param(rec["vsth"], int(index))}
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
        return engine.vst_load_instrument(msg.get("path"), msg.get("replace"))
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
                               msg.get("ch", 0), msg.get("cents", 0.0),
                               msg.get("voice"))
    if cmd == "vst_program_change":
        return engine.vst_program_change(msg.get("id"), msg.get("program"),
                                         msg.get("ch"))
    if cmd == "vst_cc":
        return engine.vst_cc(msg.get("id"), msg.get("controller"),
                             msg.get("value"), msg.get("ch"))
    if cmd == "vst_all_notes_off":
        return engine.vst_all_notes_off(msg.get("id"))
    if cmd == "vst_bend_range":
        return engine.vst_bend_range(msg.get("id"), msg.get("semitones"))
    if cmd == "vst_get_state":
        return engine.vst_get_state(msg.get("id"))
    if cmd == "vst_set_state":
        return engine.vst_set_state(msg.get("id"), msg.get("state") or {})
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


STALE_NOTE_SECONDS = 0.5


def _private_pipes():
    """Take stdin and stdout for ourselves and leave the process with empty ones.
    A plug-in that prints would otherwise write into the middle of our replies."""
    inp, out = os.dup(0), os.dup(1)
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    os.dup2(null, 1)
    os.close(null)
    if os.name == "nt":
        import msvcrt
        k32 = ctypes.windll.kernel32
        k32.SetStdHandle.argtypes = [c_uint, c_void_p]
        k32.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))
        k32.SetStdHandle(0xFFFFFFF5, msvcrt.get_osfhandle(1))
    return os.fdopen(inp, "rb"), os.fdopen(out, "wb")


class _Inbox(object):
    """Requests from the reader thread to the main thread. On Windows, waiting
    also runs the message pump, which plug-in windows and timers depend on."""

    def __init__(self):
        self._items = collections.deque()
        self._cond = threading.Condition()
        self._event = None
        if os.name == "nt" and _HAVE_CTYPES:
            from ctypes import wintypes
            self._user32 = ctypes.windll.user32
            self._msg = wintypes.MSG()
            k32 = ctypes.windll.kernel32
            k32.CreateEventW.restype = c_void_p
            k32.CreateEventW.argtypes = [c_void_p, c_int, c_int, c_wchar_p]
            k32.SetEvent.argtypes = [c_void_p]
            self._set = k32.SetEvent
            self._user32.MsgWaitForMultipleObjects.argtypes = [
                c_uint, c_void_p, c_int, c_uint, c_uint]
            self._event = k32.CreateEventW(None, 0, 0, None)

    def put(self, item):
        with self._cond:
            self._items.append(item)
            self._cond.notify()
        if self._event:
            self._set(self._event)

    def get(self):
        while True:
            if self._event:
                while self._user32.PeekMessageW(byref(self._msg), None, 0, 0, 1):
                    self._user32.TranslateMessage(byref(self._msg))
                    self._user32.DispatchMessageW(byref(self._msg))
            with self._cond:
                if self._items:
                    return self._items.popleft()
                if not self._event:
                    self._cond.wait()
                    continue
            handle = c_void_p(self._event)
            self._user32.MsgWaitForMultipleObjects(1, byref(handle), 0,
                                                   0xFFFFFFFF, 0x04FF)


def _read_requests(stream, inbox):
    try:
        for line in stream:
            if line.strip():
                inbox.put((time.monotonic(), line))
    except Exception:
        pass
    # NVDA is gone or has let go of us. Leave tidily if we can, but leave: a
    # plug-in that hangs must not keep this process alive.
    inbox.put(None)
    timer = threading.Timer(3.0, os._exit, (0,))
    timer.daemon = True
    timer.start()


def serve(engine, stream, out):
    inbox = _Inbox()
    t = threading.Thread(target=_read_requests, args=(stream, inbox))
    t.daemon = True
    t.start()
    while True:
        item = inbox.get()
        if item is None:
            engine.shutdown()
            return
        arrived, line = item
        try:
            msg = json.loads(line.decode("utf-8"))
            if not isinstance(msg, dict):
                raise ValueError("not an object")
        except Exception:
            continue        # nothing to answer: we cannot tell whose request it was
        # Keys pressed while a plug-in was loading must not all sound at once when
        # it is done.
        if (msg.get("cmd") == "vst_note" and msg.get("velocity")
                and time.monotonic() - arrived > STALE_NOTE_SECONDS):
            msg["velocity"] = 0
        try:
            resp = handle(engine, msg)
        except Exception as e:
            resp = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        if msg.get("id_") is not None:
            resp["id_"] = msg["id_"]
            out.write(json.dumps(resp).encode("utf-8") + b"\n")
            out.flush()
        if msg.get("cmd") == "quit":
            return


def main():
    engine = NativeEngine()
    # BASS device 0 is its silent one: it lets the tests run without a sound card
    if os.environ.get("MAQAMUSIC_BASS_DEVICE"):
        engine.device = int(os.environ["MAQAMUSIC_BASS_DEVICE"])
    if "--selftest" in sys.argv:
        print(json.dumps({"selftest": True, "status": engine.load()}, indent=2))
        return 0
    stream, out = _private_pipes()
    if os.name == "nt" and _HAVE_CTYPES:
        # A plug-in with a missing DLL must fail, not put up a box nobody can see.
        ctypes.windll.kernel32.SetErrorMode(0x8007)
        try:
            ctypes.windll.ole32.OleInitialize(None)
        except Exception:
            pass
    try:
        serve(engine, stream, out)
    except OSError:
        pass            # NVDA closed the pipe while we were answering
    # a plug-in's own threads or exit code can hang a normal interpreter exit
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
