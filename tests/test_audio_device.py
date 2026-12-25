# -*- coding: utf-8 -*-
"""The waveOut buffers against an imitation driver."""
import ctypes

import pytest

import audioout


class FakeWinmm(object):
    def __init__(self):
        self.opened = self.closed = 0
        self.queue = []
        self.broken = 0
        self.no_device = False
        self.stuck = False
        self.prepared = set()

    def waveOutOpen(self, ph, *_a):
        if self.no_device:
            return 2
        self.opened += 1
        ph._obj.value = 0x7FFF00000000 + self.opened     # a real 64-bit handle
        return 0

    def waveOutPrepareHeader(self, h, p, size):
        self.prepared.add(ctypes.addressof(p._obj))
        return 0

    def waveOutUnprepareHeader(self, h, p, size):
        if self.stuck:
            return 33                                    # WAVERR_STILLPLAYING
        self.prepared.discard(ctypes.addressof(p._obj))
        return 0

    def waveOutWrite(self, h, p, size):
        if self.broken:
            return self.broken
        self.queue.append(p._obj)
        return 0

    def waveOutReset(self, h):
        for hdr in self.queue:
            hdr.dwFlags |= 1
        self.queue = []
        return 0

    def waveOutClose(self, h):
        self.closed += 1
        return 0

    def play_one(self):
        self.queue.pop(0).dwFlags |= 1


@pytest.fixture
def dev():
    now = [0.0]
    d = audioout.WaveOutDevice(FakeWinmm(), 44100, 64, 4, clock=lambda: now[0])
    d.now = now
    d.open()
    return d


def test_structures_match_64_bit_windows():
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(audioout.WAVEHDR) == 48
        assert audioout.WAVEHDR.dwFlags.offset == 24
    assert audioout.WAVEFORMATEX.cbSize.offset == 16


def test_buffers_go_round(dev):
    assert dev.free() == [0, 1, 2, 3]
    for i in range(4):
        assert dev.write(i, b"\1" * 256)
    assert dev.free() == [] and dev.in_flight() == 4
    dev._mm.play_one()
    assert dev.free() == [0]
    assert ctypes.string_at(dev._hdrs[0].lpData, 4) == b"\1" * 4


@pytest.mark.parametrize("code", [5, 6])
def test_a_lost_device_is_opened_again(dev, code):
    mm = dev._mm
    dev.write(0, b"")
    mm.broken = code
    assert not dev.write(1, b"")
    mm.no_device = True
    assert not dev.ready()              # nothing to open yet
    assert mm.closed == 1 and not mm.prepared
    mm.broken, mm.no_device = 0, False
    assert not dev.ready()              # not hammered: once a second
    dev.now[0] += 1.1
    assert dev.ready() and dev.write(0, b"")


def test_a_device_that_stops_silently_is_opened_again(dev):
    dev.write(0, b"")
    dev.free()
    dev.now[0] += 1
    assert dev.ready() and dev._mm.opened == 1
    dev.now[0] += 5
    assert dev.ready() and dev._mm.opened == 2


def test_a_healthy_device_is_left_alone(dev):
    for i in range(50):
        dev.write(i % 4, b"")
        dev.now[0] += 1.0
        dev._mm.play_one()
        dev.free()
        assert dev.ready()
    assert dev._mm.opened == 1


def test_memory_the_driver_still_owns_is_kept(dev):
    dev._mm.stuck = True
    dev.write(0, b"")
    dev.close()
    assert len(dev._kept) == 4
    dev.close()                         # twice is harmless
    assert dev._mm.closed == 1


def test_silence_and_level():
    st = audioout.OutputStage(1.0)
    import array
    out = array.array("h", st.finish([0.5] * 8, [-0.5] * 8))
    assert list(out[:2]) == [16383, -16383] and len(out) == 16
