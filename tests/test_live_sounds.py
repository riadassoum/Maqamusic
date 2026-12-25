# -*- coding: utf-8 -*-
"""Sounds and styles of other keyboards on the live keyboard, layers and studio."""
import os
import sys
import threading
import time

import pytest

import sounds_help
from nvda_stubs import SilentSF
from test_live_intonation import named, wait
from test_soundsets_core import kmp, ksf
from test_soundsets_korgpa import make_set
from test_soundsets_style import make_style


@pytest.fixture
def sounds(env, playing):
    playing.sf_engine = SilentSF()
    lib = env.mod.SOUNDLIB
    playing._sounds = lib.Sounds(playing, sounds_help.FakeSets(), env.mod.SFZ_ENGINE,
                                 str(env.config_path) + "_sounds", playing._on_main, playing._msg)
    return playing._sounds


def run(env, job, *args):
    out = []
    assert job(*(args + (lambda result, error: out.append((result, error)),)))
    wait(env, lambda: out)
    return out[0]


def loaded(env, sounds, tmp_path, name="Set.fke"):
    (entry, _w), error = run(env, sounds.load, str(tmp_path / name))
    assert error == ""
    return entry, {i["name"]: i for i in entry["items"]}


def level(plugin):
    left, right = [0.0] * 2048, [0.0] * 2048
    plugin._samplers.render(left, right, 2048)
    return max(abs(x) for x in left)


def test_library_is_remembered_searched_and_forgotten(env, sounds, tmp_path):
    entry, items = loaded(env, sounds, tmp_path)
    assert sounds.library.search()[-1][1]["name"] == "Locked"
    loaded(env, sounds, tmp_path)
    loaded(env, sounds, tmp_path, "Other.fke")
    sounds.library.toggle_favourite(entry, items["Ney"])
    again = env.mod.SOUNDLIB.Library(str(env.config_path) + "_sounds")
    assert [s["name"] for s in again.sets] == ["Set", "Other"]
    assert again.search()[0][1]["name"] == "Ney"
    assert [i["name"] for _s, i in again.search("oud set")] == ["Oud"]
    assert [i["name"] for _s, i in again.search(kind="kit")] == ["Arabic Kit"] * 2
    again.remove(again.sets[0])
    assert again.favourites == [] and len(again.sets) == 1


def test_a_damaged_library_is_no_reason_to_fail(env, sounds, tmp_path):
    for text in ("{", "[]", '{"sets": [1]}', '{"sets": [], "favourites": 3}'):
        (tmp_path / "soundsets.json").write_text(text)
        assert env.mod.SOUNDLIB.Library(str(tmp_path)).sets == []


def test_refusals_come_as_sentences(env, sounds, tmp_path):
    assert run(env, sounds.load, str(tmp_path / "bad.fke")) == (
        None, "This file is protected, so it cannot be read.")
    entry, items = loaded(env, sounds, tmp_path)
    assert "own memory" in run(env, sounds.use, entry, items["Locked"])[1]


def test_loading_leaves_the_main_thread_free_and_can_be_cancelled(env, sounds, tmp_path):
    sounds.soundsets.gate = threading.Event()
    out = []
    began = time.time()
    sounds.load(str(tmp_path / "Set.fke"), lambda r, e: out.append((r, e)))
    assert time.time() - began < 0.2
    assert not sounds.load("x", None)       # one at a time
    wait(env, lambda: any("percent" in t for t in env.spoken))
    sounds.worker.cancel()
    wait(env, lambda: out)
    assert out[0][1] is None and not sounds.library.sets and not sounds.worker.busy


def test_a_program_goes_on_the_keys_with_its_quarter_tones(env, playing, sounds, tmp_path):
    entry, items = loaded(env, sounds, tmp_path)
    assert run(env, sounds.use, entry, items["Oud"])[1] == ""
    freqs = []
    note_on = playing.sfz_engine.note_on
    playing.sfz_engine.note_on = lambda f, **k: freqs.append(f) or note_on(f, **k)
    env.press("c")
    assert level(playing) > 0.01
    env.release("c")
    m = env.mod.MAQ
    assert freqs == [pytest.approx(m.freq_for(m.MAQAMS[0], 2, 0, 0))]
    assert playing._current_instrument_name() == "Oud"
    playing._select_instrument(0)
    assert not playing._sfz_active


def test_a_kit_answers_on_the_drum_keys(env, playing, sounds, tmp_path):
    entry, items = loaded(env, sounds, tmp_path)
    run(env, sounds.use, entry, items["Arabic Kit"])
    hits = []
    playing.sfz_engine.note_on = lambda f, velocity=0, key=None: hits.append(key)
    env.press("z")
    env.release("z")
    assert hits == [sys.modules["synth"].PERCUSSION_LAYOUT[(0, 0)]]


def test_a_loaded_program_is_heard_though_the_drum_kit_was_chosen(env, playing, sounds, tmp_path):
    playing.instrument = sys.modules["synth"].PERCUSSION_INDEX
    entry, items = loaded(env, sounds, tmp_path)
    run(env, sounds.use, entry, items["Oud"])
    playing.synth.log = []
    env.press("z")
    assert level(playing) > 0.01 and not playing.synth.log
    env.release("z")


def record_layer(env, playing):
    playing.layer_count_in = False
    playing._toggle_layer()
    env.press("z")
    time.sleep(0.05)
    env.release("z")
    playing._toggle_layer()


def test_layers_keep_and_take_sounds(env, playing, sounds, tmp_path):
    entry, items = loaded(env, sounds, tmp_path)
    record_layer(env, playing)
    run(env, sounds.use, entry, items["Oud"])
    record_layer(env, playing)
    tracks = playing._session.score.tracks
    assert not tracks[0].sound and tracks[1].sound.endswith("Oud.sfz")
    assert run(env, sounds.give_layer, 0, entry, items["Ney"])[1] == ""
    playing._select_instrument(0)
    played = {}
    for name in ("Oud", "Ney"):
        engine = playing._samplers.get(os.path.join(sounds.soundsets.cache, name + ".sfz"))
        engine.note_on = lambda f, velocity=0, key=None, name=name: played.setdefault(name, f)
    for play in (playing._start_session_playback, lambda: playing.script_mixPlay(None),
                 lambda: playing.script_arrangePlay(None)):
        played.clear()
        play()
        wait(env, lambda: len(played) == 2)
        playing._stop_session_playback()
    assert tracks[0].program < 128 and playing._session.layer_count() == 2


def test_style_as_rhythm(env, playing, sounds, tmp_path):
    entry, items = loaded(env, sounds, tmp_path)
    style, error = run(env, sounds.use, entry, items["Baladi"])
    assert error == ""
    sf = playing.sf_engine
    drums = []
    sf.play_drum = lambda key, velocity=0: drums.append(key)
    playing._use_style(style, "all")
    assert playing.bpm == 240
    wait(env, lambda: drums.count(36) >= 2)
    # The bass has a sound of its own set; the chord's is locked, so General MIDI
    # would play it, but under Rast a style leaves out its third.
    assert list(style.sounds) == ["program:Oud"] and not sf.log
    assert level(playing) > 0.005
    playing._select_maqam(named(env, "Ajam"))
    wait(env, lambda: sf.log)
    assert all(v.what == 24 for v in sf.log)
    env.chord("NVDA+alt+shift+n")
    wait(env, lambda: 40 in drums)
    assert 45 in drums[:drums.index(40)]
    env.chord("NVDA+shift+r")
    assert not playing.iqa_on
    wait(env, lambda: not sf.ringing)
    env.chord("NVDA+shift+r")
    assert "Baladi" in env.spoken[-1]
    wait(env, lambda: playing._style_running is not None)
    env.chord("NVDA+alt+shift+e")
    wait(env, lambda: not playing.iqa_on)
    assert drums[-1] == 49
    playing._select_iqa(0)
    assert playing._style is None


def test_stop_all_ends_a_style_and_a_preview(env, playing, sounds, tmp_path):
    entry, items = loaded(env, sounds, tmp_path)
    assert run(env, sounds.preview, entry, items["Baladi"])[1] == ""
    assert sounds.previewing and playing._style is None
    playing._stop_everything()
    assert not sounds.previewing
    assert run(env, sounds.preview, entry, items["Oud"])[1] == ""
    wait(env, lambda: level(playing) > 0.01)
    assert not playing._sfz_active


def test_a_broken_style_says_so(env, playing, sounds):
    style = sounds_help.Style()
    style.render = lambda *a, **k: 1 / 0
    playing._use_style(style, "drums")
    wait(env, lambda: any("The style stopped" in t for t in env.spoken))
    assert not playing.iqa_on


def test_real_korg_files_end_to_end(env, playing, tmp_path):
    folder = tmp_path / "Oud"
    folder.mkdir()
    (folder / "A.KSF").write_bytes(ksf("low"))
    (folder / "OUD.KMP").write_bytes(kmp("Oud", [(69, 127, 0, 0, "A.KSF")]))
    playing.sf_engine = SilentSF()
    sounds = playing._ensure_sounds()
    assert sounds is not None
    (entry, _w), error = run(env, sounds.load, str(folder))
    assert error == "" and entry["items"]
    assert run(env, sounds.use, entry, entry["items"][0])[1] == ""
    env.press("z")
    assert level(playing) > 0.001
    env.release("z")


def test_style_score_for_the_studio(env):
    score, marks = env.mod.SOUNDLIB.style_score(sounds_help.Style(), env.mod.SCORE)
    assert [m[1] for m in marks] == ["Main A", "Main B", "Fill B", "Ending"]
    assert len(score.tracks) == 3 and sum(t.is_percussion for t in score.tracks) == 1


def test_keys_and_reference(env, playing):
    text = "\n".join(playing._build_reference_lines())
    for key in ("NVDA+alt+shift+k", "NVDA+alt+shift+n", "NVDA+alt+shift+e"):
        assert key in text
    names = [n for n in playing._command_map.values()]
    assert {"loadSounds", "nextStylePart", "endStyle"} <= set(names)
    assert "Other commands" not in text


def test_a_real_yamaha_style_as_rhythm(env, playing, tmp_path):
    (tmp_path / "Baladi.sty").write_bytes(make_style())
    playing.sf_engine = sf = SilentSF()
    sf.play_drum = lambda key, velocity=0: drums.append((key, velocity))
    drums = []
    sounds = playing._ensure_sounds()
    (entry, _w), error = run(env, sounds.load, str(tmp_path / "Baladi.sty"))
    assert error == ""
    item = next(i for i in entry["items"] if i["kind"] == "style")
    style, error = run(env, sounds.use, entry, item)
    assert error == ""
    playing._use_style(style, "all")
    playing.bpm = 240
    wait(env, lambda: drums and sf.log)
    assert all(1 <= v <= 127 for _k, v in drums)
    assert all(0 <= v.what < 128 for v in sf.log)
    assert playing._style_running.error is None
    playing._stop_everything()
    wait(env, lambda: not sf.ringing)
    score, marks = env.mod.SOUNDLIB.style_score(style, env.mod.SCORE)
    assert marks and score.tracks


def test_a_real_korg_set_on_the_keys(env, playing, tmp_path):
    playing.sf_engine = SilentSF()
    sounds = playing._ensure_sounds()
    (entry, _w), error = run(env, sounds.load, str(make_set(tmp_path / "Riad.SET")))
    assert error == ""
    items = {i["name"]: i for i in entry["items"]}
    assert run(env, sounds.use, entry, items["Oud Riad"])[1] == ""
    env.press("z")
    assert level(playing) > 0.001
    env.release("z")
    assert "built into" in run(env, sounds.use, entry, items["Factory"])[1]
    assert playing._sfz_name == "Oud Riad"
    assert run(env, sounds.use, entry, items["Takht kit"])[1] == "" and playing._sfz_is_kit


def octave_test_file(tmp_path, root):
    """A 440 Hz tone that claims to be `root`."""
    folder = tmp_path / ("r%d" % root)
    folder.mkdir()
    (folder / "A.KSF").write_bytes(ksf("low", n=20000, loop=(0, 19999)))
    (folder / "OUD.KMP").write_bytes(kmp("Oud", [(root, 127, 0, 0, "A.KSF")]))
    return str(folder)


@pytest.mark.parametrize("root, shift", ((69, 0), (81, 1), (57, -1), (93, 2), (72, 0)))
def test_a_sound_in_the_wrong_register_is_offered_a_shift(env, playing, tmp_path, root, shift):
    playing.sf_engine = SilentSF()
    sounds = playing._ensure_sounds()
    (entry, _w), error = run(env, sounds.load, octave_test_file(tmp_path, root))
    item = entry["items"][0]
    assert run(env, sounds.use, entry, item) == (shift, "")
    first = playing._sfz_path
    assert "octave" not in first                            # offered, not applied
    sounds.library.set_octave(entry, item, shift)
    assert run(env, sounds.use, entry, item) == (0, "")     # settled: not offered again
    assert ("octave" in playing._sfz_path) == bool(shift)
    again = env.mod.SOUNDLIB.suggested_shift(env.mod.SFZ_ENGINE.SFZEngine, playing.sfz_engine.inst)
    assert again == 0
    assert env.mod.SOUNDLIB.Library(os.path.dirname(sounds.library._file)).octave(
        entry, item) == shift
    for_studio, error = run(env, sounds.for_studio, entry, item)
    assert error == "" and ("octave" in for_studio) == bool(shift)


def test_a_shift_never_wraps_round_the_keyboard(env, tmp_path):
    lib, path = env.mod.SOUNDLIB, tmp_path / "x.sfz"
    path.write_text("// lokey=5\n\n" + "".join(
        "<region>\nsample=lokey=3.wav\nlokey=%d hikey=%d pitch_keycenter=%d\n\n" % k
        for k in ((0, 10, 5), (11, 60, 40), (61, 127, 70))))
    up = open(lib.shifted_sfz(str(path), 1)).read()
    assert up.count("<region>") == 2 and "lokey=0 hikey=48 pitch_keycenter=28" in up
    assert "lokey=49 hikey=127 pitch_keycenter=58" in up and up.count("sample=lokey=3.wav") == 2
    down = open(lib.shifted_sfz(str(path), -3)).read()
    assert "lokey=0 hikey=46 pitch_keycenter=41" in down and "lokey=97 hikey=127" in down
    low = open(lib.shifted_sfz(str(path), 1)).read()
    assert "=-" not in low
