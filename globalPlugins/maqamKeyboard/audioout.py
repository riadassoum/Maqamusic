# -*- coding: UTF-8 -*-
"""The last stage of both pure-Python engines: a block of float samples in, sound
out. The built-in mixer and the SoundFont engine share it.

OutputStage   effects rack, master volume, limiter, conversion to 16 bit
WaveOutDevice the Windows waveOut buffers, and getting the sound back when the
              device goes away (headphones unplugged, driver restarted, resume)
"""

import array as _arraymod
import time

try:
    import ctypes
except Exception:       # pragma: no cover - no ctypes, no audio
    ctypes = None

WHDR_DONE = 0x00000001


# ---------------------------------------------------------------------------
# Float block -> 16-bit stereo
# ---------------------------------------------------------------------------

class OutputStage(object):
    """Applies the user's effects rack, the master volume and a limiter.

    Volume changes glide across one block, because a step in level is itself a
    click. The limiter leaves everything below full scale untouched; it only turns
    the whole mix down while a pile of notes would otherwise be chopped off
    square, which is heard as crackling."""

    CEILING = 0.98
    ATTACK = 48             # samples (about 1 ms) taken to turn down

    def __init__(self, master=0.9, period=512):
        self.master = master
        self._period = float(period)    # frames in which 8% of a limit is let go
        self._gain = None       # what the previous block ended on
        self._limit = 1.0
        self.rack = None

    def set_rack(self, rack):
        """Use an fx.Rack on the live sound, or None for no effects."""
        if rack is not None:
            rack.reset()
        self.rack = rack

    def finish(self, left, right):
        """Turn two lists of floats into interleaved 16-bit bytes. `right` may be
        the same list as `left` for a mono block. The lists may be modified."""
        rack = self.rack
        if rack is not None and rack.enabled and rack.has_any():
            if right is left:
                right = list(left)
            try:
                rack.process_stereo(left, right)
            except Exception:
                self.rack = None        # an effect must never take the sound away
        master = self.master
        peak = max(max(left), -min(left))
        if right is not left:
            peak = max(peak, max(right), -min(right))
        peak *= master
        want = self.CEILING / peak if peak > self.CEILING else 1.0
        limit = self._limit
        if want < limit:
            limit = want
        else:
            part = len(left) / self._period
            limit = min(want, limit + (1.0 - limit) * (1.0 - 0.92 ** part) + 1e-4 * part)
        self._limit = limit
        end = master * limit
        start = self._gain if self._gain is not None else end
        self._gain = end
        n = len(left)
        out = _arraymod.array("h", bytes(4 * n))
        if start == end and peak <= self.CEILING:
            k = end * 32767.0
            li = [int(s * k) for s in left]
            out[0::2] = _arraymod.array("h", li)
            out[1::2] = out[0::2] if right is left else \
                _arraymod.array("h", [int(s * k) for s in right])
            return out.tobytes()
        ramp = self.ATTACK if end < start and limit < 1.0 else n
        ramp = min(ramp, n)
        step = (end - start) / ramp
        g = start
        top = self.CEILING
        j = 0
        for i in range(n):
            if i < ramp:
                g += step
            else:
                g = end
            l = left[i] * g
            r = right[i] * g
            # while still turning down, a peak may stick out for a millisecond
            if l > top: l = top
            elif l < -top: l = -top
            if r > top: r = top
            elif r < -top: r = -top
            out[j] = int(l * 32767)
            out[j + 1] = int(r * 32767)
            j += 2
        return out.tobytes()


# ---------------------------------------------------------------------------
# waveOut
# ---------------------------------------------------------------------------

if ctypes is not None:
    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", ctypes.c_uint16), ("nChannels", ctypes.c_uint16),
            ("nSamplesPerSec", ctypes.c_uint32), ("nAvgBytesPerSec", ctypes.c_uint32),
            ("nBlockAlign", ctypes.c_uint16), ("wBitsPerSample", ctypes.c_uint16),
            ("cbSize", ctypes.c_uint16)]

    class WAVEHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_void_p), ("dwBufferLength", ctypes.c_uint32),
            ("dwBytesRecorded", ctypes.c_uint32), ("dwUser", ctypes.c_void_p),
            ("dwFlags", ctypes.c_uint32), ("dwLoops", ctypes.c_uint32),
            ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


def bind_winmm(winmm):
    """Declare argtypes/restype. Without them 64-bit Python truncates pointers to
    32 bits and waveOut silently fails."""
    handle, hdr, uint = ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint
    winmm.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), uint,
                                  ctypes.POINTER(WAVEFORMATEX), ctypes.c_void_p,
                                  ctypes.c_void_p, ctypes.c_uint32]
    for name in ("waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite"):
        getattr(winmm, name).argtypes = [handle, hdr, uint]
    for name in ("waveOutReset", "waveOutClose"):
        getattr(winmm, name).argtypes = [handle]
    for name in ("waveOutOpen", "waveOutPrepareHeader", "waveOutUnprepareHeader",
                 "waveOutWrite", "waveOutReset", "waveOutClose"):
        getattr(winmm, name).restype = uint


def raise_thread_priority():
    """Give the calling thread time-critical priority (best effort)."""
    try:
        k = ctypes.WinDLL("kernel32")
        # a handle is pointer-sized; undeclared, it would be cut to 32 bits
        k.GetCurrentThread.restype = ctypes.c_void_p
        k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k.SetThreadPriority(k.GetCurrentThread(), 15)
    except Exception:
        pass


class Depth(object):
    """How many buffers to keep queued: as few as will do on this computer. It
    starts low and goes up when the device ran dry twice within ten seconds."""

    def __init__(self, start, most, step=2, clock=time.monotonic):
        self.now, self._most, self._step, self._clock = start, most, step, clock
        self._seen, self._gaps = 0, []

    def look(self, device):
        if device.ran_dry <= self._seen:
            self._seen = device.ran_dry
            return self.now
        self._seen = device.ran_dry
        t = self._clock()
        self._gaps = [g for g in self._gaps if t - g < 10.0] + [t]
        if len(self._gaps) >= 2:
            self._gaps = []
            self.now = min(self._most, self.now + self._step)
        return self.now


class WaveOutDevice(object):
    """A pool of waveOut buffers on the default device. Everything after open()
    is called from the audio thread only, until that thread has ended."""

    RETRY_SECONDS = 1.0
    STALL_SECONDS = 3.0     # queued sound that never finishes: the device is dead
    _GONE = (5, 6)          # MMSYSERR_INVALHANDLE, MMSYSERR_NODRIVER

    def __init__(self, winmm, rate, frames, count, channels=2, clock=time.monotonic):
        self._mm = winmm
        self._rate = rate
        self._channels = channels
        self._count = count
        self.nbytes = frames * channels * 2
        self._clock = clock
        self._h = None
        self._hdrs = []
        self._data = []
        self._kept = []         # buffers a driver would not hand back
        self._failures = 0
        self._last_done = clock()
        self._last_flight = 0
        self._next_try = 0.0
        self.ran_dry = 0        # times everything queued had been played: a gap was heard

    def open(self):
        fmt = WAVEFORMATEX()
        fmt.wFormatTag = 1
        fmt.nChannels = self._channels
        fmt.nSamplesPerSec = self._rate
        fmt.wBitsPerSample = 16
        fmt.nBlockAlign = self._channels * 2
        fmt.nAvgBytesPerSec = self._rate * fmt.nBlockAlign
        h = ctypes.c_void_p()
        res = self._mm.waveOutOpen(ctypes.byref(h), 0xFFFFFFFF, ctypes.byref(fmt),
                                   None, None, 0)
        if res != 0:
            raise RuntimeError("waveOutOpen failed: %d" % res)
        self._h = h
        self._hdrs, self._data = [], []
        for _ in range(self._count):
            data = ctypes.create_string_buffer(self.nbytes)
            hdr = WAVEHDR()
            hdr.lpData = ctypes.addressof(data)
            hdr.dwBufferLength = self.nbytes
            res = self._mm.waveOutPrepareHeader(h, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if res != 0:
                self.close()
                raise RuntimeError("waveOutPrepareHeader failed: %d" % res)
            hdr.dwFlags |= WHDR_DONE        # free, so the audio thread fills it
            self._data.append(data)
            self._hdrs.append(hdr)
        self._failures = 0
        self._last_flight = 0
        self._last_done = self._clock()

    def free(self):
        """Indexes of the buffers the driver is not using."""
        idx = [i for i, h in enumerate(self._hdrs) if h.dwFlags & WHDR_DONE]
        flight = len(self._hdrs) - len(idx)
        now = self._clock()
        if flight == 0 and self._last_flight > 0:
            self.ran_dry += 1
        if flight == 0 or flight < self._last_flight:
            self._last_done = now
        self._last_flight = flight
        return idx

    def rest(self):
        """Nothing is played for now, so that what runs out is not a gap."""
        self.free()
        self.ran_dry = 0

    def in_flight(self):
        return sum(1 for h in self._hdrs if not h.dwFlags & WHDR_DONE)

    def write(self, i, block):
        """Queue one block. False if the device refused it."""
        hdr = self._hdrs[i]
        ctypes.memmove(self._data[i], block, min(len(block), self.nbytes))
        hdr.dwFlags &= ~WHDR_DONE           # the driver sets it again when played
        res = self._mm.waveOutWrite(self._h, ctypes.byref(hdr), ctypes.sizeof(hdr))
        if res == 0:
            self._failures = 0
            self._last_flight += 1
            return True
        hdr.dwFlags |= WHDR_DONE
        self._failures += 50 if res in self._GONE else 1
        return False

    def ready(self):
        """True while the device works. When it has gone, closes it and tries the
        (possibly new) default device again once a second."""
        if self._h is not None:
            stalled = (self._last_flight > 0
                       and self._clock() - self._last_done > self.STALL_SECONDS)
            if self._failures < 50 and not stalled:
                return True
            self.close()
            self._next_try = 0.0
        now = self._clock()
        if now < self._next_try:
            return False
        self._next_try = now + self.RETRY_SECONDS
        try:
            self.open()
            return True
        except Exception:
            return False

    def close(self):
        h, self._h = self._h, None
        if h is None:
            return
        try:
            self._mm.waveOutReset(h)
            for hdr, data in zip(self._hdrs, self._data):
                if self._mm.waveOutUnprepareHeader(h, ctypes.byref(hdr),
                                                   ctypes.sizeof(hdr)) != 0:
                    # still the driver's: freeing it now could crash NVDA
                    self._kept.append((hdr, data))
            self._mm.waveOutClose(h)
        except Exception:
            self._kept.extend(zip(self._hdrs, self._data))
        self._hdrs, self._data = [], []
