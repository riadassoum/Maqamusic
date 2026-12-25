# -*- coding: UTF-8 -*-
"""The real engine program, driven through its pipes as the add-on drives it.
Skipped where the engine has not been built (engine/build-native, or
MAQAM_ENGINE)."""
import json
import os
import queue
import random
import subprocess
import threading
import time
import wave

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.environ.get("MAQAM_ENGINE") or os.path.join(
    HERE, os.pardir, "engine", "build-native", "maqamengine")
pytestmark = pytest.mark.skipif(not os.path.isfile(ENGINE), reason="the engine is not built")


class Pipe(object):
    def __init__(self):
        self.p = subprocess.Popen([ENGINE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL)
        self.replies, self.events = queue.Queue(), queue.Queue()
        self.bad = []
        self.n = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            try:
                m = json.loads(line.decode("utf-8"))
                (self.events if "ev" in m else self.replies).put(m)
            except ValueError:
                self.bad.append(line)

    def raw(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def send(self, method, **params):
        self.n += 1
        self.raw(json.dumps({"id": self.n, "m": method, "p": params}).encode() + b"\n")
        return self.n

    def call(self, method, **params):
        n = self.send(method, **params)
        r = self.replies.get(timeout=20)
        assert r["id"] == n
        return r

    def ok(self, method, **params):
        r = self.call(method, **params)
        assert r["ok"], r
        return r["r"]

    def event(self, *names, timeout=30):
        end = time.time() + timeout
        while True:
            e = self.events.get(timeout=max(0.01, end - time.time()))
            if e["ev"] in names:
                return e


@pytest.fixture
def engine():
    e = Pipe()
    e.ok("engine.hello", client="test", protocol=1)
    yield e
    assert not e.bad, e.bad[:3]
    e.p.stdin.close()
    assert e.p.wait(10) == 0        # it ends by itself when its caller is gone


def oud(engine, tid="a", notes=()):
    engine.ok("track.put", id=tid, name=tid, kind="track", clips=[
        {"id": "c" + tid, "kind": "midi", "pos": 0, "len": 8, "notes": list(notes)}])
    engine.ok("fx.add", track=tid, index=0, fx="f" + tid, format="builtin", uid="pluck")


def test_garbage_is_answered_and_survived(engine):
    for line in (b"\n", b"{\n", b"[]\n", b"17\n", b"\xff\xfe\x00\n", b'{"m":5}\n',
                 b'{"id":1e999,"m":"engine.hello"}\n', b"[" * 5000 + b"\n",
                 b'{"m":"live.note","p":{"track":"nobody","on":true}}\n',
                 b'{"m":"' + b"x" * 300000 + b'"}\n'):
        engine.raw(line)
    # whatever it said to those, the next true request is answered as itself
    n = engine.send("transport.status")
    while True:
        r = engine.replies.get(timeout=20)
        if r.get("id") == n:
            break
        assert r["ok"] is False
    assert r["ok"] and r["r"]["state"] == "stopped"


def test_errors_are_sentences(engine):
    for method, params in (("no.such", {}), ("track.remove", {"id": "x"}),
                           ("fx.param", {"fx": "x", "index": 0}),
                           ("render.start", {}), ("file.info", {"file": "/no/such.wav"})):
        r = engine.call(method, **params)
        assert r["ok"] is False and r["code"] and len(r["e"].split()) > 2, r


def test_requests_answer_in_order(engine):
    oud(engine)
    ids = []
    for i in range(400):
        ids.append(engine.send(*[("transport.status",), ("meter.get",), ("device.status",)][i % 3]))
        # live notes slip in between and are never answered
        engine.raw(json.dumps({"m": "live.note", "p": {"track": "a", "on": i % 2 == 0, "voice": i // 2,
                                                       "key": 60, "cents": -50, "vel": 0.7}}).encode() + b"\n")
    assert [engine.replies.get(timeout=20)["id"] for _ in ids] == ids
    assert engine.replies.empty()


def test_a_live_note_sounds_and_stops(engine):
    engine.ok("device.open", type="null")
    oud(engine)
    engine.ok("live.note", track="a", on=True, voice=1, key=57, cents=50, vel=0.9)
    end, peak = time.time() + 5, -150
    while peak < -60 and time.time() < end:
        time.sleep(0.02)
        peak = engine.ok("meter.get")["a"]["peakL"]
    assert peak > -60
    engine.ok("live.panic")
    time.sleep(0.5)
    engine.ok("meter.get")
    time.sleep(0.2)
    assert engine.ok("meter.get")["a"]["peakL"] < -80


def test_edits_levels_and_notes_at_once_while_playing(engine):
    engine.ok("device.open", type="null")
    rng = random.Random(4)
    for t in "abc":
        oud(engine, t, [{"p": i * 0.25, "len": 0.2, "key": 50 + i % 20, "cents": 0, "vel": 0.7} for i in range(32)])
    engine.ok("project.set", tempo=[{"beat": 0, "bpm": 240}], loop={"on": True, "start": 0, "end": 8})
    engine.ok("transport.play")
    sent = []
    for i in range(1500):
        t = rng.choice("abc")
        k = rng.randrange(6)
        if k == 0:
            sent.append(engine.send("track.level", id=t, vol=rng.uniform(-20, 0), pan=rng.uniform(-1, 1)))
        elif k == 1:
            sent.append(engine.send("track.put", id=t, name=t, kind="track", clips=[
                {"id": "c", "kind": "midi", "pos": 0, "len": 8, "loop": bool(i & 1), "notes": [
                    {"p": rng.random() * 8, "len": rng.random(), "key": rng.randrange(40, 80), "cents": 50, "vel": 0.5}
                    for _ in range(20)]}]))
        elif k == 2:
            sent.append(engine.send("fx.param", fx="f" + t, index=rng.randrange(8), value=rng.random()))
        elif k == 3:
            sent.append(engine.send("transport.locate", beat=rng.random() * 8))
        else:
            # no id: live notes overtake whatever waits
            engine.raw(json.dumps({"m": "live.note", "p": {"track": t, "on": k == 4, "voice": rng.randrange(9),
                                                           "key": 60, "cents": -50, "vel": 0.5}}).encode() + b"\n")
    for n in sent:
        r = engine.replies.get(timeout=30)
        assert r["id"] == n and r["ok"], r
    assert engine.ok("transport.status")["state"] == "playing"
    engine.ok("transport.stop")


def test_midi_recording_comes_back(engine, tmp_path):
    engine.ok("device.open", type="null")
    oud(engine)
    engine.ok("track.put", id="a", name="a", kind="track", arm=True, clips=[])
    engine.ok("transport.record", dir=str(tmp_path), **{"from": 0})
    for v, (key, cents) in enumerate(((62, 0), (64, -50), (65, 0))):
        time.sleep(0.1)
        engine.ok("live.note", track="a", on=True, voice=v, key=key, cents=cents, vel=0.8)
        time.sleep(0.1)
        engine.ok("live.note", track="a", on=False, voice=v, key=key)
    engine.ok("transport.stop")
    e = engine.event("record.midi")
    got = [(n["key"], n["cents"]) for n in e["notes"]]
    assert e["track"] == "a" and [k * 100 + c for k, c in got] == [6200, 6350, 6500], got
    starts = [n["p"] for n in e["notes"]]
    assert starts == sorted(starts) and all(n["len"] > 0 for n in e["notes"])


def test_render_and_cancel(engine, tmp_path):
    name = str(tmp_path / "عود.wav")
    oud(engine, "a", [{"p": 0, "len": 1, "key": 60, "cents": 0, "vel": 0.8}])
    engine.ok("render.start", file=name, to=4, format="wav16", rate=44100, tail=0, **{"from": 0})
    assert engine.event("render.done", "render.failed")["ev"] == "render.done"
    with wave.open(name) as w:
        assert w.getframerate() == 44100 and abs(w.getnframes() - 2 * 44100) < 44100
    job = engine.ok("render.start", file=str(tmp_path / "long.wav"), to=40000, format="wav16", **{"from": 0})["job"]
    engine.ok("render.cancel", job=job)
    assert engine.event("render.failed", "render.done", timeout=20)["ev"] == "render.failed"
    # the engine is free again at once
    engine.ok("render.start", file=name, to=1, format="flac", **{"from": 0})
    assert engine.event("render.done", "render.failed")["ev"] == "render.done"


def test_quits_in_the_middle_of_playing():
    e = Pipe()
    e.ok("engine.hello", client="test", protocol=1)
    e.ok("device.open", type="null")
    oud(e, "a", [{"p": 0, "len": 8, "key": 60, "cents": 0, "vel": 0.8}])
    e.ok("transport.play")
    e.p.stdin.close()
    assert e.p.wait(10) == 0


def test_a_count_in_before_bar_one(engine, tmp_path):
    engine.ok("device.open", type="null")
    oud(engine)
    engine.ok("track.put", id="a", name="a", kind="track", arm=True, clips=[])
    engine.ok("project.set", tempo=[{"beat": 0, "bpm": 480}])
    engine.ok("transport.record", dir=str(tmp_path), countInBars=1, **{"from": 0})
    states = []
    end = time.time() + 10
    while states[-1:] != ["recording"] and time.time() < end:
        s = engine.ok("transport.status")["state"]
        if states[-1:] != [s]:
            states.append(s)
        time.sleep(0.01)
    # "stopped" is the moment before the audio thread has taken the command
    assert [s for s in states if s != "stopped"] == ["countin", "recording"], states
    engine.ok("transport.stop")
