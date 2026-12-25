# -*- coding: utf-8 -*-
"""The bundled 32-bit Python and BASS libraries with a real VST2 plug-in, run
under Wine (or on Windows). Slow and needs a cross compiler, so it only runs when
asked for: MAQAMUSIC_WINE_TESTS=1, with WINEPREFIX set as usual."""
import json
import os
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "globalPlugins", "maqamKeyboard")
GXX = shutil.which("i686-w64-mingw32-g++")

pytestmark = pytest.mark.skipif(
    not os.environ.get("MAQAMUSIC_WINE_TESTS") or not GXX
    or not (os.name == "nt" or shutil.which("wine")),
    reason="set MAQAMUSIC_WINE_TESTS=1 with mingw and wine installed")


def win(path):
    return str(path) if os.name == "nt" else "Z:" + str(path).replace("/", "\\")


SCRIPT = r'''
import json, os, sys, time, ctypes
sys.path.insert(0, %(plugin)r)
import nativebridge
os.environ["MAQAMUSIC_BASS_DEVICE"] = "0"
os.environ["MQTEST_LOG"] = %(log)r
out = {}
died = []
b = nativebridge.NativeBridge(python_override=sys.executable, on_exit=died.append)
out["start"] = b.start(timeout=60), b.last_error
def mark(name):
    b.params(vid)               # everything before this has been handled
    time.sleep(0.3)
    with open(%(log)r, "a") as f:
        f.write("## %%s\n" %% name)
r = b.probe(%(synth)r); out["probe"] = r
r = b.load_instrument(%(synth)r); out["load"] = r
vid = r["id"]
mark("note")
v = b.note_on(vid, 64, 100, cents=-50.0)
mark("off")
b.note_off(vid, 64, voice=v)
mark("silence")
b.all_notes_off(vid)
mark("reverb send")
b.cc(vid, 91, 60)
mark("end")
b.set_param(vid, 0, 0.75)
state = b.get_state(vid)
b.set_param(vid, 0, 0.1)
out["restored"] = b.set_state(vid, state)
out["level"] = b.params(vid)[0]
out["effect"] = b.fx_add(%(effect)r, host=vid)
out["effect alone"] = b.fx_add(%(effect)r), b.last_error
out["effect as instrument"] = b.load_instrument(%(effect)r), b.last_error
out["replaced"] = b.load_instrument(%(synth)r, replace=vid)["id"]
out["old is gone"] = b.params(vid)
b.set_param(out["replaced"], 2, 1.0)
end = time.time() + 10
while not died and time.time() < end:
    time.sleep(0.05)
out["died"] = len(died)
with open(%(result)r, "w", encoding="utf-8") as f:
    json.dump(out, f)
os._exit(0)
'''


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = tmp_path_factory.mktemp("vst") / u"أدوات عود"
    d.mkdir()
    for name, extra in ((u"عود.dll", []), ("effect.dll", ["-DPROBE_EFFECT"])):
        # the cross linker cannot write a non-Latin name on every system
        subprocess.check_call(
            [GXX, "-O2", "-shared", "-static",
             "-I" + os.path.join(ROOT, "engine", "third_party", "vst2", "include"),
             os.path.join(HERE, "fixtures_src", "vst2probe.cpp"),
             "-o", str(d.parent / "tmp.dll")] + extra)
        os.replace(str(d.parent / "tmp.dll"), str(d / name))
    script = d / "run.py"
    script.write_text(SCRIPT % {
        "plugin": win(PLUGIN), "log": win(d.parent / "log.txt"),
        "synth": win(d / u"عود.dll"), "effect": win(d / "effect.dll"),
        "result": win(d.parent / "result.json")}, encoding="utf-8")
    cmd = [os.path.join(PLUGIN, "python32", "python.exe"), win(script)]
    if os.name != "nt":
        cmd = (["xvfb-run", "-a"] if shutil.which("xvfb-run") else []) + ["wine"] + cmd
    p = subprocess.run(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=180)
    result = d.parent / "result.json"
    assert result.exists(), p.stdout.decode("utf-8", "replace")[-3000:]
    log = (d.parent / "log.txt").read_text().split("## ")
    out = json.loads(result.read_text(encoding="utf-8"))
    out["log"] = {}
    for part in log[1:]:
        name, _nl, body = part.partition("\n")
        out["log"][name] = [l.split()[1:4] for l in body.splitlines()
                            if l.startswith("midi")]
    return out


def test_loads_from_an_arabic_path_and_reads_its_text(run):
    assert run["start"][0], run["start"][1]
    assert run["probe"]["instrument"]
    assert run["load"]["info"]["name"] == "Probe Synth"
    level = run["load"]["params"][0]
    assert (level["name"], level["unit"], level["display"]) == ("Level", "x", "0.25")


def test_quarter_tone_and_release(run):
    bend, on = run["log"]["note"]
    assert bend[0][0] == "e" and on == ["9" + bend[0][1], "40", "64"]
    value = int(bend[1], 16) | int(bend[2], 16) << 7
    assert (value - 8192) / 8192.0 * 200 == pytest.approx(-50, abs=0.05)
    assert run["log"]["off"] == [[on[0], "40", "00"]] \
        or run["log"]["off"][0][:2] == ["8" + bend[0][1], "40"]


def test_silence_and_effect_send_are_the_right_midi_messages(run):
    sent = {tuple(m[:2]) for m in run["log"]["silence"]}
    for ch in "0123456789abcdef":
        assert ("b" + ch, "7b") in sent and ("b" + ch, "78") in sent
    assert ["b0", "5b", "3c"] in run["log"]["reverb send"]


def test_sound_is_restored(run):
    assert run["restored"]
    assert run["level"]["value"] == pytest.approx(0.75, abs=0.001)


def test_effects(run):
    assert run["effect"]["info"]["name"] == "Probe Effect"
    assert run["effect alone"][0] is None
    assert "effect, not an instrument" in run["effect as instrument"][1]


def test_replacing_frees_the_old_one(run):
    assert run["old is gone"] == []


def test_a_real_crash_is_noticed(run):
    assert run["died"] == 1
