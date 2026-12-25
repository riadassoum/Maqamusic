# -*- coding: utf-8 -*-
"""Whose quarter tones the live keyboard plays, on every path that makes a sound."""
import math
import sys
import time

import pytest

from nvda_stubs import SilentSF


def cents(a, b):
    return 1200 * math.log(b / a, 2)


def sustained(plugin):
    synth = sys.modules["synth"]
    plugin.instrument = next(i for i, x in enumerate(synth.INSTRUMENTS) if x.get("sustain"))


def named(env, name):
    return next(i for i, m in enumerate(env.mod.MAQ.MAQAMS) if m["n"] == name)


def freqs(plugin):
    return [v.freq for v in plugin.synth.log]


def wait(env, check, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end and not check():
        env.pump(0.02)
    assert check(), env.spoken


THIRD = {"24tet": 350, "egyptian": 342, "syrian": 356, "cairo1932": 351, "turkish": 384.91}


def test_the_plain_grid_is_untouched_on_every_key(env, plugin):
    maq = env.mod.MAQ
    for m in maq.MAQAMS:
        degs = maq.active_degrees(m)
        base = maq.NOTE_FREQ[m["tonic"]] * 2 ** (m.get("tonicCents", 0) / 1200.0) / 2
        for col in range(12):
            for row in (0, 1, 2):
                for acc in (0, -50, -100):
                    want = base * 2 ** ((degs[col % len(degs)] + 1200 * (row + col // len(degs))
                                         + acc) / 1200.0)
                    got = maq.freq_for(m, col, row, 0, acc, intonation=plugin.intonation)
                    assert got == pytest.approx(want, rel=1e-12)


@pytest.mark.parametrize("key", sorted(THIRD))
def test_letter_keys_play_the_third_of_rast(env, playing, key):
    playing._set_intonation(key)
    env.tap("z")
    env.tap("c")
    a, b = freqs(playing)[-2:]
    assert cents(a, b) == pytest.approx(THIRD[key], abs=0.1)


@pytest.mark.parametrize("key", sorted(THIRD))
def test_half_flat_meets_the_note_the_maqamat_use(env, playing, key):
    """E half-flat from Nahawand's or Ajam's neighbours is the third of Rast, and
    B half-flat its seventh."""
    maq = env.mod.MAQ
    rast, naha = maq.MAQAMS[named(env, "Rast")], maq.MAQAMS[named(env, "Nahawand")]
    shawq = maq.MAQAMS[named(env, "Shawq Afza")]        # C D E F
    assert maq.freq_for(shawq, 2, 0, 0, -50, intonation=key) == pytest.approx(
        maq.freq_for(rast, 2, 0, intonation=key), rel=1e-9)
    assert maq.freq_for(naha, 6, 0, 0, -50, intonation=key) == pytest.approx(
        maq.freq_for(rast, 6, 0, intonation=key), rel=1e-9)


def test_a_ringing_note_and_the_drone_are_left_alone(env, playing):
    sustained(playing)
    playing._toggle_drone()
    env.press("c")
    ringing = list(playing.synth.ringing)
    made = len(playing.synth.log)
    env.chord("NVDA+control+shift+n")
    assert playing.intonation == "egyptian"
    assert playing.synth.ringing == ringing and len(playing.synth.log) == made
    env.release("c")
    assert len(playing.synth.ringing) == 1          # the drone
    assert "Egyptian" in env.last() and "342" in env.last()


def test_the_drone_follows_a_tonic_that_moves(env, playing):
    playing.maqam = named(env, "Sikah")
    playing._toggle_drone()
    before = playing.synth.ringing[0].freq
    playing._set_intonation("egyptian")
    assert len(playing.synth.ringing) == 1
    assert cents(before, playing.synth.ringing[0].freq) == pytest.approx(-8, abs=0.1)


def test_a_built_jins_takes_the_intonation(env, playing):
    playing._set_intonation("syrian")
    playing.maqam = named(env, "Hijaz")
    playing.cur_lower = "Bayati"
    env.tap("z")
    env.tap("x")
    a, b = freqs(playing)[-2:]
    assert cents(a, b) == pytest.approx(152, abs=0.1)


@pytest.mark.parametrize("name", ["Rast", "Bayati", "Sikah", "Huzam", "Nahawand", "Kurd"])
def test_midi_keys_keep_their_degree(env, playing, name):
    maq = env.mod.MAQ
    if name == "Huzam":
        playing.maqam, playing.cur_upper = named(env, "Sikah"), "Hijaz.5"
    else:
        playing.maqam = named(env, name)
    m = maq.MAQAMS[playing.maqam]
    plain = [playing._midi_freq(n) for n in range(48, 85)]

    def degree(freq, key):
        return min(range(60), key=lambda c: abs(cents(freq, maq.freq_for(
            m, c - 20, 0, 0, 0, None, playing.cur_upper, None, key))))
    for key in maq.INTONATION_ORDER:
        playing._set_intonation(key, say=False)
        now = [playing._midi_freq(n) for n in range(48, 85)]
        assert [degree(f, key) for f in now] == [degree(f, "24tet") for f in plain]


def test_scale_sayr_and_taqsim(env, playing, monkeypatch):
    monkeypatch.setattr(env.mod.time, "sleep", lambda s: None)
    playing._set_intonation("turkish")
    playing._scale_demo_loop()
    assert cents(freqs(playing)[0], freqs(playing)[2]) == pytest.approx(384.9, abs=0.1)
    playing.synth.log[:] = []
    playing._sayr_demo_loop()
    assert any(abs(cents(playing.synth.log[0].freq, f) - 384.9) < .1 for f in freqs(playing))
    got = []
    monkeypatch.setattr(playing, "_play_freq_sequence", lambda f, **k: got.extend(f))
    playing.script_playSayrPhrase(None)
    tonic = playing._tonic_freq()
    assert any(abs(cents(tonic, f) % 1200 - 384.9) < .1 for f in got)
    playing.synth.log[:] = []
    playing._play_taqsim_steps(env.mod.MAQ.MAQAMS[0], [(2, 0.01)])
    wait(env, lambda: playing.synth.log)
    assert cents(tonic, playing.synth.log[0].freq) % 1200 == pytest.approx(384.9, abs=.1)


def test_soundfont_and_plugin_notes(env, playing):
    playing._set_intonation("egyptian")
    playing.sf_engine, playing._sf_active = SilentSF(), True
    env.tap("z")
    env.tap("c")
    log = playing.sf_engine.log
    assert cents(log[-2].freq, log[-1].freq) == pytest.approx(342, abs=.1)

    class Bridge(object):
        sent = []

        def note_on(self, vid, key, velocity, cents=0.0):
            self.sent.append((key, cents))
            return 1

        def note_off(self, *a, **k):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None
    playing._vst_loaded, playing._vst_bridge = "v", Bridge()
    playing._vst_as_instrument = True
    env.tap("z")
    env.tap("c")
    (k0, c0), (k1, c1) = Bridge.sent
    assert (k1 * 100 + c1) - (k0 * 100 + c0) == pytest.approx(342, abs=.1)
    playing._vst_as_instrument, playing._vst_bridge = False, None


def test_recordings_keep_what_was_played(env, playing):
    playing._set_intonation("egyptian")
    playing.script_toggleRecord(None)
    env.tap("z")
    env.tap("c")
    playing.script_toggleRecord(None)
    playing._set_intonation("turkish")
    notes = [n for t in playing._current_recording_score().tracks for n in t.notes]
    tuned = [n.pitch_midi * 100 + n.cents for n in notes]
    assert tuned[1] - tuned[0] == pytest.approx(342, abs=.5)
    # retuning is asked for by name, and then uses the intonation in force
    score = playing._current_recording_score()
    env.mod.TRANSFORMS.retune_to_maqam(score, "Rast", 48, intonation=playing.intonation)
    notes = [n for t in score.tracks for n in t.notes]
    assert (notes[1].pitch_midi * 100 + notes[1].cents) % 1200 == pytest.approx(384.9, abs=1)


def test_scala_export(env, playing, monkeypatch):
    got = {}
    monkeypatch.setattr(env.mod.SCALA, "export_maqam", lambda scl, kbm, name, degs, hz, **k:
                        (got.update(degs=degs, hz=hz), (True, ""))[1])
    playing.maqam = named(env, "Sikah")
    playing._set_intonation("egyptian")
    playing.script_exportScala(None)
    assert got["degs"][1] == pytest.approx(156) and cents(got["hz"], 329.63) == pytest.approx(58, abs=.1)


def test_practice_games(env, playing):
    playing._set_intonation("egyptian")
    t = playing._ensure_trainer()
    maq = env.mod.MAQ
    assert t._degrees_cents(maq.MAQAMS[0])[2] == 342
    host = env.mod._PracticeHost(playing)
    host.begin_capture()
    for col in range(3):
        host.note_played(maq.freq_for(maq.MAQAMS[0], col, 1, intonation="egyptian"))
    assert host.end_capture() == [0, 1, 2]
    lib = env.mod.THEORY._JINS_LIB
    for key in maq.INTONATION_ORDER:
        assert maq.jins_in_intonation("Sikah", lib["Sikah"][2], key) == [0, 200, 400]
        for name in lib:
            steps = maq.jins_in_intonation(name, lib[name][2], key)
            assert len(steps) == len(lib[name][2]) and steps == sorted(steps)
            assert key != "24tet" or steps == lib[name][2]
    assert maq.jins_in_intonation("Rast", lib["Rast"][2], "syrian")[2] == 356


def test_where_am_i_and_info(env, playing):
    playing.script_whereAmI(None)
    env.pump()
    assert "intonation" not in env.last()
    playing._set_intonation("syrian")
    playing.script_whereAmI(None)
    env.pump()
    assert "Levantine (Syrian)" in env.last()
    playing.script_maqamInfo(None)
    env.pump()
    assert "Levantine (Syrian)" in env.last() and "356" in env.last()


def test_compare_speaks_and_plays_each_and_can_be_stopped(env, playing, monkeypatch):
    real = playing._play_steps
    monkeypatch.setattr(playing, "_play_steps", lambda steps: real(
        [(t, f, 0.01) for t, f, _s in steps]))
    event = env.mod.threading.Event
    monkeypatch.setattr(playing, "_new_phrase", lambda: setattr(
        playing, "_phrase_stop", type("Fast", (event,), {
            "wait": lambda self, secs=None: self.is_set()})()) or playing._phrase_stop)
    env.chord("NVDA+control+shift+c")
    wait(env, lambda: len(playing.synth.log) == 10)
    thirds = [round(cents(a, b)) for a, b in zip(freqs(playing)[::2], freqs(playing)[1::2])]
    assert thirds == [350, 342, 356, 351, 385]
    for name in ("Equal", "Egyptian", "Levantine", "Cairo", "Turkish"):
        assert any(name in str(s) for s in env.spoken)
    playing.synth.log[:] = []
    playing._hear_all_thirds()
    playing._stop_everything()
    assert playing._phrase_stop.is_set()


def test_the_choice_is_saved_and_a_strange_one_ignored(env, plugin):
    conf = sys.modules["config"].conf["maqamKeyboard"]
    plugin._set_intonation("cairo1932")
    assert env.new_plugin().intonation == "cairo1932"
    conf["intonation"] = "martian"
    assert env.new_plugin().intonation == "24tet"


def test_settings_panel(env, playing):
    panel = env.mod.MaqamSettingsPanel(env.gui.mainFrame)
    panel.makeSettings(sys.modules["wx"].BoxSizer())
    panel.intonationChoice.SetSelection(1)
    sustained(playing)
    env.press("c")
    ringing = list(playing.synth.ringing)
    panel.onSave()
    assert playing.intonation == "egyptian" and playing.synth.ringing == ringing
    env.release("c")


def test_help_and_menu_name_the_keys(env, playing):
    text = "\n".join(playing._build_reference_lines())
    for key in ("NVDA+control+shift+i", "NVDA+control+shift+n", "NVDA+control+shift+c"):
        assert key in text
    assert "Other commands" not in text
