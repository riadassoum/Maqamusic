# -*- coding: UTF-8 -*-
"""A stand-in for maqamengine that speaks protocol 1, for testing the studio.

It is strict where the real engine is: unknown methods, tracks and plug-ins are
errors, and wrong types fail. It makes no sound; its clock is real time.
Extra methods for tests: test.dump, test.tweak, test.event, test.crash, test.hang.
"""

import base64
import json
import os
import struct
import sys
import threading
import time
import wave

lock = threading.Lock()


def send(message):
    with lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


class Refused(Exception):
    code = "refused"


class Rendering(Refused):
    code = "rendering"


PARAMS = [("cutoff", "Cutoff", "Hz", 0.5), ("mix", "Mix", "%", 1.0), ("drive", "Drive", "dB", 0.0)]
BUILTINS = [
    ("pluck", "Plucked strings", True, ["Oud", "Qanun", "Buzuq"]),
    ("analog", "Analog synth", True, ["Drone", "Ney", "Violin"]),
    ("percussion", "Percussion", True, ["Drum kit", "Riqq", "Darbuka"]),
    ("soundfont", "SoundFont player", True, ["Grand piano"]),
    ("reverb", "Reverb", False, ["Hall", "Room"]),
    ("compressor", "Compressor", False, ["Gentle"]),
    ("eq", "Equaliser", False, ["Flat"]),
]


def desc(uid, name, instrument):
    return {"format": "builtin", "path": "", "uid": uid, "name": name, "vendor": "Maqamusic",
            "version": "1", "category": "", "instrument": instrument,
            "effect": not instrument, "bits": 64}


class Engine(object):
    def __init__(self):
        self.reset()
        self.job = 0
        self.rendering = False
        self.log = []
        self.device = None

    def reset(self):
        self.project = {}
        self.tracks = {}
        self.order = []
        self.fx = {}
        self.chains = {}
        self.playing = "stopped"
        self.beat = 0.0
        self.since = 0.0
        self.recording = None
        self.live = {}

    def track(self, tid):
        if tid not in self.tracks:
            raise Refused("There is no track %r." % tid)
        return self.tracks[tid]

    def plugin(self, fid):
        if fid not in self.fx:
            raise Refused("There is no plug-in %r." % fid)
        return self.fx[fid]

    def bpm(self):
        return (self.project.get("tempo") or [{"bpm": 120.0}])[0]["bpm"]

    def now(self):
        if self.playing in ("playing", "recording"):
            return self.beat + (time.monotonic() - self.since) * self.bpm() / 60.0
        return self.beat

    # Like the real engine, which holds still while it renders.
    WHILE_RENDERING = ("engine", "device", "render", "test", "meter")

    def handle(self, m, p):
        if self.rendering and m.split(".")[0] not in self.WHILE_RENDERING:
            raise Rendering("Rendering is under way.")
        self.log.append(m)
        name = "do_" + m.replace(".", "_")
        if not hasattr(self, name):
            raise Refused("Unknown method %s." % m)
        return getattr(self, name)(p)

    def do_engine_hello(self, p):
        assert p["protocol"] == 1
        return {"version": "fake", "protocol": 1, "bits": 64, "os": "test",
                "formats": ["builtin", "vst3"]}

    def do_engine_quit(self, p):
        os._exit(0)

    def do_device_list(self, p):
        if "--no-device" in sys.argv:
            return {"types": [{"type": "wasapi", "inputs": [], "outputs": []},
                              {"type": "null", "inputs": [], "outputs": [{"id": "0"}]}]}
        return {"types": [{"type": "null",
                           "inputs": [{"id": "mic", "name": "Microphone", "default": True}],
                           "outputs": [{"id": "out", "name": "Speakers", "default": True}]}]}

    def do_device_open(self, p):
        if "--no-device" in sys.argv:
            raise Refused("The audio device could not be opened: Unknown error.")
        self.device = dict(p)
        return {"rate": 48000, "block": 256, "latencyMs": 5.3, "name": "Null device"}

    def do_test_unplug(self, p):
        self.device = None

    def do_device_status(self, p):
        return {"open": self.device is not None, "rate": 48000, "block": 256,
                "latencyMs": 5.3, "cpu": 0.12, "xruns": 0}

    def do_plugin_builtins(self, p):
        return [desc(u, n, i) for u, n, i, _presets in BUILTINS]

    def do_plugin_scan(self, p):
        found = [dict(desc("X1", "Vital", True), format="vst3", path="C:/v/Vital.vst3",
                      vendor="Tytel"),
                 dict(desc("X2", "Valhalla", False), format="vst3", path="C:/v/Valhalla.vst3")]
        return self.start_job([
            ("scan.progress", {"path": "C:/v/Vital.vst3", "done": 1, "total": 2}),
            ("scan.done", {"plugins": found, "failed": [
                {"path": "C:/v/bad.dll", "reason": "It crashed."}]})])

    def start_job(self, events):
        self.job += 1
        job = self.job

        def run():
            for name, data in events:
                time.sleep(0.01)
                send(dict(data, ev=name, job=job))
        self.after = run
        return {"job": job}

    def do_project_reset(self, p):
        self.reset()

    def do_project_set(self, p):
        self.project.update(p)

    def do_track_put(self, p):
        assert p["kind"] in ("track", "bus", "master")
        warnings = []
        for clip in p["clips"]:
            assert clip["len"] > 0 and clip["pos"] >= 0
            if clip["kind"] == "midi":
                for n in clip["notes"]:
                    assert 0 <= n["p"] < clip["len"] + 1e-6 and n["len"] > 0
                    assert 0 <= n["key"] <= 127 and 0 < n["vel"] <= 1
            else:
                assert clip["file"]
        for to in [p["output"]] * (p["kind"] != "master") + [s["to"] for s in p["sends"]]:
            if to != "master" and to not in self.tracks:
                warnings.append("The route from %s was dropped." % p["name"])
        for lane in p["automation"]:
            assert [x[0] for x in lane["points"]] == sorted(x[0] for x in lane["points"])
            assert all(x[2] in ("hold", "linear", "smooth") for x in lane["points"])
        if p["id"] not in self.tracks and p["kind"] != "master":
            self.order.append(p["id"])
        self.tracks[p["id"]] = p
        self.chains.setdefault(p["id"], [])
        work = [c["id"] for c in p["clips"] if c["kind"] == "audio" and
                (c["stretch"] != 1 or c["pitch"])]
        for c in p["clips"]:
            if c["kind"] == "audio":
                assert 0.25 <= c["stretch"] <= 4 and -2400 <= c["pitch"] <= 2400
        return dict({"warnings": warnings}, **({"preparing": work} if work else {}))

    def do_track_remove(self, p):
        self.track(p["id"])
        del self.tracks[p["id"]]
        self.order.remove(p["id"])
        for fid in self.chains.pop(p["id"]):
            del self.fx[fid]

    def do_track_order(self, p):
        assert sorted(p["ids"]) == sorted(self.order), (p["ids"], self.order)
        self.order = p["ids"]

    def do_track_level(self, p):
        self.track(p["id"]).update(p)

    def do_fx_add(self, p):
        self.track(p["track"])
        d = p.get("desc") or p
        if d.get("name") == "Broken":
            raise Refused("The file is damaged.")
        assert p["fx"] not in self.fx
        f = {"desc": d, "values": [x[3] for x in PARAMS], "preset": 0, "bypass": False,
             "track": p["track"], "extra": 0}
        self.fx[p["fx"]] = f
        if p.get("state"):
            self.restore(f, p["state"])
        self.chains[p["track"]].insert(p["index"], p["fx"])
        return {"name": d["name"], "latency": 0, "params": len(PARAMS), "hasEditor": True,
                "microtuning": "none" if d["name"] == "Valhalla Synth" else "per-note",
                "route": "expression", "verified": True}

    def do_fx_tuning(self, p):
        f = self.plugin(p["fx"])
        if "route" in p:
            assert p["route"] in ("auto", "expression", "noteon", "bend", "none")
            f["tuning"] = p["route"]
        return {"route": f.get("tuning", "auto"), "verified": True}

    def restore(self, f, data):
        f["values"], f["preset"], f["extra"] = json.loads(base64.b64decode(data))

    def do_fx_remove(self, p):
        f = self.plugin(p["fx"])
        self.chains[f["track"]].remove(p["fx"])
        del self.fx[p["fx"]]

    def do_fx_move(self, p):
        chain = self.chains[self.plugin(p["fx"])["track"]]
        chain.remove(p["fx"])
        chain.insert(p["index"], p["fx"])

    def do_fx_bypass(self, p):
        self.plugin(p["fx"])["bypass"] = p["on"]

    def text(self, index, value):
        return ["%d Hz" % (20 + value * 19980), "%d%%" % (value * 100),
                "%.1f dB" % (value * 24)][index]

    def do_fx_params(self, p):
        f = self.plugin(p["fx"])
        out = []
        for i, (pid, name, unit, default) in enumerate(PARAMS):
            if p.get("find", "").lower() in name.lower():
                out.append({"index": i, "id": pid, "name": name, "unit": unit, "group": "",
                            "def": default, "steps": 0, "automatable": True, "readOnly": False,
                            "hidden": False, "bypass": False, "value": f["values"][i],
                            "text": self.text(i, f["values"][i])})
        start = p.get("from", 0)
        return {"params": out[start:start + p.get("count", 10000)]}

    def do_fx_param(self, p):
        f = self.plugin(p["fx"])
        i = [x[0] for x in PARAMS].index(p["param"])
        if "text" in p:
            number = float("".join(c for c in p["text"] if c in "0123456789.-"))
            value = [(number - 20) / 19980, number / 100, number / 24][i]
        else:
            value = p["value"]
        f["values"][i] = max(0.0, min(1.0, value))
        return {"param": p["param"], "value": f["values"][i],
                "text": self.text(i, f["values"][i])}

    def presets(self, f):
        for uid, _name, _instrument, names in BUILTINS:
            if uid == f["desc"]["uid"]:
                return names
        return ["Init", "Bright", "Dark"]

    def do_fx_presets(self, p):
        f = self.plugin(p["fx"])
        return {"presets": self.presets(f), "current": f["preset"]}

    def do_fx_preset(self, p):
        f = self.plugin(p["fx"])
        f["preset"] = p["index"]
        f["values"] = [(p["index"] + 1) / 10.0] * 3
        return {"name": self.presets(f)[p["index"]]}

    def do_fx_state(self, p):
        f = self.plugin(p["fx"])
        if p.get("data"):
            self.restore(f, p["data"])
        data = json.dumps([f["values"], f["preset"], f["extra"]]).encode()
        return {"data": base64.b64encode(data).decode()}

    def do_fx_editor(self, p):
        self.plugin(p["fx"])

    def state(self, state, beat=None):
        self.beat = self.now() if beat is None else beat
        self.since = time.monotonic()
        self.playing = state
        send({"ev": "transport.state", "state": state, "beat": self.beat})
        return {"beat": self.beat}

    def do_transport_play(self, p):
        if self.device is None:
            raise Refused("No sound device is open.")
        answer = self.state("playing", p.get("from"))
        if "to" in p:
            def end():
                if self.playing == "playing":
                    self.state("stopped", p["to"])
            threading.Timer((p["to"] - self.beat) * 60.0 / self.bpm(), end).start()
        return answer

    def do_test_rendering(self, p):
        self.rendering = p["on"]

    def do_transport_locate(self, p):
        return self.state(self.playing, p["beat"])

    def do_transport_pause(self, p):
        return self.state("paused")

    def do_transport_record(self, p):
        self.recording = {"dir": p.get("dir"), "start": p.get("from", self.now()), "notes": {}}
        return self.state("recording", p.get("from"))

    def do_transport_stop(self, p):
        beat = self.now()
        if self.recording:
            rec, self.recording = self.recording, None
            for tid, notes in rec["notes"].items():
                send({"ev": "record.midi", "track": tid, "start": rec["start"], "pass": 0,
                      "len": max(beat - rec["start"], 0.01), "notes": notes, "ccs": []})
            for tid, t in self.tracks.items():
                if t["arm"] and t["input"]["kind"] == "audio":
                    path = os.path.join(rec["dir"], "take-%s-%d.wav" % (tid, time.time() * 1000))
                    silence(path, 1.0)
                    send({"ev": "record.audio", "track": tid, "file": path, "pass": 0,
                          "start": rec["start"], "offset": 0.05, "beats": 1.0})
        return self.state("stopped", beat)

    def do_transport_status(self, p):
        return {"state": self.playing, "beat": self.now(), "seconds": 0, "bar": 1, "beatInBar": 1}

    def do_live_note(self, p):
        t = self.track(p["track"])
        if p["on"]:
            self.live[p["voice"]] = (p, self.now())
        else:
            on, start = self.live.pop(p["voice"])
            if self.recording and t["arm"]:
                self.recording["notes"].setdefault(p["track"], []).append(
                    {"p": max(0.0, start - self.recording["start"]),
                     "len": max(0.01, self.now() - start),
                     "key": on["key"], "cents": on["cents"], "vel": on["vel"]})

    def do_live_bend(self, p):
        pass

    do_live_cc = do_live_panic = do_live_bend

    def do_meter_get(self, p):
        level = {"peakL": -6.0, "peakR": -5.5, "rmsL": -18.0, "rmsR": -18.0, "clip": False}
        out = {tid: dict(level) for tid in self.tracks if tid in (p.get("tracks") or self.tracks)}
        out["master"] = dict(level, peakL=0.4, clip=True, lufsM=-14.0, lufsS=-14.0,
                             lufsI=-14.2, truePeak=0.5)
        return out

    def do_render_start(self, p):
        assert p["format"] in ("wav16", "wav24", "wav32f", "flac") and p["to"] > p["from"]
        seconds = (p["to"] - p["from"]) * 60.0 / self.bpm()
        files = []
        if p.get("mix", True):
            files.append({"track": None, "file": p["file"]})
        stem, extension = os.path.splitext(p["file"])
        for tid in p.get("stems") or ():
            files.append({"track": tid, "file": "%s - %s%s" % (
                stem, self.track(tid)["name"], extension)})
        for f in files:
            silence(f["file"], seconds)
        return self.start_job([("render.progress", {"progress": 0.5}),
                               ("render.done", {"files": files, "lufs": -14.0, "truePeak": -1.0,
                                                "seconds": seconds})])

    def do_file_info(self, p):
        if not os.path.isfile(p["file"]):
            raise Refused("The file does not exist.")
        with wave.open(p["file"]) as w:
            return {"rate": w.getframerate(), "channels": w.getnchannels(),
                    "seconds": w.getnframes() / float(w.getframerate())}

    # ---- for tests ----
    def do_test_dump(self, p):
        return {"project": self.project, "tracks": self.tracks, "order": self.order,
                "fx": self.fx, "chains": self.chains, "log": self.log, "device": self.device,
                "state": self.playing}

    def do_test_tweak(self, p):
        """A change made inside the plug-in's own window."""
        f = self.plugin(p["fx"])
        if "extra" in p:
            f["extra"] = p["extra"]
        else:
            f["values"][p["index"]] = p["value"]
            send({"ev": "fx.changed", "fx": p["fx"], "param": PARAMS[p["index"]][0], "value": p["value"],
                  "text": self.text(p["index"], p["value"])})

    def do_test_event(self, p):
        send(p)

    def do_test_crash(self, p):
        sys.stderr.write("access violation\n")
        sys.stderr.flush()
        os._exit(3)

    def do_test_hang(self, p):
        time.sleep(3600)


def silence(path, seconds, rate=8000):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * int(seconds * rate))


def main():
    if "--refuse" in sys.argv:
        sys.exit(1)
    engine = Engine()
    for line in sys.stdin:
        message = json.loads(line)
        engine.after = None
        try:
            answer = {"ok": True, "r": engine.handle(message["m"], message.get("p") or {})}
        except Refused as error:
            answer = {"ok": False, "e": str(error), "code": error.code}
        except Exception as error:
            answer = {"ok": False, "code": "bad_request",
                      "e": "%s: %s: %r" % (message["m"], type(error).__name__, error)}
        if "id" in message:
            send(dict(answer, id=message["id"]))
        elif not answer["ok"]:
            sys.stderr.write(answer["e"] + "\n")
            sys.stderr.flush()
        if engine.after:
            engine.after()


if __name__ == "__main__":
    main()
