# -*- coding: utf-8 -*-
"""The editor, MIDI tools, practice and layer windows' helpers, and the studio
commands around them, driven on the real plug-in with silent engines."""
import json
import os
import sys
import time

import pytest


def said(env, text):
    return any(text in str(x) for x in env.spoken)


def hear(plugin):
    """Record what phrases would sound, without waiting for them."""
    heard = []
    plugin._play_freq_sequence = lambda freqs, note_seconds=0.3, gap=0.0: \
        heard.extend(freqs)
    return heard


def make_score(mod, notes=((60, 0), (64, 480)), **track):
    s = mod.SCORE.Score()
    t = s.new_track(name="Tune", program=40)
    for k, v in track.items():
        setattr(t, k, v)
    for pitch, start in notes:
        t.add(mod.SCORE.Note(pitch, start, 240, 100))
    return s


def maqam(mod, name):
    return [m["n"] for m in mod.MAQ.MAQAMS].index(name)


# ---- note editor ----

def test_a_note_is_said_once_in_the_editor_window(env, plugin):
    heard = hear(plugin)
    s = make_score(env.mod)
    plugin._loaded_score = s
    plugin._ensure_editor()
    env.mod._NoteEditorHost(plugin).preview(s.tracks[0].notes[0])
    env.pump()
    assert heard and env.spoken == []


def test_undo_after_deleting_the_only_note(env, plugin):
    hear(plugin)
    plugin._loaded_score = make_score(env.mod, ((60, 0),))
    plugin.script_editDeleteNote(None)
    plugin.script_editUndo(None)
    assert len(plugin._loaded_score.all_notes()) == 1


def test_previewed_soundfont_note_is_released(env, plugin):
    class Engine(object):
        on, off = [], []

        def note_on(self, f, velocity=0):
            self.on.append(f)
            return f

        def note_off(self, h):
            self.off.append(h)

        def __getattr__(self, name):
            return lambda *a, **k: None
    plugin.sf_engine, plugin._sf_active = Engine(), True
    plugin._sound_note(env.mod.SCORE.Note(60, 0, 240, 90))
    env.pump(0.8)
    assert plugin.sf_engine.on and plugin.sf_engine.on == plugin.sf_engine.off


def test_a_new_phrase_ends_the_one_before(env, plugin):
    first = plugin._new_phrase()
    second = plugin._new_phrase()
    assert first.is_set() and not second.is_set()


# ---- tonic ----

def test_sikah_stands_on_its_half_flat(env, plugin):
    mod = env.mod
    plugin.maqam = maqam(mod, "Sikah")
    m = plugin._current_maqam_dict()
    assert plugin._current_tonic_for_maqam(m) == 63.5
    plugin.transpose = 2
    tonic = plugin._current_tonic_for_maqam(m)
    f = 440.0 * 2 ** ((tonic - 69) / 12.0)
    key = mod.MAQ.freq_for(m, 0, 1, plugin.transpose)
    assert abs(1200 * __import__("math").log2(f / key)) % 1200 == pytest.approx(0, abs=0.5)


@pytest.mark.parametrize("name", ["Sikah", "Rast", "Awj Ara", "Hijaz"])
@pytest.mark.parametrize("transpose", [0, 3])
def test_a_phrase_played_back_on_the_keys_is_marked_right(env, playing, name, transpose):
    playing.maqam, playing.transpose = maqam(env.mod, name), transpose
    host = env.mod._PracticeHost(playing)
    host.begin_capture()
    n = len(playing._current_maqam_dict()["deg"])
    keys = "asdfghj"[:n]
    for k in keys:
        env.press(k)
        env.release(k)
    assert host.end_capture() == list(range(n))


def test_number_keys_and_letter_keys_sound_the_same_degree(env, playing):
    heard = hear(playing)
    playing.maqam = maqam(env.mod, "Sikah")
    host = env.mod._PracticeHost(playing)
    host.begin_capture()
    host.play_degree(2)
    assert host.end_capture() == [2]
    m = playing._current_maqam_dict()
    want = env.mod.MAQ.freq_for(m, 2, 1, 0)
    cents = 1200 * __import__("math").log2(heard[0] / want)
    assert cents % 1200 == pytest.approx(0, abs=0.5) or cents % 1200 == pytest.approx(1200, abs=0.5)


def test_practice_follows_the_concert_pitch(env, plugin):
    t = plugin._ensure_trainer()
    before = t._a4
    env.mod.MAQ._TUNING_FACTOR *= 1.01
    try:
        assert plugin._ensure_trainer()._a4 == pytest.approx(before * 1.01)
    finally:
        env.mod.MAQ._TUNING_FACTOR /= 1.01


# ---- jam ----

class Player(object):
    is_playing = True

    def stop(self):
        self.is_playing = False


@pytest.mark.parametrize("looping", [False, True])
def test_a_jam_gives_back_the_looping_choice(env, plugin, monkeypatch, looping):
    def play(score, **k):
        plugin._session_player = Player()
    monkeypatch.setattr(plugin, "_play_loaded_score", play)
    plugin._loop_playback = looping
    plugin.script_toggleJamAlong(None)
    assert plugin._loop_playback
    plugin.script_toggleJamAlong(None)
    assert plugin._loop_playback is looping
    assert said(env, "Jam stopped")


def test_jam_drone_is_on_the_real_tonic(env, plugin):
    plugin.maqam = maqam(env.mod, "Sikah")
    drone = plugin._build_backing_score(1).tracks[1]
    assert [n.pitch_midi * 100 + n.cents for n in drone.notes] == [6350, 7050]


# ---- recordings and setups ----

def test_a_recording_with_drums_is_saved_loaded_and_played(env, plugin):
    plugin.recorded = [(0.0, 0, 261.6), (0.01, 31, ("drum", 38)), (0.02, 0, 293.7)]
    assert plugin._save_recording()
    want = list(plugin.recorded)
    plugin.recorded = []
    plugin._load_selected_recording()
    assert plugin.recorded == want
    plugin.play_mode = True
    drums = []
    plugin.synth.play_drum = lambda key, **k: drums.append(key)
    before = len(plugin.synth.log)
    plugin._playback_loop()
    assert drums == [38] and len(plugin.synth.log) == before + 2


def test_recording_ten_comes_after_nine(env, plugin):
    plugin.recorded = [(0.0, 0, 261.6)]
    for _ in range(11):
        plugin._save_recording()
    assert plugin._list_saved() == ["rec%d.json" % n for n in range(1, 12)]


def test_a_damaged_setup_does_not_break_the_keyboard(env, playing):
    conf = env.mod.config.conf[env.mod.CONFIG_SECTION]
    conf["preset1"] = json.dumps({"maqam": 2, "iqa": 999, "bpm": None, "instrument": "x"})
    playing._load_preset(1)
    assert playing.maqam == 2 and playing.bpm == 100
    env.mod.IQ.IQAAT[playing.iqa_index]
    conf["preset2"] = "[1, 2]"
    playing._load_preset(2)
    assert said(env, "empty")


# ---- rhythm ----

def test_the_metronome_keeps_time_however_long_a_click_takes(env, plugin):
    beats = []

    def click(*a, **k):
        beats.append(time.perf_counter())
        time.sleep(0.04)
    plugin.synth.play_tone = click
    plugin.bpm = 300
    plugin._toggle_metro()
    time.sleep(1.7)
    plugin._toggle_metro()
    assert (beats[-1] - beats[0]) / (len(beats) - 1) == pytest.approx(0.2, abs=0.01)


def test_the_slowest_tempo_is_really_that_slow(env, plugin):
    beats = []
    plugin.synth.play_tone = lambda *a, **k: beats.append(time.perf_counter())
    plugin.bpm = 40
    plugin._toggle_metro()
    time.sleep(1.8)
    plugin._toggle_metro()
    assert beats[1] - beats[0] == pytest.approx(1.5, abs=0.03)


def test_restarting_the_rhythm_leaves_one_player(env, plugin):
    plugin._start_iqa()
    threads = [plugin.iqa_thread]
    for _ in range(3):
        plugin._restart_iqa()
        threads.append(plugin.iqa_thread)
    time.sleep(0.2)
    assert [t.is_alive() for t in threads] == [False, False, False, True]
    plugin.iqa_stop.set()


# ---- effects and SFZ ----

def test_an_effects_preset_reaches_the_sound(env, plugin):
    racks = []
    plugin.synth.set_master_rack = lambda rack: racks.append(rack) or True
    name = env.mod.FX.preset_names()[0]
    assert plugin._use_effects_preset(name) == ""
    assert racks[-1].has_any()
    plugin._use_effects_preset(None)
    assert racks[-1] is None


def test_effects_that_cannot_reach_fluidsynth_say_so(env, plugin):
    class Fluid(object):
        def set_master_rack(self, rack):
            return False

        def __getattr__(self, name):
            return lambda *a, **k: None
    plugin.sf_engine, plugin._sf_active = Fluid(), True
    assert "FluidSynth" in plugin._use_effects_preset(env.mod.FX.preset_names()[0])


# ---- MIDI tools ----

def test_midi_tools_say_whether_they_worked(env, plugin, monkeypatch):
    host = env.mod._MidiToolsHost(plugin)
    monkeypatch.setattr(plugin, "_play_loaded_score", lambda *a, **k: None)
    names = "transpose retune quantize swing humanize drone reverse split_channels " \
            "merge_all play_all_tracks".split()
    assert [getattr(host, n)() for n in names] == [False] * len(names)
    assert host.isolate_track(0) is False
    plugin._loaded_score = make_score(env.mod)
    assert [getattr(host, n)() for n in names] == [True] * len(names)
    monkeypatch.setattr(env.mod.TRANSFORMS, "swing", lambda *a: 1 / 0)
    assert host.swing() is False


def test_a_solo_ends_when_another_file_is_opened(env, plugin, monkeypatch):
    played = []
    monkeypatch.setattr(plugin, "_play_loaded_score",
                        lambda s, **k: played.append(s))
    host = env.mod._MidiToolsHost(plugin)
    plugin._loaded_score = make_score(env.mod)
    host.isolate_track(0)
    plugin._loaded_score = other = make_score(env.mod)
    host.isolate_track(0)
    assert played[-1] is not other          # soloed, not taken for "play all"
    host.isolate_track(0)
    assert played[-1] is other


# ---- layer editor ----

@pytest.fixture
def layers(env, plugin):
    return env.mod._MqmEditorHost(plugin, make_score(env.mod))


def test_a_sharp_is_not_a_comment(layers):
    text = layers.describe_note_line("0  240  C#4  90  cents=-50   # held")
    assert "C#4" in text and "90" in text and "half-flat" in text


def test_layer_volume_is_in_the_saved_files(env, layers, tmp_path):
    layers.set_layer_volume(0, 50)
    layers.toggle_mute(0)
    layers.save_mqm(str(tmp_path / "a.mqm"))
    layers.export_midi(str(tmp_path / "a.mid"))
    saved = env.mod.MQM.loads((tmp_path / "a.mqm").read_text("utf-8"))
    assert [n.velocity for n in saved.all_notes()] == [50, 50]
    midi = env.mod.MIDIFILE.read_midi(str(tmp_path / "a.mid"))
    assert [n.velocity for n in midi.all_notes()] == [50, 50]
    assert [n.velocity for n in layers.score.all_notes()] == [100, 100]
    assert len(os.listdir(str(tmp_path))) >= 2
    assert not [f for f in os.listdir(str(tmp_path)) if f.endswith(".tmp")]


def test_a_failed_save_keeps_the_old_file(env, layers, tmp_path, monkeypatch):
    f = tmp_path / "a.mid"
    f.write_bytes(b"old")

    def broken(score, path):
        open(path, "wb").write(b"half")
        raise IOError("disk full")
    monkeypatch.setattr(env.mod.MIDIFILE, "write_midi", broken)
    assert "disk full" in layers.export_midi(str(f))
    assert f.read_bytes() == b"old" and not (tmp_path / "a.mid.tmp").exists()


def test_volume_zero_is_silent(layers):
    layers.set_layer_volume(0, 0)
    assert layers.play_all() == "Nothing to play."


def test_a_quote_in_a_layer_name_can_be_read_back(env, layers):
    layers.set_layer_name(0, 'The "big" one')
    ok, _msg = layers.apply_layer_text(0, layers.layer_text(0))
    assert ok


def test_the_layer_editor_opens_once(env, plugin, monkeypatch):
    raised = []

    class Window(object):
        def __init__(self, parent, host):
            pass

        def Raise(self):
            raised.append(self)

        def __getattr__(self, name):
            return lambda *a: None
    monkeypatch.setattr(env.mod.EDITORWINDOW, "MqmEditorWindow", Window)
    plugin._loaded_score = make_score(env.mod)
    plugin.script_openLayerEditor(None)
    env.pump()
    first = plugin._mqm_editor_host
    plugin.script_openLayerEditor(None)
    env.pump()
    assert plugin._mqm_editor_host is first and raised == [first.window]


# ---- lists ----

def test_enter_on_cancel_does_not_choose(env):
    wx = sys.modules["wx"]
    chosen = []
    d = env.mod.MaqamInstrumentDialog(None, "Presets", ["a", "b"], 1)
    d.on_choose = chosen.append
    d.cancelButton.SetFocus()
    d.fire(wx.EVT_CHAR_HOOK, key=wx.WXK_RETURN)
    assert chosen == []
    d.listBox.SetFocus()
    d.fire(wx.EVT_CHAR_HOOK, key=wx.WXK_RETURN)
    assert chosen == [1]


def test_the_list_has_a_name(env):
    d = env.mod.MaqamInstrumentDialog(None, "Presets", ["a"], 0)
    assert d.listBox
    made = [w for w in env.windows if w.GetParent() is d]
    before = made[made.index(d.listBox) - 1]
    assert before.GetLabel() == "Presets"


# ---- the MIDI keyboard ----

def test_unplugging_the_midi_keyboard_is_announced(env, plugin):
    import threading
    t = threading.Thread(target=plugin._midi_lost, args=("Keystation",))
    t.start()
    t.join()
    env.pump()
    assert said(env, "Keystation") and not env.thread_violations


def test_a_program_change_speaks_on_the_main_thread(env, plugin):
    import threading
    t = threading.Thread(target=plugin._midi_program, args=(3,))
    t.start()
    t.join()
    assert env.spoken == []
    env.pump()
    assert plugin.instrument == 3 and env.spoken and not env.thread_violations


# ---- conversions ----

@pytest.mark.parametrize("cancelled", [True, False])
def test_a_cancelled_conversion_leaves_no_file(env, plugin, tmp_path, monkeypatch, cancelled):
    wx = sys.modules["wx"]
    out = tmp_path / "out.mid"
    paths = iter([str(tmp_path / "in.wav"), str(out)])
    monkeypatch.setattr(wx.FileDialog, "GetPath", lambda self: next(paths), raising=False)
    env.modal_answers = [wx.ID_OK, wx.ID_OK]
    monkeypatch.setattr(plugin, "_ask_sensitivity", lambda: 0.5)
    monkeypatch.setattr(env.mod.TRANSCRIBE, "transcribe_file",
                        lambda *a, **k: (make_score(env.mod), {}))
    ran = []

    def run(title, status, worker, on_done, troubleshoot):
        worker(lambda *a: None, lambda: cancelled)
        ran.append(1)
    monkeypatch.setattr(plugin, "_run_conversion", run)
    plugin._audio_to_midi_dialog()
    env.pump()
    assert ran and out.exists() is not cancelled
