# -*- coding: utf-8 -*-
"""Plug-ins as the user meets them: from the menu and the maqam keyboard, with the
real pipe and helper loop and a pretend audio engine at the far end."""
import json
import os
import struct
import sys
import threading
import time

import pytest

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "fixtures_src", "fake_vst_host.py")


@pytest.fixture(autouse=True)
def no_engine(monkeypatch):
    monkeypatch.setenv("MAQAM_ENGINE", "none")


@pytest.fixture
def dll(tmp_path):
    def make(name, machine=0x014C):
        f = tmp_path / name
        f.write_bytes(b"MZ".ljust(0x3C, b"\0") + struct.pack("<I", 0x80)
                      + b"\0" * 0x40 + b"PE\0\0" + struct.pack("<H", machine))
        return str(f)
    return make


@pytest.fixture
def helper(env, monkeypatch):
    """32-bit helpers are the pretend one; the 64-bit one has no Python, as on a
    normal computer."""
    real = env.mod.NATIVE.NativeBridge

    def make(python_override=None, label="64-bit", **kw):
        if label == "32-bit":
            return real(python_override=sys.executable, label=label, script=FAKE, **kw)
        return real(python_override="no-such-python", label=label, **kw)
    monkeypatch.setattr(env.mod.NATIVE, "NativeBridge", make)
    monkeypatch.setattr(env.mod.GlobalPlugin, "_find_bundled_python32",
                        lambda self: sys.executable)
    monkeypatch.setattr(real, "probe", lambda self, path, timeout=0: {
        "ok": True, "name": os.path.basename(path).split(".")[0],
        "instrument": "effect" not in path})


def wait(env, check, seconds=6.0):
    end = time.time() + seconds
    while time.time() < end:
        env.pump(0.02)
        if check():
            return True
    raise AssertionError(env.spoken)


def said(env, text):
    return any(text in str(x) for x in env.spoken)


def load(env, plugin, path):
    plugin._vst_do_load(None, path)
    wait(env, lambda: plugin._vst_loaded is not None
         and said(env, "loaded as a playable"))


def test_32_bit_plugins_need_no_64_bit_helper(env, playing, helper, dll):
    load(env, playing, dll(u"عود.dll"))
    env.press("z")
    env.release("z")
    notes = playing._vst_bridge.params(1)
    assert [bool(n[3]) for n in notes] == [True, False]
    assert notes[0][-1] == notes[1][-1]
    assert not env.thread_violations


def test_a_key_press_is_quick_while_a_plugin_loads(env, playing, helper, dll):
    load(env, playing, dll("first.dll"))
    playing._vst_do_load(None, dll("slow.dll"))
    time.sleep(0.2)
    begin = time.perf_counter()
    for key in "zxcvbnm":
        env.press(key)
        env.release(key)
    assert (time.perf_counter() - begin) / 14 < 0.05
    wait(env, lambda: said(env, "slow loaded"))


def test_a_crashed_plugin_is_announced_and_keys_play_our_sounds(env, playing, helper, dll):
    load(env, playing, dll("oud.dll"))
    playing._vst_bridge.proc.kill()
    wait(env, lambda: said(env, "oud stopped working"))
    assert playing._vst_loaded is None
    before = len(playing.synth.log)
    env.press("z")
    env.release("z")
    assert len(playing.synth.log) == before + 1


def test_a_failed_load_keeps_the_old_instrument(env, playing, helper, dll):
    load(env, playing, dll("oud.dll"))
    bridge = playing._vst_bridge
    bridge.load_instrument = lambda *a, **k: None
    bridge.last_error = "no room"
    playing._vst_do_load(None, dll("ney.dll"))
    wait(env, lambda: said(env, "Could not load that instrument: no room"))
    assert playing._vst_loaded == 1 and playing._vst_loaded_name == "oud"


def test_an_effect_without_an_instrument_is_refused_in_words(env, playing, helper, dll):
    playing._vst_do_load(None, dll("effect.dll"))
    wait(env, lambda: said(env, "Load a plug-in instrument first"))


@pytest.mark.parametrize("name,machine,words", [
    ("a.vst3", 0x8664, "need Maqamusic's own audio engine"),
    ("a.dll", 0x8664, "needs a Python installation"),
    ("a.dll", 0xAA64, "not a plug-in for this kind"),
])
def test_what_cannot_be_loaded_says_why(env, playing, helper, dll, name, machine, words):
    playing._vst_do_load(None, dll(name, machine))
    wait(env, lambda: said(env, words))


def test_first_press_starts_what_it_can_and_the_next_opens_the_menu(env, plugin, helper):
    plugin.script_nativePlugins(None)
    wait(env, lambda: said(env, "Only 32-bit plug-ins"))
    plugin.script_nativePlugins(None)
    env.pump()
    assert any("Native audio" in str(d.GetLabel() or "") or d for d in env.modals)
    assert "needs a Python" not in " ".join(map(str, env.spoken[-1:]))


def test_when_nothing_starts_the_second_press_opens_the_setup(env, plugin, monkeypatch):
    monkeypatch.setattr(plugin, "_start_native32", lambda: None)
    plugin._native_bridge = env.mod.NATIVE.NativeBridge(python_override="none")
    opened = []
    monkeypatch.setattr(plugin, "_native_setup_menu", lambda: opened.append(1))
    plugin.script_nativePlugins(None)
    wait(env, lambda: said(env, "again for setup instructions"))
    plugin.script_nativePlugins(None)
    assert opened == [1]


def test_stopping_native_audio_returns_the_keys(env, playing, helper, dll):
    load(env, playing, dll("oud.dll"))
    env.press("z")
    playing._stop_native_audio()
    assert playing._native_running() == []
    assert not playing._vst_as_instrument
    env.release("z")
    env.press("x")
    assert playing.synth.log


def test_changing_maqam_releases_a_held_plugin_note(env, playing, helper, dll):
    load(env, playing, dll("oud.dll"))
    env.press("z")
    playing._select_maqam(3)
    notes = playing._vst_bridge.params(1)
    assert [bool(n[3]) for n in notes] == [True, False]


def test_choosing_an_instrument_leaves_the_plugin(env, playing, helper, dll):
    load(env, playing, dll("oud.dll"))
    playing._select_instrument(2)
    before = len(playing.synth.log)
    env.press("z")
    env.release("z")
    assert len(playing.synth.log) == before + 1


class FakeBridge(object):
    has_reverb = has_bend_range = True
    label = "32-bit"
    last_error = ""

    def __init__(self):
        self.threads = set()
        self.value = 0.5

    def is_alive(self):
        return True

    def stop(self):
        pass

    def all_notes_off(self, vid):
        pass

    def params(self, vid):
        self.threads.add(threading.get_ident())
        return [{"index": 0, "name": "Cutoff", "unit": "Hz", "display": "440",
                 "value": self.value}]

    def change_param(self, vid, index, value):
        self.threads.add(threading.get_ident())
        self.value = value
        return {"index": 0, "name": "Cutoff", "unit": "Hz", "display": "900",
                "value": value}

    def get_state(self, vid):
        return {"uid": 1, "chunk": "AAAA"}

    def set_state(self, vid, state):
        self.restored = state
        return True


@pytest.fixture
def loaded(plugin):
    plugin._vst_bridge, plugin._vst_loaded = FakeBridge(), 1
    plugin._vst_loaded_name = u"عود: 2"
    return plugin._vst_bridge


def choose_first(dlg):
    dlg.on_choose(0)
    return 0


def typed(text):
    def answer(dlg):
        dlg.SetValue(text)
        return sys.modules["wx"].ID_OK
    return answer


def test_controls_speak_the_plugins_own_words_off_the_main_thread(env, plugin, loaded):
    env.modal_answers = [choose_first, typed("75 %")]
    plugin._vst_param_list(None)
    wait(env, lambda: said(env, "Cutoff: 900 Hz"))
    assert loaded.value == 0.75
    assert env.main_thread not in loaded.threads


def test_a_sound_is_saved_and_loaded(env, plugin, loaded, tmp_path):
    env.modal_answers = [typed(u"نغمة/دافئة")]
    plugin._vst_save_sound()
    wait(env, lambda: said(env, "Saved"))
    folder = plugin._vst_sounds_dir()
    assert os.listdir(folder) == [u"نغمة_دافئة.json"]
    env.modal_answers = [choose_first]
    plugin._vst_load_sound()
    wait(env, lambda: said(env, "Loaded"))
    assert loaded.restored == {"uid": 1, "chunk": "AAAA"}


class FakeLink(object):
    """What enginelink offers, answering at once."""
    ready = True
    live_track = None

    def __init__(self, reply=None):
        self.sent = []
        self.reply = reply or {}

    def request(self, method, params):
        self.sent.append((method, params))
        answer = self.reply.get(method, {})

        class R(object):
            def wait(self, timeout):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return R()

    def notify(self, method, params):
        self.sent.append((method, params))
        return True

    def job(self, method, params, progress, done):
        self.sent.append((method, params))
        done(True, self.reply.get(method))

    def open_live_track(self, desc, callback):
        self.desc = desc
        callback(True, {"name": "Synth"})

    def note_on(self, key, cents, vel):
        self.sent.append(("on", key, cents, vel))
        return 5

    def note_off(self, voice):
        self.sent.append(("off", voice))

    def bend(self, semitones):
        self.sent.append(("bend", semitones))

    def panic(self):
        self.sent.append(("panic",))

    def add_listener(self, fn):
        pass


def test_engine_comes_first_and_plays_quarter_tones(env, playing, helper, dll, monkeypatch):
    desc = {"format": "vst3", "path": "x", "uid": "u", "name": "Synth", "instrument": True}
    link = FakeLink({"plugin.scan": {"plugins": [desc]},
                     "fx.params": {"params": [{"index": 0, "name": "A", "text": "1", "value": 0}]}})
    eng = env.mod.NATIVE.EngineInstrument(link)
    monkeypatch.setattr(playing, "_start_engine_plugins", lambda: eng)
    load(env, playing, "x.vst3")
    assert link.desc == desc
    env.press("c")
    env.release("c")
    on, off = [e for e in link.sent if e[0] in ("on", "off")]
    assert on[2] == pytest.approx(-50, abs=1) or on[2] == pytest.approx(50, abs=1)
    assert 0 < on[3] <= 1 and off == ("off", 5)


def test_what_the_engine_refuses_goes_to_the_other_helper(env, playing, helper, dll, monkeypatch):
    link = FakeLink({"plugin.scan": {"plugins": [], "failed": [{"reason": "too old"}]}})
    eng = env.mod.NATIVE.EngineInstrument(link)
    monkeypatch.setattr(playing, "_start_engine_plugins", lambda: eng)
    load(env, playing, dll("old.dll"))
    assert playing._vst_bridge.label == "32-bit"


def test_engine_loss_is_noticed(env, playing, monkeypatch):
    eng = env.mod.NATIVE.EngineInstrument(FakeLink())
    playing._engine_plugins = playing._vst_bridge = eng
    playing._vst_loaded, playing._vst_as_instrument = eng.ID, True
    playing._engine_event("fx.crashed", {"fx": "studio-7"})
    assert playing._vst_loaded
    playing._engine_event("engine.down", {})
    assert playing._vst_loaded is None


# ---- files ----

def test_plugins_live_where_an_update_does_not_delete_them(env):
    folder = env.mod.VSTLIBRARY.default_vst_dir(create=True)
    assert folder.startswith(str(env.config_path))


def test_both_builds_of_a_plugin_are_kept(env, tmp_path):
    lib = env.mod.VSTLIBRARY
    src = tmp_path / "zip"
    for bits in ("x86", "x64"):
        (src / bits).mkdir(parents=True)
        (src / bits / "Synth.dll").write_text(bits)
    inner = src / "Big.vst3" / "Contents"
    inner.mkdir(parents=True)
    (inner / "Big.vst3").write_text("x")
    r = lib.install_plugins_from(str(src), base_dir=str(tmp_path / "cfg"))
    assert len(r["installed"]) == 3 and not r["error"]
    found = lib.find_plugins(str(tmp_path / "cfg"))
    assert [os.path.basename(p) for p in found] == ["Big.vst3", "Synth.dll", "Synth.dll"]
    assert os.path.isdir(found[0])
    # doing it again from the folder itself copies nothing onto itself
    assert not lib.install_plugins_from(str(tmp_path / "cfg" / "vst"),
                                        base_dir=str(tmp_path / "cfg"))["installed"]


def test_a_dll_of_the_wrong_kind_does_not_replace_a_working_one(env, tmp_path, dll):
    prov = env.mod.NATIVEPROVISION
    dll("bass.dll", 0x014C)
    dll("zlib1.dll", 0x8664)
    base = tmp_path / "addon"
    (base / "native").mkdir(parents=True)
    (base / "native" / "bass.dll").write_text("working")
    r = prov.install_from(str(tmp_path), base_dir=str(base))
    assert r["installed"] == []
    assert "64-bit" in r["error"]
    assert (base / "native" / "bass.dll").read_text() == "working"
    assert prov.install_from(str(tmp_path), base_dir=str(base), want="bass",
                             subdir="native32")["installed"] == ["bass.dll"]


def test_the_engine_player_over_a_real_link(env):
    from maqamKeyboard import enginelink
    here = os.path.dirname(FAKE)
    link = enginelink.EngineLink([sys.executable, "-u",
                                  os.path.join(here, os.pardir, "fake_engine.py")])
    try:
        link.start_and_wait()
        eng = env.mod.NATIVE.EngineInstrument(link)
        found = eng.probe("C:/v/Vital.vst3")
        assert found["ok"] and found["name"], eng.last_error
        r = eng.load_instrument("C:/v/Vital.vst3", desc=found["desc"])
        assert r, eng.last_error
        assert r["params"] and r["params"][0]["name"]
        p = eng.change_param(r["id"], r["params"][0]["index"], 0.25)
        assert p["value"] == pytest.approx(0.25) and p["name"], eng.last_error
        voice = eng.note_on(r["id"], 64, 100, cents=-50.0)
        assert voice and eng.note_off(r["id"], 64, voice=voice)
        state = eng.get_state(r["id"])
        assert state and eng.set_state(r["id"], state), eng.last_error
        fx = eng.fx_add("C:/v/Vital.vst3", desc=found["desc"])
        assert fx, eng.last_error
        assert eng.fx_params(fx["id"]) and eng.fx_remove(fx["id"])
    finally:
        link.stop(5)


def test_a_crashed_engine_plugin_is_offered_again(env, playing, helper, dll, monkeypatch):
    desc = {"format": "vst3", "path": "x", "uid": "u", "name": "Synth", "instrument": True}
    link = FakeLink({"plugin.scan": {"plugins": [desc]}})
    eng = playing._engine_plugins = env.mod.NATIVE.EngineInstrument(link)
    monkeypatch.setattr(playing, "_start_engine_plugins", lambda: eng)
    load(env, playing, "x.vst3")
    playing._engine_event("fx.crashed", {"fx": playing._vst_loaded})
    wait(env, lambda: said(env, "Synth stopped working"))
    assert "Load it again" in env.spoken[-1] and playing._vst_loaded is None
    shown = []
    monkeypatch.setattr(env.mod, "MaqamInstrumentDialog",
                        lambda parent, title, items, n: shown.append(items) or
                        type("D", (), {"on_choose": None})())
    dialogs = []
    monkeypatch.setattr(playing, "_run_tracked_dialog", dialogs.append)
    playing._native_menu(eng)
    env.pump()
    assert shown[0][0] == "Load it again: Synth"
    dialogs[0].on_choose(0)
    wait(env, lambda: playing._vst_loaded is not None)
    assert playing._vst_as_instrument and playing._vst_crashed is None
