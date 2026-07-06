# -*- coding: utf-8 -*-
"""
MIDI keyboard input — scaffolding.

This lets a hardware MIDI keyboard play the Maqam Keyboard. It opens a Windows
MIDI input device through winmm (midiInOpen + a callback) and turns incoming
note-on / note-off messages into calls on a handler the plugin provides.

Status: this is deliberately a first scaffold — device discovery, open/close,
and note-on/off parsing are implemented; finer things (velocity curves, control
changes, pitch-bend from the controller, mapping a MIDI note to the nearest
maqam degree vs. a chromatic mapping) are left as clearly marked TODOs to refine
later. Everything is wrapped so that, on a machine without MIDI or not on
Windows, it simply reports "no devices" and does nothing.

The plugin uses it roughly like:
    midi = MidiInput(on_note_on=cb_on, on_note_off=cb_off)
    names = midi.list_devices()
    midi.open(device_index)
    ...
    midi.close()

The callbacks receive a MIDI note number (0..127) and velocity (0..127). The
plugin decides how that maps to a pitch (e.g. straight frequency, or snapped to
the current maqam).
"""

import threading
import math

try:
    import ctypes
    from ctypes import wintypes
    _HAVE_CTYPES = True
except Exception:
    _HAVE_CTYPES = False


# MIDI input callback message types (from mmsystem.h)
MIM_OPEN = 0x3C1
MIM_CLOSE = 0x3C2
MIM_DATA = 0x3C3
MIM_LONGDATA = 0x3C4
MIM_ERROR = 0x3C5

CALLBACK_FUNCTION = 0x00030000


if _HAVE_CTYPES:
    # MIDIINCAPS structure (for device names)
    class MIDIINCAPS(ctypes.Structure):
        _fields_ = [
            ("wMid", wintypes.WORD),
            ("wPid", wintypes.WORD),
            ("vDriverVersion", wintypes.UINT),
            ("szPname", wintypes.WCHAR * 32),
            ("dwSupport", wintypes.DWORD),
        ]

    # the C callback signature: void CALLBACK(HMIDIIN, UINT, DWORD_PTR, DWORD_PTR, DWORD_PTR)
    # WINFUNCTYPE only exists on Windows; guard so the module imports anywhere.
    if hasattr(ctypes, "WINFUNCTYPE"):
        _CALLBACK_TYPE = ctypes.WINFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    else:
        _CALLBACK_TYPE = None
else:
    _CALLBACK_TYPE = None


class MidiInput(object):
    def __init__(self, on_note_on=None, on_note_off=None,
                 on_control=None, on_pitchbend=None, on_program=None):
        self.on_note_on = on_note_on
        self.on_note_off = on_note_off
        self.on_control = on_control        # (controller, value)
        self.on_pitchbend = on_pitchbend    # (value -1.0..1.0)
        self.on_program = on_program        # (program 0..127)
        self.available = _HAVE_CTYPES
        self._winmm = None
        self._handle = None
        self._cb = None
        self._lock = threading.Lock()
        self._open_index = None
        if _HAVE_CTYPES:
            try:
                self._winmm = ctypes.windll.winmm
                self._bind()
            except Exception:
                self.available = False

    def _bind(self):
        w = self._winmm
        w.midiInGetNumDevs.restype = ctypes.c_uint
        w.midiInGetDevCapsW.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        w.midiInGetDevCapsW.restype = ctypes.c_uint
        w.midiInOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        w.midiInOpen.restype = ctypes.c_uint
        w.midiInStart.argtypes = [ctypes.c_void_p]
        w.midiInStart.restype = ctypes.c_uint
        w.midiInStop.argtypes = [ctypes.c_void_p]
        w.midiInStop.restype = ctypes.c_uint
        w.midiInReset.argtypes = [ctypes.c_void_p]
        w.midiInReset.restype = ctypes.c_uint
        w.midiInClose.argtypes = [ctypes.c_void_p]
        w.midiInClose.restype = ctypes.c_uint

    def list_devices(self):
        """Return a list of MIDI input device names (index = position)."""
        if not self.available or self._winmm is None:
            return []
        names = []
        try:
            n = self._winmm.midiInGetNumDevs()
            for i in range(n):
                caps = MIDIINCAPS()
                res = self._winmm.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps))
                if res == 0:
                    names.append(caps.szPname)
                else:
                    names.append("MIDI device %d" % i)
        except Exception:
            return []
        return names

    def _callback(self, hMidiIn, wMsg, dwInstance, dwParam1, dwParam2):
        # dwParam1 holds the MIDI message bytes (status, data1, data2) in the
        # low 24 bits.
        if wMsg != MIM_DATA:
            return
        try:
            msg = int(dwParam1) & 0xFFFFFF if dwParam1 else 0
        except Exception:
            return
        status = msg & 0xF0
        data1 = (msg >> 8) & 0x7F
        data2 = (msg >> 16) & 0x7F
        if status == 0x90 and data2 > 0:  # note-on (velocity > 0)
            if self.on_note_on:
                try:
                    self.on_note_on(data1, data2)
                except Exception:
                    pass
        elif status == 0x80 or (status == 0x90 and data2 == 0):  # note-off
            if self.on_note_off:
                try:
                    self.on_note_off(data1)
                except Exception:
                    pass
        elif status == 0xB0:  # control change (e.g. sustain pedal CC64, mod CC1)
            if self.on_control:
                try:
                    self.on_control(data1, data2)
                except Exception:
                    pass
        elif status == 0xE0:  # pitch-bend: 14-bit value, centre = 8192
            if self.on_pitchbend:
                value = ((data2 << 7) | data1) - 8192
                norm = value / 8192.0
                if norm > 1.0:
                    norm = 1.0
                elif norm < -1.0:
                    norm = -1.0
                try:
                    self.on_pitchbend(norm)
                except Exception:
                    pass
        elif status == 0xC0:  # program change
            if self.on_program:
                try:
                    self.on_program(data1)
                except Exception:
                    pass

    def open(self, index):
        """Open and start a MIDI input device by index. Returns True on success."""
        if not self.available or self._winmm is None or _CALLBACK_TYPE is None:
            return False
        self.close()
        try:
            self._cb = _CALLBACK_TYPE(self._callback)
            h = ctypes.c_void_p()
            res = self._winmm.midiInOpen(ctypes.byref(h), index,
                                         ctypes.cast(self._cb, ctypes.c_void_p),
                                         None, CALLBACK_FUNCTION)
            if res != 0:
                return False
            self._handle = h
            self._winmm.midiInStart(h)
            self._open_index = index
            return True
        except Exception:
            self._handle = None
            return False

    def close(self):
        with self._lock:
            if self._handle is not None and self._winmm is not None:
                try:
                    self._winmm.midiInStop(self._handle)
                    self._winmm.midiInReset(self._handle)
                    self._winmm.midiInClose(self._handle)
                except Exception:
                    pass
            self._handle = None
            self._open_index = None

    @property
    def is_open(self):
        return self._handle is not None


def midi_note_to_freq(note):
    """Standard equal-tempered frequency of a MIDI note (A4=440)."""
    return 440.0 * (2.0 ** ((note - 69) / 12.0))


def snap_freq_to_scale(freq, scale_freqs):
    """Given a frequency and a sorted list of the current scale's frequencies
    (across a few octaves), return the nearest scale frequency. Used so a piano-
    style MIDI keyboard plays the maqam's notes (including quarter tones) rather
    than equal-tempered semitones. If the list is empty, the frequency is
    returned unchanged."""
    if not scale_freqs:
        return freq
    best = scale_freqs[0]
    best_d = abs(math.log(freq / best)) if best > 0 else 1e9
    for f in scale_freqs:
        if f <= 0:
            continue
        d = abs(math.log(freq / f))
        if d < best_d:
            best_d = d
            best = f
    return best
