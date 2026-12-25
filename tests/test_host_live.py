# -*- coding: utf-8 -*-
"""The live keyboard on the real engine with real plug-in files.

Our own test plug-ins (engine/tests/plugins) are loaded by the shipped Windows
engine through the add-on's own code, up to the key that is pressed. Needs the
test plug-ins (engine/build-host64 and build-host32, or MAQAM_TEST_PLUGINS64 and
MAQAM_TEST_PLUGINS32) and, away from Windows, wine; skipped otherwise."""
import os
import shutil
import time

import pytest

from test_vst_plugin import load, wait

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, os.pardir, "globalPlugins", "maqamKeyboard", "engine", "maqamengine.exe")
ROOTS = {bits: os.environ.get("MAQAM_TEST_PLUGINS%d" % bits) or
         os.path.join(HERE, os.pardir, "engine", "build-host%d" % bits) for bits in (32, 64)}


def built(kind, name, bits, odd=False):
    ext = "dll" if kind == "vst2" else kind
    return os.path.abspath(os.path.join(ROOTS[bits], "plugins-odd" if odd else "plugins", kind,
                                        "test_%s_%s.%s" % (kind, name, ext)))


pytestmark = pytest.mark.skipif(
    not (os.path.isfile(ENGINE) and all(os.path.isfile(built("vst2", "oldmain", b)) for b in ROOTS)
         and (os.name == "nt" or (shutil.which("wine") and shutil.which("xvfb-run")
                                  and os.environ.get("MAQAMUSIC_WINE_TESTS")))),
    reason="needs the Windows test plug-ins, and MAQAMUSIC_WINE_TESTS=1 with wine")


def seen(path):
    return path if os.name == "nt" else "Z:" + path.replace("/", "\\")


@pytest.fixture
def engine(env):
    from maqamKeyboard import enginelink
    command = [os.path.abspath(ENGINE)]
    if os.name != "nt":
        command = ["xvfb-run", "-a", "wine"] + command
    link = enginelink.EngineLink(command)
    link.start_and_wait(60)
    link.request("device.open", {"type": "null"}).wait(30)
    yield env.mod.NATIVE.EngineInstrument(link)
    link.stop(10)


def loudness(eng):
    got = eng.link.request("meter.get", {}).wait(10)
    return max(got["live"]["peakL"], got["live"]["peakR"])


def heard(eng, yes, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if (loudness(eng) > -60) == yes:
            return True
        time.sleep(0.05)
    return False


# (format, name, bits): among them a 32-bit VST2 that only has the old entry "main".
PLUGINS = [("vst2", "oldmain", 32, "pitch-bend"), ("vst2", "sine", 64, "pitch-bend"),
           ("vst3", "sine", 64, "per-note"), ("vst3", "sine", 32, "per-note"),
           ("clap", "sine", 64, "per-note"), ("clap", "sine", 32, "per-note"),
           ("vst2", "globalbend", 32, "copies"), ("vst3", "mpe", 64, "pitch-bend")]


@pytest.mark.parametrize("kind,name,bits,tuning", PLUGINS)
def test_a_real_plugin_is_loaded_and_played(engine, kind, name, bits, tuning):
    path = built(kind, name, bits, odd=name in ("globalbend", "mpe"))
    found = engine.probe(seen(path))
    assert found["ok"] and found["instrument"], found
    assert found["desc"]["bits"] == bits and found["desc"]["tuningVerified"]
    r = engine.load_instrument(seen(path), desc=found["desc"])
    assert r, engine.last_error
    assert r["info"]["microtuning"] == tuning and r["info"]["verified"]
    assert [p["name"] for p in r["params"]][:2] == ["Volume", "Mode"]
    if kind != "clap":
        assert r["programs"][1] == "Second" and engine.set_program(r["id"], 1)["ok"]
    vol = r["params"][0]["index"]
    assert engine.change_param(r["id"], vol, 0.75)["value"] == pytest.approx(0.75, abs=1e-4)
    state = engine.get_state(r["id"])
    engine.change_param(r["id"], vol, 0.1)
    assert engine.set_state(r["id"], state), engine.last_error
    assert engine.params(r["id"])[0]["value"] == pytest.approx(0.75, abs=1e-4)
    assert not heard(engine, True, 0.3)
    voice = engine.note_on(r["id"], 64, 100, cents=-50.0)
    assert heard(engine, True)
    engine.note_off(r["id"], 64, voice=voice)
    assert heard(engine, False)


def test_from_the_key_to_the_plugin(env, playing, engine, monkeypatch):
    """The add-on's own way: choose the file, press a key, hear the plug-in."""
    monkeypatch.setattr(playing, "_start_engine_plugins", lambda: engine)
    playing._engine_plugins = engine
    engine.link.add_listener(playing._engine_event)
    load(env, playing, seen(built("vst2", "oldmain", 32)))
    assert playing._vst_bridge is engine
    env.press("z")
    assert heard(engine, True)
    env.release("z")
    assert heard(engine, False)


def test_a_plugin_that_crashes_while_played(env, playing, engine, monkeypatch):
    monkeypatch.setattr(playing, "_start_engine_plugins", lambda: engine)
    playing._engine_plugins = engine
    engine.link.add_listener(playing._engine_event)
    load(env, playing, seen(built("vst2", "trouble", 32, odd=True)))
    trouble = [p for p in engine.params(engine.ID) if p["name"] == "Trouble"][0]
    env.press("z")
    assert heard(engine, True)
    engine.change_param(engine.ID, trouble["index"], 0.7)
    wait(env, lambda: playing._vst_loaded is None, 15)      # noticed and told
    env.release("z")
    assert engine.link.ready                                # the engine lives on
    r = engine.load_instrument(seen(built("clap", "sine", 64)))
    assert r, engine.last_error
    engine.note_on(r["id"], 64, 100)
    assert heard(engine, True)


def test_a_file_that_kills_whoever_loads_it(engine):
    found = engine.probe(seen(built("vst3", "crashload", 64, odd=True)))
    assert not found["ok"] and "crashed" in found["error"], found
    assert engine.link.ready
