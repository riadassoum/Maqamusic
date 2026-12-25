# -*- coding: UTF-8 -*-
import os
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, "globalPlugins", "maqamKeyboard"))

import enginelink  # noqa: E402

FAKE = [sys.executable, "-u", os.path.join(HERE, "fake_engine.py")]


def until(test, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def link():
    made = enginelink.EngineLink(FAKE)
    made.events = []
    made.add_listener(lambda name, data: made.events.append((name, data)))
    yield made
    made.stop(5)


def names(link):
    return [name for name, _data in link.events]


def test_starts_answers_and_stops(link):
    assert link.ready is False
    link.start_and_wait()
    assert link.ready and link.info["protocol"] == 1
    assert link.request("device.open", {}).wait(5)["rate"] == 48000
    process = link._process.proc
    link.stop()
    assert process.wait(5) == 0         # it leaves by itself when stdin ends
    assert not link.ready
    assert "engine.failed" not in names(link)


def test_a_refusal_is_a_sentence(link):
    link.start_and_wait()
    with pytest.raises(enginelink.EngineError) as caught:
        link.request("track.remove", {"id": "nope"}).wait(5)
    assert "no track" in str(caught.value) and caught.value.code == "refused"


def test_requests_without_an_engine_fail_at_once():
    link = enginelink.EngineLink(FAKE)
    got = []
    reply = link.request("device.list", {}, lambda ok, r: got.append((ok, r.code)))
    assert reply.done and got == [(False, "not_running")]
    assert link.note_on(60) == 0
    link.note_off(5)
    link.panic()
    done = []
    link.job("plugin.scan", {}, None, lambda ok, r: done.append(ok))
    assert done == [False]


def test_missing_engine_is_reported():
    link = enginelink.EngineLink(["/nowhere/maqamengine"])
    with pytest.raises(enginelink.EngineError):
        link.start_and_wait()
    assert not link.ready


def test_engine_that_dies_while_starting(link):
    link._command = FAKE + ["--refuse"]
    with pytest.raises(enginelink.EngineError):
        link.start_and_wait()
    time.sleep(0.2)
    assert not link.ready and "engine.up" not in names(link)


def test_jobs_report_progress_then_finish_once(link):
    link.start_and_wait()
    progress, done = [], []
    link.job("plugin.scan", {}, progress.append, lambda ok, r: done.append((ok, r)))
    assert until(lambda: done)
    assert progress[0]["total"] == 2
    assert done[0][0] and len(done) == 1 and done[0][1]["plugins"][0]["name"] == "Vital"


def test_crash_fails_what_was_waiting_and_restarts(link):
    restored = threading.Event()
    link.set_restore(lambda _l: restored.set())
    link.start_and_wait()
    restored.clear()
    link.notify("test.hang")
    waiting = link.request("device.list")
    link._process.kill()
    with pytest.raises(enginelink.EngineError) as caught:
        waiting.wait(5)
    assert caught.value.code == "engine_died"
    assert restored.wait(8)
    assert link.ready and link.request("device.list").wait(5)["types"]
    down = [d for n, d in link.events if n == "engine.down"][0]
    assert down["restarting"] and not down["expected"]


def test_gives_up_when_it_keeps_crashing(link):
    link.start_and_wait()
    for _i in range(enginelink.MAX_CRASHES):
        assert until(lambda: link.ready)
        process = link._process
        link.notify("test.crash")
        assert until(lambda: link._process is not process)
    assert until(lambda: "engine.failed" in names(link))
    assert not link.ready
    assert "access violation" in [d for n, d in link.events if n == "engine.failed"][-1]["reason"]
    link.start_and_wait()               # the user may still ask for it again
    assert link.ready


def test_a_stuck_engine_is_killed_and_replaced(link):
    link.start_and_wait()
    first = link._process
    link.notify("test.hang")
    reply = link.request("device.list", timeout=0.3)
    with pytest.raises(enginelink.EngineError):
        reply.wait(8)
    assert until(lambda: link.ready and link._process is not first)


def test_sending_never_waits_for_a_busy_engine(link):
    link.start_and_wait()
    link.live_track = "t1"
    link.notify("test.hang")
    began = time.monotonic()
    for _i in range(5000):              # far more than a pipe holds
        link.note_on(60, -50, 0.8)
    assert time.monotonic() - began < 2.0
    link._process.kill()


def test_live_track_and_voices(link):
    link.start_and_wait()
    box = []
    link.open_live_track({"format": "builtin", "uid": "pluck", "name": "Oud"},
                         lambda ok, r: box.append(ok))
    assert until(lambda: box) and box == [True]
    a, b = link.note_on(64, -50, 0.7), link.note_on(67)
    assert 0 < a < b
    link.note_off(a)
    link.note_off(a)                    # twice does no harm
    dump = link.request("test.dump").wait(5)
    assert dump["log"].count("live.note") == 3
    assert dump["chains"]["live"] == ["live-instrument"]


def test_a_listener_that_fails_does_not_stop_the_others(link):
    link._listeners.insert(0, lambda name, data: 1 / 0)
    link.start_and_wait()
    assert "engine.up" in names(link)


def test_shared_link():
    first = enginelink.get_link()
    assert enginelink.get_link() is first and not first.ready
    enginelink.shutdown()
    assert enginelink.get_link() is not first
    enginelink.shutdown()


def test_two_copies_of_the_module_share_one_link(monkeypatch):
    """The add-on imports it by its bare name and as part of the package."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("second_enginelink", enginelink.__file__)
    second = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(second)
    assert second.get_link() is enginelink.get_link()
    second.shutdown()
    fresh = enginelink.get_link()
    assert fresh is second.get_link()
    enginelink.shutdown()
