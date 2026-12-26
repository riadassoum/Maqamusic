# -*- coding: utf-8 -*-
"""The way of a live note through the real engine, on its silent device: how long
each part takes, what happens under load, and when the engine dies.

These times are honest about the software only. A silent device has no sound
card, so nothing here says what a computer's own sound driver adds."""
import ctypes.util
import os
import sys
import threading
import time

import pytest

import enginelink
import fluidengine
import fluidsynth
import latency
import livesound
import mixer
import sfengine

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ENGINE = os.environ.get("MAQAM_ENGINE") or os.path.join(ROOT, "engine", "build-native", "maqamengine")
FONT = os.path.join(ROOT, "globalPlugins", "maqamKeyboard", "soundfonts", "maqam_gm.sf2")
BLOCK = 480

pytestmark = pytest.mark.skipif(not os.path.isfile(ENGINE), reason="engine has not been built")


def until(what, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def rig(monkeypatch):
    b = livesound.Board()
    monkeypatch.setattr(livesound, "board", lambda: b)
    link = enginelink.EngineLink([ENGINE])
    b.device_params = lambda: {"type": "null", "block": BLOCK}
    b.start(link)
    yield b, link
    b.shutdown()
    link.stop(5.0)


def live_mixer(b):
    m = mixer.Mixer()
    m.available = True
    m._bus = b.bus(m, livesound.MIXER)
    return m


def test_the_board_comes_up_by_itself(rig):
    b, link = rig
    m = live_mixer(b)
    e = sfengine.SFEngine(FONT)
    e.available = True
    assert not b.live and link._process is None         # nothing runs until it is wanted
    first = m.add_voice(220.0, [1], 1.0, True, loop=True)
    assert first in m._voices                           # and the first note is not lost
    assert until(lambda: m._bus.live and e._bus.live), b.last_error
    assert link._process.ring is not None
    v = m.add_voice(330.0, [1], 1.0, True, loop=True)
    h = e.note_on(311.0)
    assert isinstance(v, livesound.RemoteVoice) and isinstance(h[0], livesound.RemoteVoice)
    stat = link.request("live.board", {"o": "stat"})
    assert until(lambda: link.request("live.board", {"o": "stat"}).wait(5)["voices"] >= 2)
    stat.wait(5)
    m.release_voice(v)
    e.note_off(h)
    assert until(lambda: link.request("live.board", {"o": "stat"}).wait(5)["voices"] == 0)


def timed_notes(b, link, m, n, pause):
    link.request("live.board", {"o": "stat"}).wait(5)
    hook = []
    for i in range(n):
        t = time.perf_counter()
        m.add_voice(220.0 + i % 40, [1, 0.5], 0.2, False, amp=0.05)
        hook.append(time.perf_counter() - t)
        time.sleep(pause)
    time.sleep(0.05)
    s = link.request("live.board", {"o": "stat"}).wait(5)
    hook.sort()
    print("\nkey hook %.3f ms median, %.3f ms at 99%%; to the engine at most %.2f ms; "
          "waiting for the block %.2f average, %.2f most; key to callback %.2f average, "
          "%.2f most" % (1000 * hook[n // 2], 1000 * hook[int(n * 0.99)], s["way"]["maxMs"],
                         s["wait"]["ms"], s["wait"]["maxMs"], s["key"]["ms"], s["key"]["maxMs"]))
    return hook, s


def test_a_note_starts_in_the_next_block(rig):
    b, link = rig
    m = live_mixer(b)
    b.hold(True)
    assert until(lambda: m._bus.live)
    hook, s = timed_notes(b, link, m, 300, 0.0071)
    assert s["key"]["n"] == 300 and s["dropped"] == 0
    assert hook[150] < 0.001
    # About half a block of 10 ms; the limits leave room for a shared, busy machine.
    assert s["wait"]["ms"] < 40 and s["key"]["ms"] < 50


def test_a_busy_python_does_not_hold_a_note_up_for_long(rig):
    """Other threads of NVDA compute; the keyboard being on shortens the time each
    of them may keep Python to itself."""
    b, link = rig
    m = live_mixer(b)
    b.hold(True)
    assert sys.getswitchinterval() <= 0.0011
    assert until(lambda: m._bus.live)
    stop = threading.Event()

    def busy():
        x = 0
        while not stop.is_set():
            x = (x * 31 + 7) % 1000003
    t = threading.Thread(target=busy, daemon=True)
    t.start()
    try:
        hook, s = timed_notes(b, link, m, 200, 0.005)
    finally:
        stop.set()
        t.join()
    assert s["key"]["n"] == 200 and s["key"]["ms"] < 100
    b.hold(False)
    assert sys.getswitchinterval() == pytest.approx(0.005)


def test_the_engine_dies_and_comes_back(rig):
    b, link = rig
    m = live_mixer(b)
    b.hold(True)
    assert until(lambda: m._bus.live)
    drone = m.add_voice(110.0, [1], 1.0, True, loop=True)
    assert not m._voices
    link._process.kill()
    # The engine can be back before anybody looks, so the drone is the witness.
    assert until(lambda: len(m._voices) == 1, 5)        # it goes on in Python
    v = m.add_voice(220.0, [1], 1.0, True, loop=True)
    assert v in m._voices or isinstance(v, livesound.RemoteVoice)
    assert until(lambda: m._bus.live, 20), b.last_error
    m.release_voice(drone)
    assert not m._voices[0].loop                        # let go before Python rendered any
    assert isinstance(m.add_voice(330.0, [1], 1.0, True), livesound.RemoteVoice)


def test_the_device_sleeps_when_nobody_plays(rig, monkeypatch):
    b, link = rig
    monkeypatch.setattr(livesound, "IDLE_SECONDS", 0.3)
    m = live_mixer(b)
    b.hold(True)
    assert until(lambda: m._bus.live)
    time.sleep(1.5)
    assert b.live                                       # the keyboard is on
    held = m.add_voice(110.0, [1], 1.0, True, loop=True)
    b.hold(False)
    time.sleep(1.5)
    assert b.live                                       # a drone is sounding
    m.release_voice(held)
    assert until(lambda: not b.live)
    assert until(lambda: not link.request("device.status", {}).wait(5)["open"])
    m.add_voice(220.0, [1], 1.0, True)
    assert until(lambda: m._bus.live)


def test_a_new_latency_setting_is_used_at_once(rig):
    b, link = rig
    m = live_mixer(b)
    b.hold(True)
    assert until(lambda: m._bus.live)
    held = m.add_voice(110.0, [1], 1.0, True, loop=True)
    b.device_params = lambda: {"type": "null", "block": 128}
    b.reopen()
    assert until(lambda: b.device.get("block") == 128)
    assert m._bus.live
    assert until(lambda: link.request("live.board", {"o": "stat"}).wait(5)["voices"] == 1)
    m.release_voice(held)


@pytest.mark.skipif(not ctypes.util.find_library("fluidsynth"), reason="no FluidSynth here")
def test_fluidsynth_moves_into_the_engine_and_back(rig, monkeypatch):
    b, link = rig
    lib = ctypes.util.find_library("fluidsynth")
    monkeypatch.setenv("MAQAM_TEST_FLUID", lib)
    real = fluidsynth.FluidSynth.start

    def start(self, *a, **k):
        import ctypes
        self.lib = ctypes.CDLL(lib)
        self._declare()
        # the path as the engine can open it
        self.path = [line.split()[-1] for line in open("/proc/self/maps") if "libfluidsynth" in line][0]
        k["live"] = False
        ok = real(self, *a, **k)
        self.driver = object()
        return ok
    monkeypatch.setattr(fluidsynth.FluidSynth, "start", start)
    monkeypatch.setattr(fluidsynth.FluidSynth, "close_output", lambda s: setattr(s, "driver", None))
    monkeypatch.setattr(fluidsynth.FluidSynth, "open_output", lambda s: setattr(s, "driver", object()) or True)
    monkeypatch.setattr(fluidsynth.FluidSynth, "stop", lambda s: None)
    e = fluidengine.FluidEngine(fluidsynth, FONT)
    assert e.available, e.last_error
    e.set_program(40)
    drone = e.note_on(110.0)
    here = e._fs
    b.hold(True)
    assert until(lambda: isinstance(e._fs, fluidengine._RemoteFluid)), b.last_error
    assert until(lambda: here.driver is None)
    link.request("live.board", {"o": "stat"}).wait(5)
    h = e.note_on(311.0)
    assert h is not None and e.play_perc(880.0, 115) is not None
    time.sleep(0.1)
    assert link.request("live.board", {"o": "stat"}).wait(5)["key"]["n"] >= 2
    e.note_off(h)
    link._process.kill()
    assert until(lambda: e._fs is here, 5)
    assert here.driver and drone in e._live
    e.close()


def test_the_report_speaks_real_numbers(rig):
    b, link = rig
    m = live_mixer(b)
    box = []
    latency.report(link, b, box.append)
    assert until(lambda: box) and len(box[0]) == 1      # not playing yet
    b.hold(True)
    assert until(lambda: m._bus.live)
    m.add_voice(220.0, [1], 0.1, False)
    time.sleep(0.1)
    del box[:]
    latency.report(link, b, box.append)
    assert until(lambda: box)
    assert "1 notes" in " ".join(box[0]) and len(box[0]) >= 3
    del box[:]
    latency.report(link, b, box.append)                 # asked again: the same notes
    assert until(lambda: box) and "1 notes" in " ".join(box[0])


def test_the_sum_of_the_report():
    st = {"open": True, "latencyMs": 5.33, "afterMs": 1.3, "measuredMs": 9.0, "block": 128,
          "rate": 48000, "path": "low-latency", "name": "Speakers"}
    live = {"key": {"n": 20, "ms": 1.6, "maxMs": 3.0}, "converterMs": 0.5}
    text = latency.describe(st, live, True)
    assert "8.4 milliseconds" in text[0]                # 1.6 + 0.5 + 9.0 - 2.7


# ---- settings, news and the device test, against an imitation engine -----------

class Store(dict):
    def settings(self):
        return latency.Settings(lambda k: self.get(k, ""), self.__setitem__)


def test_each_device_keeps_its_own_number():
    s = Store()
    st = s.settings()
    assert st.mode == "auto" and st.params()["queue"] == 5.0
    st.learn({"type": "wasapi", "id": "A", "rate": 48000, "latencyMs": 8.0, "block": 128})
    assert st.params()["queue"] == 8.0 and st.params("A")["block"] == 128
    st.learn({"type": "wasapi", "id": "A", "rate": 48000, "latencyMs": 6.0, "block": 128})
    assert st.params("A")["queue"] == 8.0               # never less by itself
    st.learn({"type": "wasapi", "id": "A", "rate": 48000, "latencyMs": 6.0, "block": 128}, exact=True)
    assert st.params("A")["queue"] == 6.0
    st.mode = "balanced"
    assert st.params("A") == {"queue": 10.0, "block": 240}
    st.mode = "nonsense"
    assert st.mode == "auto"
    for i in range(40):
        st.learn({"type": "wasapi", "id": str(i), "rate": 48000, "latencyMs": 9.0, "block": 128})
    assert len(st._devices()) <= st.KEEP
    s["latencyDevices"] = "{broken"
    assert st.params()["queue"] == 5.0


class CardLink(object):
    """An engine whose device needs `need` milliseconds in the queue."""

    def __init__(self, need, buffer_ms=40.0):
        self.need, self.buffer, self.opened, self.gaps = need, buffer_ms, [], 0

    def request(self, method, params=None):
        link = self

        class R(object):
            def wait(self, _t):
                if method == "device.open":
                    step = params.get("block") or 128
                    ms = 1000.0 * step / 48000
                    n = max(1, -(-params["queue"] // ms))
                    link.queue = min(n * ms, max(4, (100.0 if params.get("classic") else link.buffer) // ms) * ms)
                    link.block, link.gaps = step, 0
                    link.opened.append((round(link.queue, 1), step))
                return {"type": "wasapi", "id": "X", "name": "Speakers", "rate": 48000,
                        "open": True, "block": link.block, "maxBlock": 480,
                        "latencyMs": link.queue, "xruns": link.gaps}
        return R()

    def notify(self, method, op):
        if op["o"] == "m" and self.queue < self.need:
            self.gaps += 1


class NoBoard(object):
    reopened = 0

    def reopen(self):
        self.reopened += 1


@pytest.mark.parametrize("need", [0.0, 7.0, 25.0, 48.0, 500.0])
def test_the_device_test_finds_the_shortest_that_works(need):
    link, b, st = CardLink(need), NoBoard(), Store().settings()
    now = [0.0]

    def sleep(s):
        now[0] += s
    said, done = [], []
    latency.DeviceTest(link, b, st, said.append, done.append, clock=lambda: now[0],
                       sleep=sleep)._run()
    assert len(said) == 1 and len(done) == 1 and b.reopened == 1
    if need > 100:
        assert "Nothing was changed" in done[0] and st.params()["queue"] == 5.0
        return
    got = st._devices()["X"]["auto"]["queue"]
    assert need <= got <= max(3.0, need * 1.6 + 3)
    assert now[0] < 90


def test_the_device_test_can_be_stopped():
    link, b, st = CardLink(500.0), NoBoard(), Store().settings()
    done = []
    t = latency.DeviceTest(link, b, st, lambda s: None, done.append)
    th = t.start()
    time.sleep(0.2)
    t.cancel()
    th.join(5)
    assert not th.is_alive() and len(done) == 1 and b.reopened == 1
    assert not st._devices()


def test_bluetooth_is_named():
    st = {"open": True, "latencyMs": 10, "afterMs": 20, "block": 480, "rate": 48000,
          "path": "standard", "name": "Headphones (JBL Bluetooth)"}
    assert any("Bluetooth" in s for s in latency.describe(st, {}, True))
    assert latency.news("device.tuned", {"latencyMs": 8.0}).count("8") == 1
    assert latency.news("device.changed", {}) == ""


def test_a_computer_without_a_sound_device_is_told_so():
    class Link(object):
        ready = True

        def request(self, method, params):
            class Reply(object):
                def wait(self, _timeout):
                    if method == "device.open":
                        raise RuntimeError("Nothing there.")
                    return {}
            return Reply()

        def notify(self, *a):
            pass
        add_listener = remove_listener = notify
    b = livesound.Board()
    b.start(Link())
    try:
        b.hold(True)
        assert until(lambda: b.no_device)
        told = []
        latency.report(b.link, b, told.append)
        assert until(lambda: told)
        assert told == [["No sound device is open."]]
    finally:
        b.shutdown()


def test_a_font_needs_no_device_of_its_own_while_the_engine_plays(rig, monkeypatch):
    """As when the engine has the sound card to itself, in exclusive mode."""
    b, _link = rig
    opened = []

    def taken(self):
        opened.append(self)
        raise RuntimeError("waveOutOpen failed: 4")
    monkeypatch.setattr(sfengine, "_HAVE_CTYPES", True)
    monkeypatch.setattr(sfengine.SFEngine, "_open_audio", taken)
    assert not sfengine.SFEngine(FONT).available        # nobody plays: say so
    b.hold(True)
    assert until(lambda: b.live)
    font = sfengine.SFEngine(FONT)
    assert font.available and until(lambda: font._bus.live)
    del opened[:]
    b._drop()
    assert font in opened                               # and tries again by itself
