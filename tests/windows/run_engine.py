# -*- coding: utf-8 -*-
"""Drive the shipped engine program with real plug-ins and measure the pitch.

    python run_engine.py --engine maqamengine.exe --out logs [--plugins FOLDER]... [--real]

Speaks protocol 1 (engine/ARCHITECTURE.md). Every pitch is measured on a file
the engine rendered off-line, so no sound card is involved: the audio device
opened here is the null one. --real also downloads Surge XT and Dexed.
Works on Windows, and under Wine or natively for a quick look elsewhere.
"""

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np

from common import Results, Skip, fetch_unzipped

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# seconds between notes at 120 bpm, 2 beats each
NOTES = [(69, 0.0), (69, 50.0), (69, -50.0), (64, 50.0), (71, -50.0), (60, 33.3)]
# A and the B half-flat above it: none of their first harmonics come within 90
# cents of each other, so each can be measured inside the chord.
CHORD = [(69, 0.0), (70, 50.0)]
TOLERANCE = 3.0   # cents


class Engine:
    def __init__(self, command, log):
        self.log = open(log, "w", encoding="utf-8")
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.log)
        self.replies = {}
        self.events = []
        self.next = 0
        self.cond = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in self.proc.stdout:
            try:
                m = json.loads(raw)
            except ValueError:
                self.events.append({"ev": "not json", "line": repr(raw[:200])})
                continue
            with self.cond:
                if "ev" in m:
                    self.events.append(m)
                else:
                    self.replies[m.get("id")] = m
                self.cond.notify_all()

    def ask(self, method, timeout=60, **p):
        self.next += 1
        i = self.next
        self.proc.stdin.write((json.dumps({"id": i, "m": method, "p": p}) + "\n").encode())
        self.proc.stdin.flush()
        with self.cond:
            if not self.cond.wait_for(lambda: i in self.replies, timeout):
                raise AssertionError("no answer to %s in %g s; exit code %s" % (
                    method, timeout, self.proc.poll()))
            m = self.replies.pop(i)
        if not m.get("ok"):
            raise AssertionError("%s: %s (%s)" % (method, m.get("e"), m.get("code")))
        return m.get("r")

    def tell(self, method, **p):
        self.proc.stdin.write((json.dumps({"m": method, "p": p}) + "\n").encode())
        self.proc.stdin.flush()

    def event(self, names, timeout, start=0):
        with self.cond:
            def found():
                return next((e for e in self.events[start:] if e["ev"] in names), None)
            if not self.cond.wait_for(found, timeout):
                raise AssertionError("no %s in %g s" % ("/".join(names), timeout))
            return found()


def read_wav(path):
    """Mono float samples of a 32-bit float or 16/24-bit WAV."""
    with open(path, "rb") as f:
        data = f.read()
    pos, fmt, body = 12, None, None
    while pos + 8 <= len(data):
        tag, size = struct.unpack("<4sI", data[pos:pos + 8])
        if tag == b"fmt ":
            fmt = struct.unpack("<HHIIHH", data[pos + 8:pos + 24])
        elif tag == b"data":
            body = data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
    _, ch, rate, _, _, bits = fmt
    if bits == 32:
        x = np.frombuffer(body, "<f4").astype(float)
    elif bits == 16:
        x = np.frombuffer(body, "<i2") / 32768.0
    else:
        b = np.frombuffer(body, "u1").reshape(-1, 3).astype(np.int32)
        x = (((b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16) << 8) >> 8) / 8388608.0
    return x.reshape(-1, ch).mean(axis=1), rate


def cents_off(x, rate, wanted):
    """How far the strongest partial near a harmonic of `wanted` is from it.

    Patches differ in octave and spectrum, so the partial of the wanted note
    that is loudest is the one measured, by a parabola through the peak of a
    long windowed spectrum."""
    n = 1 << 18
    spec = np.abs(np.fft.rfft(x * np.blackman(len(x)), n))
    if spec.max() < 1e-4:
        raise AssertionError("silent")
    best = None
    for h in (0.5, 1, 2, 3, 4):
        f = wanted * h
        lo, hi = (int(f * 2 ** (c / 1200.0) * n / rate) for c in (-90, 90))
        k = lo + int(np.argmax(spec[lo:hi + 1]))
        if best is None or spec[k] > spec[best[0]]:
            best = (k, f)
    k, f = best
    assert spec[k] > spec.max() * 0.05, "nothing near %.1f Hz; strongest is %.1f Hz" % (
        wanted, np.argmax(spec) * rate / n)
    a, b, c = np.log(spec[k - 1:k + 2] + 1e-12)
    k = k + 0.5 * (a - c) / (a - 2 * b + c)
    return 1200 * np.log2(k * rate / n / f)


def render_notes(eng, desc, folder, name, isolated=False):
    """Load a plug-in on a track, play NOTES one by one and then together."""
    eng.ask("project.reset")
    eng.ask("project.set", tempo=[{"beat": 0, "bpm": 120}],
            meter=[{"beat": 0, "num": 4, "den": 4}])
    notes = [{"p": i * 2.0, "len": 1.8, "key": k, "cents": c, "vel": 0.8}
             for i, (k, c) in enumerate(NOTES)]
    chord = len(NOTES) * 2.0 + 2
    notes += [{"p": chord, "len": 3.5, "key": k, "cents": c, "vel": 0.7}
              for k, c in CHORD]
    track = {"id": "t", "name": "Test", "kind": "track", "vol": -6, "pan": 0, "width": 1,
             "mute": False, "solo": False, "arm": False, "monitor": False,
             "input": {"kind": "midi", "channel": 0}, "output": "master", "sends": [],
             "automation": [],
             "clips": [{"id": "c", "kind": "midi", "pos": 0, "len": chord + 4, "offset": 0,
                        "loop": False, "mute": False, "transpose": 0, "notes": notes,
                        "ccs": []}]}
    eng.ask("track.put", track=track)
    info = eng.ask("fx.add", 120, track="t", index=0, fx="f", isolated=isolated, desc=desc)
    path = os.path.join(folder, name + ".wav")
    start = len(eng.events)
    eng.ask("render.start", file=path, **{"from": 0, "to": chord + 4}, format="wav32f",
            rate=48000, tail=0.5, normalise=None)
    done = eng.event(("render.done", "render.failed"), 180, start)
    assert done["ev"] == "render.done", done
    x, rate = read_wav(path)
    errors = []
    for i, (key, cents) in enumerate(NOTES):
        part = x[int((i + 0.25) * rate):int((i + 0.8) * rate)]
        errors.append(cents_off(part, rate, 440 * 2 ** ((key - 69 + cents / 100) / 12)))
    part = x[int((chord / 2 + 0.3) * rate):int((chord / 2 + 1.6) * rate)]
    both = [cents_off(part, rate, 440 * 2 ** ((k - 69 + c / 100) / 12))
            for k, c in CHORD]
    detail = "%s; route %s; single notes off by %s cents; chord %s" % (
        info.get("name"), info.get("microtuning"),
        ", ".join("%+.1f" % e for e in errors), ", ".join("%+.1f" % e for e in both))
    assert max(map(abs, errors + both)) <= TOLERANCE, detail
    return detail


def sample(folder):
    """Three seconds of middle C for the sampler, whose original key is 60."""
    path = os.path.join(folder, "sample-c.wav")
    rate = 48000
    t = np.arange(rate * 3) / rate
    f = 440 * 2 ** (-9 / 12.0)
    x = (0.5 * np.sin(2 * np.pi * f * t) * 32767).astype("<i2").tobytes()
    with open(path, "wb") as out:
        out.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(x), b"WAVE", b"fmt ", 16,
                              1, 1, rate, rate * 2, 2, 16, b"data", len(x)) + x)
    return path


def check_plugin(results, eng, folder, desc, isolated=False):
    label = "%s %s %d-bit%s" % (desc["name"], desc["format"], desc.get("bits") or 0,
                                ", isolated" if isolated else "")
    safe = "".join(c if c.isalnum() else "_" for c in label)
    if desc.get("instrument"):
        if not results.check(label + ": quarter tones", render_notes, eng, desc, folder,
                             safe, isolated):
            return

        def state():
            params = eng.ask("fx.params", fx="f")["params"]
            if not params:
                raise Skip("no parameters")
            usable = [p for p in params if not p.get("readOnly") and not p.get("steps")]
            p = (usable or params)[0]
            eng.ask("fx.param", fx="f", index=p["index"], value=0.25)
            data = eng.ask("fx.state", fx="f")["data"]
            eng.ask("fx.param", fx="f", index=p["index"], value=0.75)
            eng.ask("fx.state", fx="f", data=data)
            # some plug-ins take a state over a little later, on their own thread
            for _ in range(30):
                back = eng.ask("fx.param", fx="f", index=p["index"])
                if abs(back["value"] - 0.25) < 0.02:
                    break
                time.sleep(0.1)
            assert abs(back["value"] - 0.25) < 0.02, "%s came back as %s" % (p["name"], back)
            return "%d parameters; %s restored" % (len(params), p["name"])
        results.check(label + ": parameters and saved state", state)
    else:
        def effect():
            eng.ask("project.reset")
            eng.ask("track.put", track={"id": "t", "name": "Test", "kind": "track",
                                        "clips": [], "sends": [], "automation": [],
                                        "output": "master"})
            info = eng.ask("fx.add", 120, track="t", index=0, fx="f", desc=desc,
                           isolated=isolated)
            return "%s, %s parameters" % (info.get("name"), info.get("params"))
        results.check(label + ": loads as an effect", effect)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--wrapper", default="", help="for example: wine")
    ap.add_argument("--plugins", action="append", default=[])
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    results = Results("Engine test")
    folders = [os.path.abspath(p) for p in args.plugins]
    if args.real:
        cache = os.path.join(tempfile.gettempdir(), "maqamusic-plugins")
        folders += [fetch_unzipped(n, cache) for n in ("dexed", "surge-xt-64", "surge-xt-32")]
    eng = Engine(args.wrapper.split() + [os.path.abspath(args.engine)],
                 os.path.join(out, "engine-stderr.txt"))
    try:
        run(eng, results, folders, out)
    finally:
        def quit_engine():
            eng.proc.stdin.close()
            try:
                code = eng.proc.wait(15)
            except subprocess.TimeoutExpired:
                eng.proc.kill()
                raise AssertionError("still running 15 s after its input was closed")
            assert code == 0, "exit code %d" % code
        results.check("the engine exits by itself when its input closes", quit_engine)

        def bridges():
            time.sleep(2)
            tasks = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                                   text=True).stdout
            left = [t for t in tasks.splitlines() if "maqamengine" in t.lower()]
            assert not left, left
        if os.name == "nt":
            results.check("no bridge process is left behind", bridges)
        with open(os.path.join(out, "events.json"), "w", encoding="utf-8") as f:
            json.dump(eng.events, f, indent=1)
    return results.finish(out)


def run(eng, results, folders, out):
    def hello():
        r = eng.ask("engine.hello", client="tests", protocol=1)
        return "version %s, %s-bit, %s" % (r["version"], r["bits"], ", ".join(r["formats"]))
    if not results.check("the engine answers", hello):
        return

    def device():
        r = eng.ask("device.open", type="null")
        time.sleep(1)
        s = eng.ask("device.status")
        assert s["open"], s
        return "%s; %s; xruns %s" % (r, s, s.get("xruns"))
    results.check("the null audio device opens and runs", device)

    for desc in [d for d in _list(eng.ask("plugin.builtins")) if d.get("instrument")]:
        if "perc" in (desc["uid"] + desc["name"]).lower() or "drum" in desc["name"].lower():
            continue
        if "sampler" in desc["uid"]:
            desc = dict(desc, path=sample(out))
        if "soundfont" in desc["uid"]:
            desc = dict(desc, path=os.path.join(ROOT, "globalPlugins", "maqamKeyboard",
                                                "soundfonts", "maqam_gm.sf2"))
        name = "builtin_" + "".join(c if c.isalnum() else "_" for c in desc["uid"])
        results.check("%s: quarter tones" % desc["name"], render_notes, eng, desc, out, name)

    if os.name == "nt":
        results.check("opening, playing and closing leave no handles behind",
                      level_handles, eng, out)

    if not folders:
        return
    found = []

    def scan():
        start = len(eng.events)
        eng.ask("plugin.scan", paths=folders, rescan=True)
        done = eng.event(("scan.done",), 600, start)
        found.extend(done["plugins"])
        assert found, done
        text = "%d found: %s" % (len(found), "; ".join(
            "%s (%s, %s-bit)" % (p["name"], p["format"], p.get("bits")) for p in found))
        if done.get("failed"):
            text += "; failed: %s" % done["failed"]
        return text
    if not results.check("plug-ins are found by scanning", scan):
        return
    for desc in found:
        check_plugin(results, eng, out, desc)
        if desc.get("instrument") and desc.get("bits") == 64:
            check_plugin(results, eng, out, desc, isolated=True)


def level_handles(eng, folder):
    """What the studio does each time it opens and closes, step by step: none
    of it may leave Windows handles behind in the engine."""
    from run_life import usage
    note = {"p": 0, "len": 1, "key": 69, "cents": 50, "vel": 0.8}
    pluck = next(d for d in _list(eng.ask("plugin.builtins")) if d["uid"] == "pluck")

    def track():
        eng.ask("track.put", track={
            "id": "t", "name": "Test", "kind": "track", "output": "master", "sends": [],
            "automation": [], "clips": [{"id": "c", "kind": "midi", "pos": 0, "len": 4,
                                         "offset": 0, "notes": [note], "ccs": []}]})

    def play():
        eng.ask("transport.play")
        time.sleep(0.3)
        eng.ask("transport.stop")
    def missing():
        try:
            eng.ask("device.open", type="wasapi", output="no such device")
        except AssertionError:
            pass
        try:
            eng.ask("device.open", type="wasapi")       # none at all on a runner
        except AssertionError:
            pass
        eng.ask("device.open", type="null")
    steps = [("opening the device", lambda: eng.ask("device.open", type="null")),
             ("the list of devices", lambda: eng.ask("device.list")),
             ("a device that is not there", missing),
             ("a new project", lambda: eng.ask("project.reset")),
             ("a track", lambda: (track(), eng.ask("project.reset"))),
             ("an instrument", lambda: (track(), eng.ask(
                 "fx.add", track="t", index=0, fx="f", desc=pluck),
                 eng.ask("project.reset"))),
             ("playing", lambda: (track(), play(), eng.ask("project.reset")))]
    said, grows = [], []
    for name, step in steps:
        for _ in range(4):
            step()
        time.sleep(0.5)
        before = usage(eng.proc.pid)[1]
        for _ in range(10):
            step()
        time.sleep(0.5)
        more = (usage(eng.proc.pid)[1] - before) / 10.0
        said.append("%s %+.1f" % (name, more))
        if more > 0.4:
            grows.append(said[-1])
    text = "handles left behind each time: " + ", ".join(said)
    assert not grows, text
    return text


def _list(r):
    return r if isinstance(r, list) else r.get("plugins", [])


if __name__ == "__main__":
    sys.exit(main())
