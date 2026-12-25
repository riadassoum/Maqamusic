# -*- coding: utf-8 -*-
"""Every command of the plug-in, run headless in the states a player meets."""
import sys
import threading
import time

import pytest

from nvda_stubs import SilentSF


def names(mod):
    return sorted(n[7:] for n in dir(mod.GlobalPlugin) if n.startswith("script_"))


def play_some(env, plugin, keys="z x c v"):
    for k in keys.split():
        env.tap(k)


def with_recording(env, p):
    p.script_toggleRecord(None)
    play_some(env, p)
    p.script_toggleRecord(None)


def with_layers(env, p):
    p.layer_count_in = False
    for keys in ("z x c", "a s d"):
        p.script_toggleLayer(None)
        play_some(env, p, keys)
        p.script_toggleLayer(None)
    assert p._session.layer_count() == 2


def with_file(env, p):
    with_recording(env, p)
    path = env.config_path + "/tune.mid"
    env.mod.MIDIFILE.write_midi(p._current_recording_score(), path)
    p.midi_auto_play = False
    assert p._load_any_path(path)


def with_soundfont(env, p):
    p.sf_engine, p._sf_active = SilentSF(), True
    p.sf_engine.available = True
    p._sf_engine_path = env.mod._bundled_soundfont_path()


STATES = {"fresh": lambda env, p: None, "recording": with_recording, "layers": with_layers,
          "file": with_file, "soundfont": with_soundfont}


@pytest.mark.parametrize("answer", ["cancel", "ok"])
@pytest.mark.parametrize("state", sorted(STATES))
def test_every_command_runs_and_says_something(env, playing, state, answer, monkeypatch):
    # no real files are read or written outside the temporary folder
    env.next_path = env.config_path + "/chosen.mid"
    STATES[state](env, playing)
    env.pump()
    wx = sys.modules["wx"]
    silent = []
    for name in names(env.mod):
        if name in ("togglePlayMode", "openStudio"):   # each has its own tests
            continue
        env.spoken.clear()
        env.modals.clear()
        env.log.clear()
        shown = len(env.windows)
        env.modal_answers = [wx.ID_OK if answer == "ok" else wx.ID_CANCEL] * 6
        if not playing.play_mode:
            env.chord("NVDA+shift+p")
            env.spoken.clear()
        env._on_hook_thread(playing._run_named_script, name)
        env.pump()
        errors = [text for level, text in env.log if level == "error"]
        assert errors == [], name
        if not env.spoken and not env.modals and len(env.windows) == shown:
            silent.append(name)
        playing._stop_everything()
        for w in env.windows:
            if w.IsShown() and w is not env.gui.mainFrame:
                w.Close()
                w.Destroy()
        env.windows[:] = []
        playing._dialog_flag = False
        env.pump()
    assert env.hook_errors == [] and env.thread_violations == []
    # the wheel nudges only make a sound; these two have always been silent
    assert set(silent) <= {"bendUp", "bendDown"}


def test_reference_lists_every_shortcut(env, plugin):
    text = "\n".join(plugin._build_reference_lines())
    assert "Other commands" not in text
    for gesture, name in plugin._FEATURE_GESTURES.items():
        assert "  %s: %s" % (plugin._spoken_gesture(gesture),
                             getattr(plugin, name).__doc__) in text


def test_a_random_player_never_leaves_a_note_ringing(env, playing, monkeypatch):
    """Two thousand random key movements, then let go of everything."""
    # NVDA+Alt+Shift+D comes up by chance; the real window needs the real wx
    monkeypatch.setitem(sys.modules, "maqamKeyboard.studio", None)
    import random
    rnd = random.Random(39)
    playing.instrument = next(i for i, x in enumerate(env.mod.SYNTH.INSTRUMENTS)
                              if x.get("sustain"))
    keys = "q w e a s d z x c shift alt control NVDA windows leftarrow rightarrow 1 minus".split()
    down = set()
    for i in range(2000):
        k = rnd.choice(keys)
        if k in down:
            env.release(k)
            down.discard(k)
        else:
            env.press(k)
            down.add(k)
        if i % 200 == 0:
            env.pump()
            playing.drone_on = False
    for k in list(down):
        env.release(k)
    env.pump()
    playing._stop_drone()
    assert playing._active_voices == {} and playing.hold_pedal is False
    assert playing.synth.ringing == []
    assert playing._mod_down == {} and env.os_down == set()
    assert sys.modules["keyboardHandler"].currentModifiers == set()
    assert playing._pitch_target == 0
    assert env.hook_errors == [] and env.thread_violations == []


# --------------------------------------------------------------- play mode
def test_choices_made_while_playing_survive_off_and_on(env, playing):
    env.chord("NVDA+shift+n")
    env.chord("NVDA+control+pagedown")
    env.chord("NVDA+control+uparrow")
    before = (playing.speak_notes, playing.master_volume, playing.octave_shift)
    env.tap("escape")
    env.chord("NVDA+shift+p")
    assert (playing.speak_notes, playing.master_volume, playing.octave_shift) == before


def test_a_changed_setting_still_takes_effect(env, playing):
    env.tap("escape")
    env.conf["maqamKeyboard"]["masterVolume"] = 30
    env.conf["maqamKeyboard"]["transpose"] = 2
    env.chord("NVDA+shift+p")
    assert playing.master_volume == 0.3 and playing.transpose == 2


def test_no_drone_when_the_keyboard_could_not_start(env, plugin):
    env.conf["maqamKeyboard"]["startDroneOn"] = True
    plugin._unregister_raw()
    plugin._register_raw = lambda: None
    plugin.script_togglePlayMode(None)
    assert not plugin.play_mode and not plugin.drone_on and plugin.synth.ringing == []


def test_tempo_goes_one_way(env, playing):
    playing.bpm = 220
    playing.script_tempoUp(None)
    assert playing.bpm > 220


# ------------------------------------------------------------------- sound
def test_hold_pedal_lets_soundfont_notes_go(env, playing):
    with_soundfont(env, playing)
    env.chord("NVDA+control+h")
    env.tap("z")
    assert len(playing.sf_engine.ringing) == 1
    env.chord("NVDA+control+h")
    assert playing.sf_engine.ringing == []


def test_key_strength_reaches_the_builtin_sound(env, playing):
    env.conf["maqamKeyboard"]["keyVelocity"] = 40
    env.tap("z")
    env.conf["maqamKeyboard"]["keyVelocity"] = 100
    env.tap("z")
    soft, normal = playing.synth.log[-2:]
    assert soft.velocity < normal.velocity == 127


def test_a_note_struck_while_the_wheel_is_pushed_is_bent(env, playing):
    env.press("rightarrow")
    time.sleep(0.6)
    assert playing._pitch_bend == playing.bend_range
    playing.synth.bend = 0.0
    env.press("z")
    assert playing.synth.bend == playing.bend_range
    env.release("z")
    env.release("rightarrow")


def test_the_wheel_always_answers(env, playing):
    """The glide thread may be finishing just as an arrow goes down."""
    for i in range(12):
        env.press("rightarrow")
        time.sleep(0.19 + i * 0.004)
        env.release("rightarrow")
        time.sleep(0.15)
    deadline = time.time() + 2
    while playing._pitch_bend and time.time() < deadline:
        time.sleep(0.02)
    assert playing._pitch_bend == 0.0


def test_panic_stops_rhythm_and_playback_too(env, playing):
    env.chord("NVDA+shift+r")
    env.chord("NVDA+control+m")
    env.chord("NVDA+control+shift+x")
    assert not (playing.iqa_on or playing.metro_on or playing.drone_on)
    assert playing.iqa_stop.is_set() and playing.metro_stop.is_set()


# ------------------------------------------------------------ MIDI keyboard
def test_midi_keyboard_is_recorded_bent_and_released(env, playing):
    playing.instrument = next(i for i, x in enumerate(env.mod.SYNTH.INSTRUMENTS)
                              if x.get("sustain"))
    playing.script_toggleRecord(None)
    playing._midi_note_on(60, 90)
    playing._midi_pitchbend(0.5)
    assert playing.synth.bend == 1.0
    playing._midi_note_on(60, 90)      # again, with no note-off between
    assert len(playing.synth.ringing) == 1
    playing._midi_control(64, 127)
    playing._midi_note_off(60)
    assert len(playing.synth.ringing) == 1
    playing._midi_control(64, 0)
    assert playing.synth.ringing == [] and len(playing.recorded) == 2


# ------------------------------------------------------------------- layers
def test_layers_keep_their_instruments_and_drums(env, playing):
    synth = env.mod.SYNTH
    playing.layer_count_in = False
    saz = [i["n"] for i in synth.INSTRUMENTS].index("Saz")
    playing.instrument = saz
    playing.script_toggleLayer(None)
    play_some(env, playing)
    playing.script_toggleLayer(None)
    playing.instrument = synth.PERCUSSION_INDEX
    playing.script_toggleLayer(None)
    play_some(env, playing)
    playing.script_toggleLayer(None)
    tune, drums = playing._session.score.tracks
    assert drums.is_percussion and drums.channel == 9 and not tune.is_percussion
    played = [synth.PERCUSSION_LAYOUT[(0, c)] for c in range(4)]
    assert [n.pitch_midi for n in drums.notes] == played
    engine = playing._make_engine()
    playing.synth.log.clear()
    engine.note_on(200.0, program=tune.program)
    assert playing.synth.log[0].what == saz
    # and they stay so through the mixer and the arrangement
    playing._sync_mixer_strips()
    flat = playing._build_arrangement(3)
    for score in (playing._mix_score(playing._session.score), flat, playing._mix_score(flat)):
        assert [t.program for t in score.tracks] == [tune.program, drums.program]
        assert [t.is_percussion for t in score.tracks] == [False, True]
    assert len(flat.tracks[0].notes) == 3 * len(tune.notes)


def test_a_new_layer_does_not_inherit_the_old_mixer(env, playing):
    with_layers(env, playing)
    playing.script_mixSelectNext(None)
    playing.script_mixToggleMute(None)
    playing.script_autoFadeOut(None)
    playing.script_undoLayer(None)
    playing.script_toggleLayer(None)
    play_some(env, playing)
    playing.script_toggleLayer(None)
    assert len(playing._mix_score(playing._session.score).tracks) == 2 or \
        len(playing._session_mixer.strips) < 2
    playing._sync_mixer_strips()
    assert not any(s.mute for s in playing._session_mixer.strips)
    assert playing._session_automation.lane_for("volume", track=1) is None


def test_count_in_can_be_called_off(env, playing):
    playing.bpm = 240
    playing.layer_count_in = True
    playing.script_toggleLayer(None)
    playing.script_toggleLayer(None)
    env.pump(1.3)
    assert playing._session.state == "idle" and playing._count_in is None
    playing.script_toggleLayer(None)
    env.tap("escape")
    env.pump(1.3)
    assert playing._session.state == "idle"
    env.chord("NVDA+shift+p")
    playing.script_toggleLayer(None)
    env.pump(1.3)
    assert playing._session.state == "recording" and env.thread_violations == []


# ------------------------------------------------------------ scores, files
def test_a_recording_with_drums_and_two_instruments_becomes_a_score(env, playing):
    synth = env.mod.SYNTH
    playing.script_toggleRecord(None)
    for inst in (1, 4, synth.PERCUSSION_INDEX):
        playing.instrument = inst
        play_some(env, playing)
    score = playing._current_recording_score()
    assert [len(t.notes) for t in score.tracks] == [4, 4, 4]
    assert [t.is_percussion for t in score.tracks] == [False, False, True]


def test_copying_a_score_loses_nothing(env, playing):
    S = env.mod.SCORE
    score = S.Score()
    score.set_tempo(90)
    score.set_tempo(140, tick=960)
    score.time_signatures.append(S.TimeSignature(960, 10, 8))
    score.title = "Longa"
    track = score.add_track(S.Track("d", 0, 9, is_percussion=True))
    track.pan = -0.5
    track.add(S.Note(38, 0, 10))
    new = playing._copy_score(score)
    assert [(t.tick, t.bpm) for t in new.tempos] == [(0, 90), (960, 140)]
    assert new.time_signatures[1].numerator == 10 and new.title == "Longa"
    assert new.tracks[0].is_percussion and new.tracks[0].pan == -0.5
    new.tracks[0].notes[0].pitch_midi = 1
    assert score.tracks[0].notes[0].pitch_midi == 38


def test_next_file_walks_every_kind_and_past_a_broken_one(env, playing, tmp_path):
    with_recording(env, playing)
    playing.midi_auto_play = False
    score = playing._current_recording_score()
    for name in ("a.mid", "c.midi", "d.kar"):
        env.mod.MIDIFILE.write_midi(score, str(tmp_path / name))
    (tmp_path / "b.mid").write_bytes(b"broken")
    assert playing._load_any_path(str(tmp_path / "a.mid"))
    seen = []
    for _i in range(4):
        playing.script_midiNextFile(None)
        seen.append(playing._midi_file_path.replace("\\", "/").rsplit("/", 1)[1])
    assert seen == ["b.mid", "c.midi", "d.kar", "a.mid"]


def test_live_sound_comes_back_after_a_file_ends(env, playing):
    with_recording(env, playing)
    with_soundfont(env, playing)
    modes = []
    playing.sf_engine.set_file_mode = modes.append
    playing.sf_program = 73
    score = playing._current_recording_score()
    score.tracks[0].notes = score.tracks[0].notes[:1]
    score.tracks[0].program = 5
    playing._play_loaded_score(score)
    deadline = time.time() + 3
    while playing._session_player.is_playing or not playing.synth or len(modes) < 2:
        assert time.time() < deadline
        time.sleep(0.02)
    assert modes[-1] is False and playing.sf_engine.program == 73


def test_loop_repeats_what_is_playing_not_the_loaded_file(env, playing):
    with_layers(env, playing)
    loaded = env.mod.SCORE.Score()
    playing._loaded_score = loaded
    started = []
    playing.script_playLayers(None)
    playing.script_toggleLoop(None)
    player = playing._session_player
    player.play = started.append
    player.on_finished()
    assert started == [playing._session.score]


def test_stop_says_whether_anything_was_playing(env, playing):
    playing.script_stopStudio(None)
    assert env.last() == "Nothing is playing."


# ---------------------------------------------------------------- dialogs
def test_a_late_closing_dialog_does_not_uncover_the_next(env, playing):
    wx = sys.modules["wx"]
    first, second = wx.Dialog(None), wx.Dialog(None)
    playing._run_tracked_dialog(first)
    playing._run_tracked_dialog(second)
    first.Destroy()
    assert playing._dialog_open
    second.Destroy()
    assert not playing._dialog_open


# ----------------------------------------------------------- the way out
def test_terminate_leaves_no_threads(env, playing):
    before = set(threading.enumerate())
    env.chord("NVDA+shift+r")
    env.chord("NVDA+control+m")
    env.press("rightarrow")
    playing.terminate()
    deadline = time.time() + 3
    while set(threading.enumerate()) - before and time.time() < deadline:
        time.sleep(0.02)
    assert set(threading.enumerate()) - before == set()


def test_a_failing_studio_says_so(env, playing, monkeypatch):
    monkeypatch.setitem(sys.modules, "maqamKeyboard.studio", None)
    env.chord("NVDA+alt+shift+d")
    assert env.last() == "The studio is not available."


def test_the_studio_is_opened_and_closed_as_agreed(env, playing, monkeypatch):
    """The call the studio window answers to: open_studio(speak=, config_dir=,
    play_state=) on the main thread, and close_studio(quiet=True) on the way out."""
    import types
    calls = []
    window = types.ModuleType("maqamKeyboard.studio.window")
    window.open_studio = lambda **kw: calls.append(("open", kw))
    window.close_studio = lambda quiet=False: calls.append(("close", quiet))
    studio = types.ModuleType("maqamKeyboard.studio")
    studio.window = window
    monkeypatch.setitem(sys.modules, "maqamKeyboard.studio", studio)
    monkeypatch.setitem(sys.modules, "maqamKeyboard.studio.window", window)
    env.chord("NVDA+alt+shift+d")
    kind, kw = calls[0]
    assert kind == "open" and sorted(kw) == ["config_dir", "play_state", "speak"]
    assert kw["config_dir"].startswith(env.config_path)
    kw["speak"]("ready")
    assert env.last() == "ready"
    playing.terminate()
    assert calls[1] == ("close", True)


def test_studio_rows_are_offered_to_the_studio_only_once_it_exists(env, plugin, monkeypatch):
    import types
    name = "maqamKeyboard.studio.window"
    classes = []
    monkeypatch.setitem(sys.modules, name, None)
    plugin.chooseNVDAObjectOverlayClasses(object(), classes)
    assert classes == []
    window = types.ModuleType(name)
    window.choose_overlay = lambda obj, found: found.insert(0, "quiet")
    monkeypatch.setitem(sys.modules, name, window)
    plugin.chooseNVDAObjectOverlayClasses(object(), classes)
    assert classes == ["quiet"]

    def broken(obj, found):
        raise RuntimeError("window is gone")
    window.choose_overlay = broken
    plugin.chooseNVDAObjectOverlayClasses(object(), classes)
    assert not [text for level, text in env.log if level == "error"]
