# -*- coding: utf-8 -*-
"""Names in the language of NVDA: maqamat, rhythms, instruments, effects."""
import re
import sys

import pytest

import nvda_stubs
import test_plugin_commands as commands_test

ARABIC = re.compile(u"[\u0621-\u064a]")


@pytest.fixture
def arabic(tmp_path):
    """The add-on in an Arabic NVDA, with the real catalogue."""
    _mod, e = nvda_stubs.load_plugin(tmp_path, lang="ar")
    yield e
    for p in list(e.plugins):
        p.terminate()
    nvda_stubs.load_plugin(tmp_path)        # back to English for the tests that follow


def every_name(mod):
    out = {m["n"] for m in mod.MAQ.MAQAMS} | set(mod.MAQ.MURAKKAB_NAMES.values())
    out |= {i["n"] for i in mod.IQ.IQAAT} | {i["n"] for i in mod.SYNTH.INSTRUMENTS}
    out |= set(mod.SF_ENGINE.GM_NAMES) | set(mod.SYNTH._DRUM_NAMES.values())
    out |= set(mod.FX.PRESETS) | set(mod.FX.EFFECT_NAMES.values())
    return out


def test_every_name_has_an_arabic_one_and_a_way_back(arabic):
    names = arabic.mod.NAMES
    assert len(names._GM) == 128 and set(names._MOODS) == set(arabic.mod.MAQ.MAQAM_INFO)
    for n in every_name(arabic.mod):
        said = names.say(n)
        assert ARABIC.search(said) and not re.search("[A-Za-z]", said), n
        assert names.say(names.internal(said)) == said, n
        assert names.internal(n).lower() == n.lower(), n
    assert names.say("Oud 2") == u"عود 2" and names.say("My own oud") == "My own oud"
    assert names.note("Bb") == u"سي بيمول" and names.note("E3 half-flat") == u"مي نصف بيمول 3"
    assert names.value("400 Hz") == u"400 هرتز" and names.raw_value(u"400 هرتز") == "400 Hz"
    assert names.matches([u"عود"], "Oud") and names.matches(["oud"], "Oud")


def test_other_languages_keep_the_latin_names(env):
    names = env.mod.NAMES
    for n in every_name(env.mod):
        assert names.say(n) == n
    assert names.note("Bb") == "Bb" and names.value("400 Hz") == "400 Hz"
    assert env.mod.REASONS.reason("no regions found in SFZ") == "no regions found in SFZ"


def texts(window, out):
    for a in ("_label", "_value"):
        if isinstance(getattr(window, a, None), str):
            out.append(getattr(window, a))
    out += [str(i) for i in getattr(window, "_items", [])]
    for c in getattr(window, "children", []):
        texts(c, out)


@pytest.mark.parametrize("answer", ["cancel", "ok"])
@pytest.mark.parametrize("state", sorted(commands_test.STATES))
def test_no_command_says_a_latin_name(arabic, state, answer):
    env, plugin = arabic, arabic.new_plugin()
    wx = sys.modules["wx"]
    env.chord("NVDA+shift+p")
    env.next_path = env.config_path + "/chosen.mid"
    commands_test.STATES[state](env, plugin)
    latin = re.compile(r"(?<![\w/.\\])(%s)(?![\w/.\\])" % "|".join(
        sorted((re.escape(n) for n in every_name(env.mod)), key=len, reverse=True)))
    wrong = []
    for name in commands_test.names(env.mod):
        if name in ("togglePlayMode", "openStudio"):
            continue
        env.spoken.clear()
        env.modals.clear()
        env.windows[:] = []
        env.modal_answers = [wx.ID_OK if answer == "ok" else wx.ID_CANCEL] * 6
        if not plugin.play_mode:
            env.chord("NVDA+shift+p")
        env._on_hook_thread(plugin._run_named_script, name)
        env.pump()
        out = list(env.spoken)
        for w in env.windows:
            texts(w, out)
        # The layer editor shows a file format, whose words are the same everywhere.
        wrong += [(name, t) for t in out if latin.search(t) and "[track " not in t]
        plugin._stop_everything()
        for w in env.windows:
            if w.IsShown() and w is not env.gui.mainFrame:
                w.Close()
                w.Destroy()
        plugin._dialog_flag = False
        env.pump()
    assert wrong == []


def test_typing_a_letter_finds_a_name_in_either_script(arabic):
    d = arabic.mod.MaqamInstrumentDialog
    names = [m["n"] for m in arabic.mod.MAQ.MAQAMS]
    items = ["%d. %s" % (i + 1, arabic.mod.NAMES.say(n)) for i, n in enumerate(names)]
    box = d(None, "x", items, 0, names)
    wx = sys.modules["wx"]
    for letter, expected in (("s", "Saba"), (u"ك", "Kurd"), ("s", "Sikah")):
        box.listBox.fire(wx.EVT_CHAR, key=ord(letter))
        assert names[box.listBox.GetSelection()] == expected


def test_a_project_changes_language_and_the_users_own_names_do_not(tmp_path, monkeypatch):
    import maqamat
    from studio import i18n, model, templates
    speaking = [True]
    for m in (maqamat, i18n.lib("maqamat")):
        monkeypatch.setattr(m, "_is_arabic", lambda: speaking[0])
    p = templates.takht()
    p.tracks[1].name, p.tracks[1].made = "Oud", ""          # typed by the user
    p.maqams[0][1] = "Bayati"
    p.tracks[0].name = u"عود 2"
    assert i18n.lib("saynames").say(p.maqams[0][1]) == u"بياتي"
    data = p.data() if hasattr(p, "data") else None
    speaking[0] = False
    q = model.Project.load(data)
    assert [t.name for t in q.tracks[:3]] == ["Oud 2", "Oud", "Ney"]
    assert q.maqams[0][1] == "Bayati" and q.tracks[0].fx[0].preset == "Oud"
    speaking[0] = True
    back = model.Project.load(q.data())
    assert [t.name for t in back.tracks[:3]] == [u"عود 2", "Oud", u"ناي"]
