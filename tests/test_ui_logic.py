# -*- coding: utf-8 -*-
"""The practice games, the note editor's logic, the MIDI input and the menu
model: everything of the front end that needs no real window."""
import gc
import random
import re
import threading
import time

import pytest

import editor
import maqamat
import maqamtheory
import menubar
import midiinput
import score
import trainer


# ------------------------------------------------------------ practice ---
def make_trainer(arabic=False):
    return trainer.Trainer(maqamat.MAQAMS, theory=maqamtheory, arabic=arabic)


def test_maqam_question_has_exactly_one_right_answer():
    random.seed(1)
    t = make_trainer()
    by_name = {m["n"]: m for m in maqamat.MAQAMS}
    t.start("maqam")
    for _i in range(300):
        q = t.next_question()
        assert len(q["choices"]) == 4 and t._q["answer"] in q["choices"]
        heard = [tuple(round(f, 3) for f in t._phrase_for_maqam(by_name[n], 60))
                 for n in q["choices"]]
        assert len(set(heard)) == 4, q["choices"]


def test_jins_choices_can_be_told_apart():
    random.seed(2)
    t = make_trainer()
    lib = maqamtheory._JINS_LIB
    t.start("jins")
    for _i in range(300):
        q = t.next_question()
        right = t._q["answer"]
        for name in q["choices"]:
            if name != right:
                assert not t._sound_alike(lib[name][2], lib[right][2]), (name, right)


def test_degree_answer_names_the_degree_that_was_played():
    random.seed(3)
    t = make_trainer()
    rast = maqamat.MAQAMS[0]
    t.start("degree", context_maqam=rast)
    words = ["tonic", "2nd", "3rd", "4th", "5th", "6th", "7th", "octave"]
    for _i in range(100):
        q = t.next_question()
        cents = 1200 * __import__("math").log2(q["play"][1] / q["play"][0])
        played = min(range(8), key=lambda i: abs((rast["deg"] + [1200])[i] - cents))
        pos = t._q["choices"].index(t._q["answer"]) + 1
        assert "%d. %s" % (pos, words[played]) in q["say"]


def test_a_number_that_is_not_offered_is_not_counted():
    t = make_trainer()
    t.start("tuning")
    q = t._q
    assert t.answer(7)[0] is None
    assert (t.asked, t._q) == (0, q)
    assert t.answer(q["answer"])[0] is True and t.asked == 1


def test_call_and_response_feedback():
    t = make_trainer()
    t.start("callresponse", context_maqam=maqamat.MAQAMS[0])
    t._q["answer_degrees"] = [0, 1, 2, 3]
    assert t.score_callresponse([0, 1, 2, 4]) == (True, "Close enough — well played!")
    ok, said = t.score_callresponse([0, 2, 5, 6])
    assert not ok and "It was" not in said
    assert said == "Not quite. The shape was right; 1 of 4 notes matched."


def test_arabic_practice_says_arabic_maqam_names():
    t = make_trainer(arabic=True)
    q = t.start("maqam")
    assert not re.search("[a-qs-zA-QS-Z]", q["say"])   # R is the repeat key


# --------------------------------------------------------- note editor ---
def make_editor(starts, dur=120):
    s = score.Score()
    t = s.new_track()
    for i, st in enumerate(starts):
        t.add(score.Note(60 + i, st, dur))
    return editor.ScoreEditor(s)


def test_the_cursor_stays_on_a_note_that_is_moved():
    ed = make_editor([0, 100, 200])
    note = ed.current()
    ed.select_current()
    ed.nudge_time(150)
    assert ed.current() is note and ed.selected_notes() == [note]
    ed.nudge_time(150)
    assert note.start == 300 and ed.cursor == 2


def test_quarter_tone_steps_climb_to_the_next_key():
    ed = make_editor([0])
    seen = []
    for _i in range(4):
        ed.shift_cents(50)
        seen.append((ed.current().pitch_midi, ed.current().cents))
    assert seen == [(60, 50.0), (61, 0.0), (61, 50.0), (62, 0.0)]
    for _i in range(4):
        ed.shift_cents(-50)
    assert (ed.current().pitch_midi, ed.current().cents) == (60, 0.0)


def test_beats_are_read_in_plain_numbers():
    ed = make_editor([0])
    assert ed.describe(score.Note(60, 480 * 100, 480)).endswith("beat 101")
    assert ed.describe(score.Note(60, 480 * 11 + 240, 480)).endswith("beat 12.5")
    assert "10.25 beats" in ed.describe(score.Note(60, 0, 480 * 10 + 120))


def test_undo_restores_the_whole_track():
    ed = make_editor([0, 100])
    ed.track.pan = 0.5
    ed.select_current()
    ed.delete_selected()
    ed.transpose(3)
    ed.undo(), ed.undo()
    assert [n.pitch_midi for n in ed.notes()] == [60, 61] and ed.track.pan == 0.5
    ed.redo()
    assert len(ed.notes()) == 1


def test_editing_an_empty_track_does_nothing():
    ed = editor.ScoreEditor(score.Score())
    assert ed.delete_selected() is False
    ed.nudge_time(10)


def test_a_time_is_found_across_tempo_changes():
    ed = make_editor([0, 480, 960, 1440])
    ed.score.set_tempo(120)
    ed.score.set_tempo(60, tick=480)
    assert ed.note_at_time(1.5).start == 960


# ---------------------------------------------------------- MIDI input ---
class FakeWinmm(object):
    def __init__(self):
        self.names = ["Virtual", "Keys"]
        self.close_result = 0
        self.closed = 0

    def midiInOpen(self, handle, index, cb, inst, flags):
        self.cb = cb
        handle._obj.value = 7
        return 0

    def midiInStart(self, h):
        return 0
    midiInStop = midiInReset = midiInStart

    def midiInClose(self, h):
        self.closed += 1
        return self.close_result


@pytest.fixture
def midi(monkeypatch):
    log = []
    monkeypatch.setattr(midiinput, "_CALLBACK_TYPE", lambda f: (lambda *a: f(*a)))
    m = midiinput.MidiInput(
        on_note_on=lambda n, v: log.append(("on", n, v)),
        on_note_off=lambda n: log.append(("off", n)),
        on_control=lambda c, v: log.append(("cc", c, v)),
        on_pitchbend=lambda v: log.append(("bend", v)),
        on_lost=lambda name: log.append(("lost", name)))
    m._winmm, m.available, m.WATCH_SECONDS = FakeWinmm(), True, 0.02
    m.list_devices = lambda: list(m._winmm.names)
    m.log = log
    yield m
    m.close()


def send(m, *data):
    word = sum(b << (8 * i) for i, b in enumerate(data))
    m._winmm.cb(None, midiinput.MIM_DATA, 0, word, 0)


def test_midi_messages(midi):
    assert midi.open(1)
    send(midi, 0x93, 60, 100)
    send(midi, 0x93, 60, 0)
    send(midi, 0xE0, 0, 0)
    send(midi, 0xF8)               # clock
    send(midi, 0xFE)               # active sensing
    assert midi.log == [("on", 60, 100), ("off", 60), ("bend", -1.0)]


def test_closing_releases_keys_that_are_down(midi):
    midi.open(1)
    send(midi, 0x90, 60, 100)
    send(midi, 0xB0, 64, 127)
    midi.close()
    assert midi.log[-2:] == [("off", 60), ("cc", 64, 0)]


def test_unplugging_is_noticed(midi):
    midi.open(1)
    send(midi, 0x90, 60, 100)
    midi._winmm.names.remove("Keys")
    end = time.time() + 3
    while ("lost", "Keys") not in midi.log and time.time() < end:
        time.sleep(0.01)
    assert ("off", 60) in midi.log and midi.log[-1] == ("lost", "Keys")
    assert not midi.is_open


def test_reopening_leaves_one_watcher(midi):
    before = threading.active_count()
    for _i in range(5):
        midi.open(1)
    time.sleep(0.1)
    assert threading.active_count() <= before + 1


def test_a_callback_windows_may_still_use_is_kept(midi):
    midi.open(1)
    cb = midi._cb
    midi._winmm.close_result = 65      # MIDIERR_STILLPLAYING
    midi.close()
    gc.collect()
    assert any(c is cb for c in midiinput._undead_callbacks)


# ---------------------------------------------------------------- menu ---
def walk(items):
    for it in items:
        if not it.separator:
            yield it
            for x in walk(it.children):
                yield x


def test_every_menu_item_leads_to_a_command(env, plugin):
    model = menubar.build_menu_model(plugin, True)
    for it in walk(model):
        assert it.label and (it.callback or it.children), it.label
    import inspect
    names = set(re.findall(r'call\("(\w+)"\)', inspect.getsource(menubar)))
    missing = [n for n in names if not hasattr(plugin, n)]
    assert missing == []


def test_a_command_that_fails_runs_once_and_is_not_hidden():
    runs = []

    class Plugin(object):
        def script_panic(self, gesture):
            runs.append(gesture)
            raise TypeError("inside the command")
    item = next(i for i in walk(menubar.build_menu_model(Plugin()))
                if "panic" in i.label)
    with pytest.raises(TypeError):
        item.callback()
    assert runs == [None]
