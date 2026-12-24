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

# Callbacks of devices that Windows would not close. Windows may still call them,
# so they must never be garbage-collected, or it would jump into freed memory.
_undead_callbacks = []


def _mm_error_text(winmm, code):
    """Turn a winmm error code into readable text, so a failure to open a MIDI
    keyboard tells the user WHY (device busy, already in use, no driver, ...)
    instead of just failing silently."""
    try:
        buf = ctypes.create_unicode_buffer(256)
        if winmm.midiInGetErrorTextW(int(code), buf, 256) == 0 and buf.value:
            return buf.value
    except Exception:
        pass
    return "MIDI error %s" % code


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

    # DWORD_PTR is a pointer-SIZED UNSIGNED INTEGER, not a pointer. This matters:
    # the MIDI message bytes arrive packed into dwParam1 as an integer. If we
    # declare it as c_void_p, ctypes hands us a pointer object (and None when the
    # value is 0), so the message is mangled or silently dropped — which is why
    # hardware keyboards appeared to do nothing. Use an integer type.
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        DWORD_PTR = ctypes.c_uint64
    else:
        DWORD_PTR = ctypes.c_uint32

    # the C callback signature:
    #   void CALLBACK MidiInProc(HMIDIIN, UINT wMsg, DWORD_PTR dwInstance,
    #                            DWORD_PTR dwParam1, DWORD_PTR dwParam2)
    # WINFUNCTYPE only exists on Windows; guard so the module imports anywhere.
    if hasattr(ctypes, "WINFUNCTYPE"):
        _CALLBACK_TYPE = ctypes.WINFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_uint,
            DWORD_PTR, DWORD_PTR, DWORD_PTR)
    else:
        _CALLBACK_TYPE = None
else:
    _CALLBACK_TYPE = None
    DWORD_PTR = None


class MidiInput(object):
    def __init__(self, on_note_on=None, on_note_off=None,
                 on_control=None, on_pitchbend=None, on_program=None,
                 on_lost=None):
        self.on_note_on = on_note_on
        self.on_note_off = on_note_off
        self.on_control = on_control        # (controller, value)
        self.on_pitchbend = on_pitchbend    # (value -1.0..1.0)
        self.on_program = on_program        # (program 0..127)
        # (device name), called on a worker thread when the keyboard is unplugged
        self.on_lost = on_lost
        self._held = set()                  # keys down now, to release on close
        self._closing = threading.Event()   # stops the unplug watcher
        self.available = _HAVE_CTYPES
        self._winmm = None
        self._handle = None
        self._cb = None
        self._lock = threading.Lock()
        self._open_index = None
        self.last_error = ""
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
        # midiInOpen(&handle, deviceID, callback, callbackInstance, flags).
        # The callback must be passed as the real WINFUNCTYPE (declared here), not
        # cast through c_void_p, and the instance argument is a DWORD_PTR integer.
        w.midiInOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                 _CALLBACK_TYPE, DWORD_PTR, ctypes.c_uint]
        w.midiInOpen.restype = ctypes.c_uint
        w.midiInStart.argtypes = [ctypes.c_void_p]
        w.midiInStart.restype = ctypes.c_uint
        w.midiInStop.argtypes = [ctypes.c_void_p]
        w.midiInStop.restype = ctypes.c_uint
        w.midiInReset.argtypes = [ctypes.c_void_p]
        w.midiInReset.restype = ctypes.c_uint
        w.midiInClose.argtypes = [ctypes.c_void_p]
        w.midiInClose.restype = ctypes.c_uint
        try:
            w.midiInGetErrorTextW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p,
                                              ctypes.c_uint]
            w.midiInGetErrorTextW.restype = ctypes.c_uint
        except Exception:
            pass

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
        # low 24 bits. dwParam1 is now an INTEGER (DWORD_PTR), so this is a plain
        # mask — the old code guarded with `if dwParam1 else 0`, which turned a
        # legitimate message into 0 whenever ctypes handed back a falsy pointer,
        # silently swallowing notes.
        if wMsg != MIM_DATA:
            return
        try:
            msg = int(dwParam1) & 0xFFFFFF
        except Exception:
            return
        status = msg & 0xF0
        data1 = (msg >> 8) & 0x7F
        data2 = (msg >> 16) & 0x7F
        if status == 0x90 and data2 > 0:  # note-on (velocity > 0)
            self._held.add(data1)
            if self.on_note_on:
                try:
                    self.on_note_on(data1, data2)
                except Exception:
                    pass
        elif status == 0x80 or (status == 0x90 and data2 == 0):  # note-off
            self._held.discard(data1)
            if self.on_note_off:
                try:
                    self.on_note_off(data1)
                except Exception:
                    pass
        elif status == 0xB0 and data1 in (120, 123):  # all sound / notes off
            self._release_held()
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
        """Open and start a MIDI input device by index. Returns True on success.
        On failure, self.last_error explains why (winmm error text), so the user
        gets a real reason instead of a bare "could not open"."""
        self.last_error = ""
        if not self.available or self._winmm is None or _CALLBACK_TYPE is None:
            self.last_error = "MIDI input is not available on this system"
            return False
        self.close()
        try:
            # IMPORTANT: keep a reference to the callback object on self. If it is
            # garbage-collected while the device is open, Windows calls into freed
            # memory (a crash) — or, more often, the callback simply stops firing
            # and the keyboard appears dead.
            self._cb = _CALLBACK_TYPE(self._callback)
            h = ctypes.c_void_p()
            # pass the callback OBJECT (its type is declared in argtypes); the old
            # code cast it through c_void_p, which is not a reliable way to hand a
            # ctypes callback to Windows.
            res = self._winmm.midiInOpen(ctypes.byref(h), int(index),
                                         self._cb, 0, CALLBACK_FUNCTION)
            if res != 0:
                self.last_error = _mm_error_text(self._winmm, res)
                self._cb = None
                return False
            self._handle = h
            res = self._winmm.midiInStart(h)
            if res != 0:
                self.last_error = _mm_error_text(self._winmm, res)
                self.close()
                return False
            self._open_index = index
            self._closing = threading.Event()
            threading.Thread(target=self._watch,
                             args=(self._closing, self.list_devices(), int(index)),
                             daemon=True).start()
            return True
        except Exception as e:
            self.last_error = str(e)
            self.close()
            return False

    WATCH_SECONDS = 2.0

    def _watch(self, closing, devices, index):
        """Notice the keyboard being unplugged. Windows does not say so: the
        messages simply stop, keys that were down ring for ever, and the add-on
        went on believing it was connected."""
        name = devices[index] if index < len(devices) else ""
        while not closing.wait(self.WATCH_SECONDS):
            if self.list_devices().count(name) >= devices.count(name):
                continue
            if closing.is_set():
                return
            self.close()
            if self.on_lost:
                try:
                    self.on_lost(name)
                except Exception:
                    pass
            return

    def _release_held(self):
        held, self._held = self._held, set()
        for note in held:
            if self.on_note_off:
                try:
                    self.on_note_off(note)
                except Exception:
                    pass

    def close(self):
        # take the handle first and call Windows outside the lock: midiInClose
        # can wait for a callback, or for a driver that has lost its device
        with self._lock:
            handle, self._handle = self._handle, None
            cb, self._cb = self._cb, None
            self._open_index = None
            self._closing.set()
        if handle is None or self._winmm is None:
            return
        res = 1
        try:
            self._winmm.midiInStop(handle)
            self._winmm.midiInReset(handle)
            res = self._winmm.midiInClose(handle)
        except Exception:
            pass
        if res != 0 and cb is not None:
            _undead_callbacks.append(cb)
        # a key still down when the cable is pulled never sends its note-off;
        # lift the pedal too, or the released notes would go on under it
        self._release_held()
        if self.on_control:
            try:
                self.on_control(64, 0)
            except Exception:
                pass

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
    if not scale_freqs or freq <= 0:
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
