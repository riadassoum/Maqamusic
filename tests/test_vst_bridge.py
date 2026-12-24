# -*- coding: utf-8 -*-
"""NVDA's side of the plug-in helper: no waiting on a key press, no mixed-up
replies, no leftovers when the helper dies."""
import os
import subprocess
import sys
import threading
import time

import pytest

import nativebridge
from nativebridge import NativeBridge

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "fixtures_src", "fake_vst_host.py")


@pytest.fixture
def bridge():
    died = []
    b = NativeBridge(python_override=sys.executable, script=FAKE,
                     on_exit=died.append)
    b.died = died
    assert b.start(), b.last_error
    yield b
    b.stop()


def until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


def test_paths_survive_in_any_script(bridge):
    path = u"C:\\Users\\رياض\\Musique été\\عود.dll"
    assert bridge.load_instrument(path)["info"]["name"] == path


def test_what_a_plugin_prints_is_not_taken_for_a_reply(bridge):
    for name in ("one", "two"):
        assert bridge.load_instrument(name)["info"]["name"] == name


def test_a_note_never_waits_for_a_slow_load(bridge):
    t = threading.Thread(target=bridge.load_instrument, args=("slow",))
    t.start()
    time.sleep(0.1)
    worst = 0.0
    for i in range(200):
        begin = time.perf_counter()
        bridge.note_on(1, 60, 100, cents=-50.0)
        bridge.pitch_wheel(1, 0.5)
        bridge.note_off(1, 60)
        worst = max(worst, time.perf_counter() - begin)
    t.join()
    assert worst < 0.05


def test_keys_pressed_during_a_load_do_not_all_sound_when_it_ends(bridge):
    t = threading.Thread(target=bridge.load_instrument, args=("slow",))
    t.start()
    time.sleep(0.1)
    bridge.note_on(1, 60)
    t.join()
    bridge.note_on(1, 62)
    notes = [(e[2], e[3]) for e in bridge.params(1) if e[0] == "note"]
    assert notes == [(60, 0), (62, 100)]


def test_a_short_question_during_a_load_does_not_kill_the_helper(bridge):
    done = []
    t = threading.Thread(target=lambda: done.append(bridge.load_instrument("slow")))
    t.start()
    time.sleep(0.1)
    assert bridge.request({"cmd": "ping"}, timeout=0.1) is None
    assert "busy" in bridge.last_error
    t.join()
    assert done[0]["ok"]
    # and the late answer to the ping is not taken for this one
    assert bridge.load_instrument("next")["info"]["name"] == "next"


def test_a_plugin_that_hangs_costs_only_the_helper(bridge):
    assert bridge.load_instrument("hang", timeout=0.4) is None
    assert "stopped responding" in bridge.last_error
    assert until(lambda: bridge.died == [bridge])
    assert not bridge.is_alive()
    assert bridge.note_on(1, 60) == 0


def test_a_hang_noticed_while_only_notes_are_sent(bridge, monkeypatch):
    monkeypatch.setattr(nativebridge, "PING_EVERY", 0.05)
    monkeypatch.setattr(nativebridge, "PING_LIMIT", 0.3)
    bridge.pitch_wheel(1, 99)

    def play():
        bridge.note_on(1, 60)
        return bridge.died
    assert until(play)


def test_a_crash_is_reported_once_and_a_restart_works(bridge):
    assert bridge.load_instrument("crash") is None
    assert until(lambda: bridge.died)
    assert bridge.start()
    assert bridge.load_instrument("again")["ok"]
    assert len(bridge.died) == 1


def test_only_the_newest_wheel_position_is_queued(bridge):
    link = bridge._link
    with link._cond:                    # hold the writer still
        for i in range(50):
            bridge._link.send({"cmd": "vst_pitch_wheel", "id": 1, "semitones": i})
        assert len(link._out) == 1
    assert ["wheel", 1, 49] in bridge.params(1)


def test_voices_on_one_key_are_told_apart(bridge):
    half_flat = bridge.note_on(1, 64, cents=-50.0)
    natural = bridge.note_on(1, 64, cents=0.0)
    bridge.note_off(1, 64, voice=natural)
    bridge.note_off(1, 64)
    offs = [e[-1] for e in bridge.params(1) if e[0] == "note" and e[3] == 0]
    assert offs == [natural, half_flat]


def test_stop_returns_at_once_and_the_helper_goes(bridge):
    proc = bridge.proc
    threading.Thread(target=bridge.load_instrument, args=("hang",)).start()
    time.sleep(0.1)
    begin = time.monotonic()
    bridge.stop()
    assert time.monotonic() - begin < 0.05
    assert proc.wait(timeout=8) is not None
    assert bridge.died == []


def test_helper_leaves_when_nvda_is_gone_even_with_a_hung_plugin():
    p = subprocess.Popen([sys.executable, FAKE], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE)
    p.stdin.write(b'{"cmd": "vst_load", "path": "hang"}\n')
    p.stdin.close()
    assert p.wait(timeout=8) == 0
    p.stdout.close()


def test_the_store_placeholder_is_not_python(tmp_path, monkeypatch):
    store = tmp_path / "Microsoft" / "WindowsApps"
    store.mkdir(parents=True)
    (store / "python.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "nvda.exe"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setenv("PATH", str(store))
    assert nativebridge._python_executable() is None
    b = NativeBridge()
    assert not b.start()
    assert "needs a Python installation" in b.last_error
