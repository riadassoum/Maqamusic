# -*- coding: UTF-8 -*-
"""The studio's actions on the project alone; no engine runs here."""
import json
import random

import pytest

from studio_help import Bench, melody, recording
from studio import exports, history, imports, model, projectfile, sync, templates


@pytest.fixture
def s(tmp_path):
    return Bench(tmp_path, engine=False).studio


def state(s):
    return json.dumps(s.project.data(), sort_keys=True, default=list)


# ---- time ----

def test_time_maps():
    p = model.Project()
    p.tempo = [[0.0, 120.0], [4.0, 60.0]]
    p.meter = [[0.0, 4, 4], [8.0, 10, 8]]
    assert p.seconds(4) == 2.0 and p.seconds(6) == 4.0
    for beat in (0, 1.5, 4, 7.25, 40):
        assert abs(p.beat_at(p.seconds(beat)) - beat) < 1e-6
    assert p.bar_beat(4) == (2, 1.0)
    assert p.bar_beat(8) == (3, 1.0)
    assert p.bar_beat(8.5) == (3, 2.0)          # samai: eighths are the beats
    assert p.bar_beat(13) == (4, 1.0)
    assert [p.bar_start(b) for b in (1, 2, 3, 4)] == [0, 4, 8, 13]


def test_moving_speaks_only_what_changed(s):
    s.add_track("Oud")
    assert s.step_beat(1) == "beat 2"
    assert s.step_bar(1) == "bar 2"
    assert s.step_bar(-1) == "bar 1"
    s.set_grid(0.5)
    assert s.step_grid(1) == "beat 1.5"
    s.cursor = 0.3
    s.step_grid(1)
    assert s.cursor == 0.5
    s.cursor = 0.3
    s.step_grid(-1)
    assert s.cursor == 0.0
    s.step_beat(-1)
    assert s.cursor == 0.0


# ---- tracks ----

def test_track_life(s):
    assert "Oud" in s.add_track("Oud")
    s.add_track("Oud")
    assert [t.name for t in s.project.tracks] == ["Oud", "Oud 2"]
    s.rename_track("Qanun")
    assert s.move_track(-1) == "Before Oud"
    assert s.move_track(-1) == "It cannot move further."
    s.toggle_mute()
    assert s.track_text() == "1, muted, Qanun, empty"
    s.duplicate_track()
    assert len(s.project.tracks) == 3
    s.delete_track()
    s.step_track(-5)
    s.delete_track()
    assert [t.name for t in s.project.tracks] == ["Oud"]
    for _i in range(20):
        if s.undo() == "Nothing to undo":
            break
    assert s.project.tracks == [] and s.track_id == model.MASTER


def test_folder_and_circles(s):
    for name in "ABC":
        s.add_track(name)
        s.toggle_marked()
    assert s.make_folder("Takht") == "Folder Takht holds 3 tracks"
    bus = s.project.tracks[0]
    assert {t.output for t in s.project.tracks[1:]} == {bus.id}
    s.add_bus("Room")
    room = s.track_id
    s.set_output(bus.id)
    s.select_track(bus.id)
    assert "circle" in s.set_output(room)
    assert "circle" in s.set_send(room)
    s.delete_track()
    assert all(t.output == model.MASTER for t in s.project.tracks)
    s.undo()
    assert s.project.track(bus.id) is not None
    assert s.project.track(room).output == bus.id


def test_marked_tracks_change_together(s):
    for name in "ABC":
        s.add_track(name)
    s.toggle_marked()
    s.step_track(-1)
    s.toggle_marked()
    assert s.toggle_mute() == "2 tracks, muted"
    assert [t.mute for t in s.project.tracks] == [False, True, True]
    assert s.overview("mute") == "Muted: B, C"


def test_volume_key_held_down_is_one_undo(s):
    s.add_track("A")
    for _i in range(10):
        s.nudge_volume(-1)
    assert s.project.tracks[0].vol == -10
    assert s.undo() == "Undone: Volume"
    assert s.project.tracks[0].vol == 0
    s.redo()
    assert s.project.tracks[0].vol == -10


def test_volume_reaches_silence_and_comes_back(s):
    s.add_track("A")
    s.set_volume(-59.5)
    assert s.nudge_volume(-1) == "silent"
    s.nudge_volume(1)
    assert s.project.tracks[0].vol == -60


# ---- items ----

def test_split_keeps_every_sound(s):
    t, c = melody(s, [(0, 4, 50), (0.5, 0.25, 60), (3, 0.5, 64, -50)])
    s.cursor = 2.0
    assert s.split_items() == "Split at bar 1, beat 3"
    left, right = t.clips
    a, b = sync.midi_events(left)[0], sync.midi_events(right)[0]
    assert [(n["p"], n["len"], n["key"]) for n in a] == [(0, 2, 50), (0.5, 0.25, 60)]
    # The held note goes on, and the quarter tone stays exact.
    assert [(n["p"], n["len"], n["key"], n["cents"]) for n in b] == [
        (0, 2, 50, 0), (1, 0.5, 64, -50)]
    s.selected = {left.id, right.id}
    assert s.join_items() == "Joined 2 items"
    assert len(t.clips) == 1 and t.clips[0].len == 4


def test_split_with_time_selection_and_nothing_to_split(s):
    t, _c = melody(s, [(0, 4, 50)])
    s.select_time(1, 3)
    s.split_items()
    assert [(c.pos, c.len) for c in t.clips] == [(0, 1), (1, 2), (3, 1)]
    s.clear_selection()
    s.cursor = 20
    assert s.split_items() == "There is no item to split here."


def test_audio_split_trim_and_join(s):
    s.set_tempo(120)
    t, c = recording(s, 4.0)
    assert c.len == 8
    s.cursor = 2.0
    s.split_items()
    right = t.clips[1]
    assert right.take.offset == 1.0
    s.selected = {x.id for x in t.clips}
    s.join_items()
    assert len(t.clips) == 1 and t.clips[0].len == 8 and t.clips[0].take.offset == 0
    s.cursor = 3.0
    s.trim_start()
    assert t.clips[0].take.offset == 1.5 and t.clips[0].pos == 3
    s.cursor = 0.0
    s.trim_start()
    assert t.clips[0].take.offset == 0
    t.clips[0].pos = 4.0
    s.history.commit("x")
    assert s.trim_start() == "The recording does not begin that early."


def test_reverse_twice_is_the_same(s):
    s.set_tempo(120)
    t, c = recording(s, 4.0)
    c.take.offset, c.len = 0.5, 4.0
    s.reverse_items()
    assert c.take.reverse and c.take.offset == 1.5
    s.reverse_items()
    assert not c.take.reverse and c.take.offset == 0.5
    t, c = melody(s, [(0, 1, 60), (3, 0.5, 64)])
    s.reverse_items()
    assert [(n.p, n.key) for n in c.take.notes] == [(0.5, 64), (3, 60)]


def test_recordings_keep_their_length_when_the_tempo_changes(s):
    s.set_tempo(120)
    t, c = recording(s, 4.0)
    s.set_tempo(60)
    assert c.len == 4.0


def test_ripple(s):
    t, c = melody(s, [(0, 1, 60)], 4)
    other, d = melody(s, [(0, 1, 62)], 4, 4, "B")
    s.track_id, s.item_id, s.selected = t.id, c.id, {c.id}
    s.duplicate_items(2)
    assert [x.pos for x in t.clips] == [0, 4, 8]
    s.set_ripple("track")
    s.selected = {c.id}
    assert s.delete_items() == "Deleted 1 item, ripple on this track"
    assert [x.pos for x in t.clips] == [0, 4] and d.pos == 4
    s.set_ripple("all")
    s.cursor = 4
    s.add_marker("Verse")
    s.selected = {t.clips[0].id}
    s.delete_items()
    assert [x.pos for x in t.clips] == [0]
    assert s.project.find_clip(d.id)[1].pos == 0 and s.project.markers[0]["pos"] == 0
    s.undo()
    assert s.project.find_clip(d.id)[1].pos == 4


def test_move_ripple_and_the_beginning(s):
    t, c = melody(s, [(0, 1, 60)], 4, 2)
    s.move_items(-5)
    assert t.clips[0].pos == 0
    assert s.move_items(-1) == "It is already at the beginning."
    t = s.project.tracks[0]
    s.duplicate_items()
    s.set_ripple("track")
    s.selected = {t.clips[0].id}
    s.move_items(2)
    assert [x.pos for x in t.clips] == [2, 6]


def test_copy_across_tracks_makes_new_tracks(s):
    melody(s, [(0, 1, 60)], name="A")
    melody(s, [(0, 1, 62)], name="B")
    s.select_items(True)
    assert s.copy_items() == "Copied 2 items"
    s.cursor = 8
    s.paste_items()
    assert len(s.project.tracks) == 3
    assert [len(t.clips) for t in s.project.tracks] == [1, 2, 1]
    ids = [c.id for t in s.project.tracks for c in t.clips]
    assert len(ids) == len(set(ids))


def test_loop_plays_what_was_visible(s):
    t, c = melody(s, [(0, 0.5, 60), (1, 0.5, 64, -50)], 2)
    s.toggle_item_loop()
    s.set_item_length(5)
    notes = sync.midi_events(c)[0]
    assert [n["p"] for n in notes] == [0, 1, 2, 3, 4]
    s.cursor = 3.0
    s.split_items()
    assert [(n["p"], n["key"]) for n in sync.midi_events(t.clips[1])[0]] == [(0, 64), (1, 60)]


def test_looped_audio_becomes_pieces(s):
    s.set_tempo(120)
    t, c = recording(s, 1.0)
    c.loop, c.fade_out = True, 0.5
    c.len = 5.0
    c.take.offset = 0.25
    parts = sync.engine_clips(s.project, c)
    assert [(p["pos"], p["len"], p["offset"]) for p in parts] == [
        (0, 1.5, 0.25), (1.5, 2, 0), (3.5, 1.5, 0)]
    assert [p["fadeOut"] for p in parts] == [0, 0, 0.5]
    assert len({p["id"] for p in parts}) == 3


def test_fades_and_crossfade(s):
    s.set_tempo(60)
    t, c = recording(s, 8.0)
    s.set_item_length(4)
    s.cursor = 2
    s.split_items()
    s.selected = {x.id for x in t.clips}
    s.crossfade(0.5)
    a, b = t.clips
    assert a.end - b.pos == 0.5 and a.fade_out == b.fade_in == 0.5
    s.selected = {a.id}
    s.cursor = 1
    s.set_fade("in")
    assert a.fade_in == 1
    s.set_fade("out", 100)
    assert a.fade_out == a.len and a.fade_in == 0


def test_takes_and_comping(s):
    t, c = melody(s, [(0, 1, 60)])
    extra = model.Take("midi")
    extra.notes = [model.Note(0, 1, 72)]
    c.takes.append(extra)
    s.history.commit("x")
    assert s.switch_take(1) == "take 2 of 2"
    s.switch_take(1)
    s.select_time(1, 2)
    assert s.comp_here() == "take 2 of 2"
    assert [(x.pos, x.active) for x in t.clips] == [(0, 0), (1, 1), (2, 0)]
    s.time_selection = None
    s.select_items()
    s.keep_take()
    assert all(len(x.takes) == 1 for x in t.clips)


def test_remove_and_insert_time(s):
    melody(s, [(0, 8, 50)], 8)
    s.project.tempo = [[0.0, 100.0], [3.0, 80.0], [6.0, 60.0]]
    s.project.markers = [{"id": "a", "pos": 3.0, "name": "x"}, {"id": "b", "pos": 7.0, "name": "y"}]
    s.add_point("vol", -3, 7.0)
    s.select_time(2, 4)
    s.remove_time()
    t = s.project.tracks[0]
    assert [(c.pos, c.len) for c in t.clips] == [(0, 2), (2, 4)]
    assert s.project.tempo == [[0, 100], [2, 80], [4, 60]]
    assert [m["pos"] for m in s.project.markers] == [5]
    assert t.automation[0]["points"][0][0] == 5
    s.cursor = 2
    s.insert_time(3)
    assert [c.pos for c in t.clips] == [0, 5]
    assert s.project.tempo == [[0, 100], [5, 80], [7, 60]]


# ---- notes ----

def test_note_names_and_degrees(s):
    s.set_maqam("Rast", 6000.0)
    t, c = melody(s, [(0, 1, 60), (1, 1, 64, -50), (2, 1, 67), (2, 1, 71, -50)])
    s.cursor = 0
    s.open_notes()
    assert s.step_note(1) == "E half-flat 4, bar 1, beat 2, 1 beat"
    assert "of Rast" in s.note_full_text()
    assert s.step_note(1).startswith("2 notes: G 4, B half-flat 4")
    assert s.step_note(1) == "No more notes."
    assert s.step_in_chord(1).startswith("B half-flat 4")


def test_pitch_edits_are_exact(s):
    t, c = melody(s, [(0, 1, 60)])
    n = c.take.notes[0]
    assert s.change_pitch(50) == "Db half-flat 4"
    assert (n.key, n.cents) == (61, -50)
    s.change_pitch(1)
    assert n.pitch == 6051
    s.set_cents(-37.5)
    assert n.pitch % 100 == 62.5
    s.set_pitch(6000)
    assert (n.key, n.cents) == (60, 0)
    s.set_maqam("Rast", 6000.0)
    s.change_degree(2)
    assert n.pitch == 6350
    s.change_degree(-3)
    assert n.pitch == 6000 - 150
    assert s.change_pitch(-99999) == "That is out of range."


def test_quantise(s):
    t, c = melody(s, [(0.1, 1, 60, -50), (0.93, 1, 62), (2.02, 0.4, 64)])
    s.quantise(1.0, 0.5)
    assert [round(n.p, 3) for n in c.take.notes] == [0.05, 0.965, 2.01]
    s.quantise(1.0)
    assert [n.p for n in c.take.notes] == [0, 1, 2]
    assert c.take.notes[0].cents == -50
    assert s.quantise(1.0) == "Nothing needed changing."


def test_quantise_follows_the_project_grid_not_the_item(s):
    t, c = melody(s, [(0.6, 0.5, 60)], 4, 0.5)
    s.quantise(1.0)
    assert c.pos + c.take.notes[0].p == 1.0


def test_swing_twice_is_stable(s):
    t, c = melody(s, [(0, .2, 60), (0.52, .2, 60), (1, .2, 60), (1.5, .2, 60)])
    s.quantise(0.5, swing=1 / 3.0)
    first = [n.p for n in c.take.notes]
    assert first == [0, pytest.approx(0.6667, abs=1e-3), 1, pytest.approx(1.6667, abs=1e-3)]
    assert s.quantise(0.5, swing=1 / 3.0) == "Nothing needed changing."


def test_snap_and_change_maqam(s):
    s.set_maqam("Rast", 6000.0)
    t, c = melody(s, [(0, 1, 60), (1, 1, 64), (2, 1, 65, 12), (3, 1, 71)])
    s.snap_to_maqam()
    assert [n.pitch % 1200 for n in c.take.notes][0] == 0
    assert c.take.notes[1].pitch in (6350, 6500) and c.take.notes[2].pitch == 6500
    s.change_maqam_of_notes("Nahawand")
    assert c.take.notes[2].pitch == 6500 and c.take.notes[0].pitch == 6000
    s.undo()
    assert s.project.tracks[0].clips[0].take.notes[2].pitch == 6500


def test_change_maqam_maps_degree_to_degree(s):
    s.set_maqam("Rast", 6000.0)
    t, c = melody(s, [(0, 1, 60), (1, 1, 64, -50), (2, 1, 69), (3, 1, 72)])
    s.change_maqam_of_notes("Nahawand")
    assert [n.pitch - 6000 for n in c.take.notes] == [0, 300, 800, 1200]


def test_intonation_changes_what_snapping_means(s):
    s.set_maqam("Rast", 6000.0)
    t, c = melody(s, [(0, 1, 64, -50)])
    s.set_intonation("egyptian")
    third = s.project.degrees("Rast")[2]
    assert third != 350 and 330 < third < 370
    assert c.take.notes[0].pitch == 6350        # never by itself
    s.snap_to_maqam()
    assert c.take.notes[0].pitch == pytest.approx(6000 + third, abs=0.01)


def test_maqam_timeline_never_retunes(s):
    t, c = melody(s, [(0, 1, 60), (5, 1, 64)], 8)
    before = [n.pitch for n in c.take.notes]
    s.cursor = 4
    assert s.set_maqam("Bayati", 6200.0, change=True) == "Bayati on D 4 from bar 2, beat 1"
    assert [n.pitch for n in c.take.notes] == before
    assert s.project.maqam_at(3)[0] == "Rast" and s.project.maqam_at(4) == ("Bayati", 6200.0)
    s.delete_change("maqams")
    assert s.project.maqam_at(4)[0] == "Rast"


def test_drone_follows_modulation(s):
    melody(s, [(0, 1, 60)], 8)
    s.project.maqams = [[0.0, "Rast", 60, 0.0], [4.0, "Sikah", 64, -50.0]]
    s.history.commit("x")
    s.add_drone()
    notes = s.project.tracks[-1].clips[0].take.notes
    assert [(n.p, n.len, n.pitch) for n in notes] == [
        (0, 4, 4800), (0, 4, 5500), (4, 4, 5150), (4, 4, 5850)]


def test_iqaa_cycle_lengths(s):
    for name, beats in (("Maqsum", 4), ("Samai Thaqil", 10), ("Malfuf", 2)):
        s.time_selection = (0.0, 20.0)
        text = s.add_iqaa(name, ("Darbuka", "Riqq", "Daff"))
        assert "Darbuka" in text and "Daff" in text
        c = s.project.track(s.track_id).clips[0]
        assert c.take.period == beats and c.loop and c.len == 20
        assert {n.key for n in c.take.notes} == {36}        # the daff grounds the dums
    assert s.add_iqaa("nothing") == "There is no rhythm called nothing."


def test_iqaa_fills_only_in_the_last_cycle(s):
    s.add_iqaa("Maqsum", fills=4)
    take = s.project.track(s.track_id).clips[0].take
    assert take.period == 16
    cycles = [[(round(n.p % 4, 3), n.key) for n in take.notes if k * 4 <= n.p < k * 4 + 4]
              for k in range(4)]
    assert cycles[0] == cycles[1] == cycles[2] and len(cycles[3]) > len(cycles[0])


def test_step_input(s):
    s.add_track("Oud")
    s.set_grid(0.5)
    s.toggle_step_input()
    s.stepped(60, 0, 0.8)
    s.stepped(64, -50, 0.8)
    s.stepped(67, 0, 0.8, together=True)
    s.step_rest()
    s.stepped(60, 0, 0.8)
    c = s.current_item()
    assert [(n.p, n.pitch) for n in c.take.notes] == [
        (0, 6000), (0.5, 6350), (0.5, 6700), (1.5, 6000)]


def test_note_clipboard_and_selection_follow_the_notes(s):
    t, c = melody(s, [(0, 1, 60), (1, 1, 62), (2, 1, 64)])
    s.note_selection = {0, 1}
    s.move_notes(1.5)
    assert {c.take.notes[i].key for i in s.note_selection} == {60, 62}
    assert s.copy_notes() == "Copied 2 notes"
    s.cursor = 4
    s.paste_notes()
    assert len(c.take.notes) == 5 and c.len == 6
    assert s.delete_notes() == "Deleted 2 notes"
    assert len(c.take.notes) == 3


# ---- automation ----

def test_automation_ramp_keeps_the_outside(s):
    s.add_track("A")
    s.add_point("vol", -10, 0)
    s.add_point("vol", 0, 16)
    s.select_time(4, 8)
    assert s.ramp("vol", -20, -3) == "Volume from -20 dB to -3 dB"
    values = [round(s.automation_value("vol", b), 2) for b in (0, 3.9, 4, 6, 8, 8.1, 16)]
    assert values == [-10, pytest.approx(-7.56, abs=.02), -20, -11.5, -3,
                      pytest.approx(-4.94, abs=.02), 0]
    assert "but automation is in control" in s.set_volume(-5)
    s.cursor = 0
    assert s.step_point("vol", 1).startswith("-7.5 dB")
    s.delete_points("vol")
    assert "bar" in s.read_automation("vol")


def test_touch_writes_and_returns_to_read(s):
    s.add_track("A")
    s.add_point("vol", -10, 0)
    s.cycle_automation_mode()
    s.transport = "playing"
    clock = [2.0]
    s.play_position = lambda: clock[0]
    s.play_from = (0, 0)
    s.set_volume(-4)
    clock[0] = 3.0
    s.set_volume(-2)
    s._end_ride()
    assert s.automation_mode == "read"
    assert [round(s.automation_value("vol", b), 2) for b in (1, 2.5, 3, 3.1)] == [-10, -4, -2, -10]


# ---- undo, everywhere ----

def test_undo_restores_exactly_after_random_work(s):
    """A long random session, undone to the start and redone to the end."""
    rng = random.Random(7)
    melody(s, [(i * 0.5, 0.4, 60 + i, -50 if i % 2 else 0) for i in range(8)], 4)
    recording(s, 3.0, 2.0)
    s.add_bus("Room")

    def track():
        return s.step_track(rng.choice((-1, 1)))
    work = [
        track, track, lambda: s.step_item(1), lambda: s.go_to(rng.randrange(0, 24) / 2.0),
        s.split_items, s.duplicate_items, s.delete_items, s.copy_items, s.paste_items,
        s.reverse_items, s.join_items, s.toggle_mute, s.duplicate_track, s.delete_track,
        lambda: s.move_items(rng.choice((-1, 0.5, 2))), lambda: s.set_ripple(),
        lambda: s.set_tempo(rng.randrange(60, 180), rng.random() < .5),
        lambda: s.set_meter(rng.randrange(2, 11), rng.choice((4, 8))),
        lambda: s.select_time(rng.randrange(0, 4), rng.randrange(5, 12)),
        s.remove_time, s.insert_time, s.trim_start, s.trim_end, s.toggle_item_loop,
        s.quantise, s.snap_to_maqam, lambda: s.change_pitch(50), s.add_marker,
        lambda: s.add_iqaa("Maqsum"), s.make_folder, lambda: s.move_track(1),
        lambda: s.select_items(rng.random() < .5), s.crossfade, s.clear_selection,
        lambda: s.ramp("vol", -10, 0), lambda: s.move_items_to_track(1), s.insert_midi_item]
    states = [state(s)]
    for _i in range(500):
        steps = len(s.history._undo)
        text = rng.choice(work)()
        assert isinstance(text, str), text
        if s.history._undo:
            s.history._undo[-1].merge = None
        if len(s.history._undo) > steps:
            states.append(state(s))
        if len(s.history._undo) > history.LIMIT - 5:
            break
        for t in s.project.tracks:
            for c in t.clips:
                assert c.pos >= 0 and c.len > 0 and c.fade_in + c.fade_out <= c.len + 1e-6
                sync.engine_clips(s.project, c)
    assert len(states) > 100
    for wanted in reversed(states[:-1]):
        s.undo()
        assert state(s) == wanted
    for wanted in states[1:]:
        s.redo()
        assert state(s) == wanted


def test_a_refused_action_leaves_no_trace(s):
    melody(s, [(0, 1, 60)], 4, 0, "A")
    recording(s, 1.0, 8.0)
    s.select_items(True)
    s.cursor = 3.0
    before = state(s)
    assert "begin" in s.trim_start()
    assert state(s) == before


# ---- files ----

def test_save_load_and_backup(s, tmp_path):
    melody(s, [(0, 1, 64, -50)])
    wav = tmp_path / "song" / "media" / "a.wav"
    wav.parent.mkdir(parents=True)
    wav.write_bytes(b"x")
    recording(s, 2.0, file=str(wav))
    path = str(tmp_path / "song" / "x.mqproj")
    projectfile.save(s.project, path)
    assert '"file":"media/a.wav"' in open(path, encoding="utf-8").read()
    moved = tmp_path / "moved"
    (tmp_path / "song").rename(moved)
    path = str(moved / "x.mqproj")
    project, missing, backup = projectfile.load(path)
    assert not missing and not backup
    assert project.tracks[1].clips[0].take.file == str(moved / "media" / "a.wav")
    assert project.tracks[0].clips[0].take.notes[0].pitch == 6350
    projectfile.save(project, path)
    with open(path, "w") as fp:
        fp.write('{"format": 1, "proj')               # a damaged file
    project, _missing, backup = projectfile.load(path)
    assert backup and len(project.tracks) == 2
    (moved / "media" / "a.wav").unlink()
    assert len(projectfile.load(path)[1]) == 1


def test_a_failed_save_keeps_the_old_file(s, tmp_path, monkeypatch):
    path = str(tmp_path / "x.mqproj")
    projectfile.save(s.project, path)
    before = open(path).read()

    def full(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(projectfile.os, "fsync", full)
    s.add_track("A")
    with pytest.raises(projectfile.ProjectFileError) as caught:
        projectfile.save(s.project, path)
    assert "No space" in str(caught.value)
    assert open(path).read() == before
    assert list(tmp_path.glob(".mq*")) == []


def test_not_a_project(tmp_path):
    path = tmp_path / "bad.mqproj"
    for text in ("", "[]", "{}", '{"project": 3}', "\x00\x01"):
        path.write_text(text)
        with pytest.raises(projectfile.ProjectFileError):
            projectfile.load(str(path))
    path.write_text('{"format": 99, "project": {"tracks": []}}')
    with pytest.raises(projectfile.ProjectFileError) as caught:
        projectfile.load(str(path))
    assert "newer" in str(caught.value)


@pytest.mark.parametrize("extension", [".mid", ".mqm", ".musicxml", ".abc"])
def test_notes_out_and_in_again(s, tmp_path, extension):
    s.set_tempo(90)
    notes = [(0, 1, 60), (1, 1, 64, -50), (2, 0.5, 67), (2.5, 0.5, 71, -50), (3, 1, 72)]
    melody(s, notes)
    path = str(tmp_path / ("x" + extension))
    exports.write_score(exports.project_to_score(s.project), path)
    project = model.Project()
    score = imports.read_score(path)
    project.tempo, project.meter = imports.timeline(score)
    tracks = imports.score_to_tracks(score)
    assert len(tracks) == 1
    got = [(n.p, n.len, n.pitch) for n in tracks[0].clips[0].take.notes]
    want = [(n[0], n[1], n[2] * 100 + (n[3] if len(n) > 3 else 0)) for n in notes]
    assert got == [pytest.approx(w, abs=0.6) for w in want]
    assert project.tempo[0][1] == pytest.approx(90, abs=0.1)


def test_export_leaves_out_what_is_silent(s):
    melody(s, [(0, 1, 60)], name="A")
    s.toggle_mute()
    t, c = melody(s, [(0, 1, 62)], 1, name="B")
    s.toggle_item_loop()
    s.set_item_length(3)
    s.transpose_items(0.5)
    score = exports.project_to_score(s.project)
    assert [t.name for t in score.tracks] == ["B"]
    assert [(n.start / 960.0, n.pitch_midi * 100 + n.cents) for n in score.tracks[0].notes] == [
        (0, 6250), (1, 6250), (2, 6250)]


def test_old_recordings_import(s, tmp_path):
    path = tmp_path / "rec1.json"
    path.write_text(json.dumps({"maqam": "Rast", "notes": [
        [0.0, 0, 261.63], [0.5, 0, 320.24], [1.0, 0, 392.0]]}))
    score = imports.read_score(str(path), 120)
    notes = imports.score_to_tracks(score)[0].clips[0].take.notes
    assert [round(n.p, 2) for n in notes] == [0, 1, 2]
    assert notes[1].pitch == pytest.approx(6350, abs=1)


@pytest.mark.parametrize("name", ["x.mid", "x.mqm", "x.musicxml", "x.mxl", "x.abc", "x.json"])
def test_rubbish_is_refused_politely(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"\x89PNG\r\n\x1a\n rubbish")
    with pytest.raises(imports.ImportFailed):
        imports.read_score(str(path))


def test_ready_made_templates(s):
    for key, text, _make in templates.ready_made():
        s.new_project(("ready", key))
        assert len(s.project.tracks) >= 3 and text
        room = [t for t in s.project.tracks if t.kind == "bus"][0]
        assert any(x["to"] == room.id for t in s.project.tracks for x in t.sends)
        assert not s.dirty


# ---- the smaller tools ----

def test_tap_tempo(s, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("studio.actions_time.time.monotonic", lambda: clock[0])
    said = []
    for _i in range(5):
        said.append(s.tap_tempo())
        clock[0] += 0.5
    assert said[:2] == ["", ""] and said[-1] == "Tempo 120"
    clock[0] += 10              # a pause begins a new count
    assert s.tap_tempo() == ""


def test_item_settings(s):
    s.set_tempo(120)
    t, c = recording(s, 4.0)
    assert s.set_rate(2.0) == "Speed 200 percent" and c.len == 4
    assert s.change_item_gain(-3) == "-3 dB"
    assert s.toggle_item_mute() == "muted"
    assert sync.engine_clips(s.project, c)[0]["mute"]
    s.rename_item("Hello")
    assert s.item_text(c, True).startswith("muted, Hello, audio, bar 1, beat 1, 4 beats")
    assert s.transpose_items(1).startswith("Only MIDI items can be transposed.")


def test_phrase_tools(s):
    notes = [(0, 0.5, 60, -50), (1, 0.5, 64), (2, 0.5, 67)]
    t, c = melody(s, notes)
    s.make_legato()
    assert [n.len for n in c.take.notes] == [1, 1, 0.5]
    s.make_staccato()
    assert [n.len for n in c.take.notes] == [0.5, 0.5, 0.25]
    s.crescendo(40, 100)
    assert [round(n.vel * 127) for n in c.take.notes] == [40, 70, 100]
    s.even_velocity(1.0, 80)
    assert {round(n.vel * 127) for n in c.take.notes} == {80}
    s.humanise()
    assert all(abs(n.p - i) < 0.03 for i, n in enumerate(c.take.notes))
    assert c.take.notes[0].pitch == 5950                # tuning is never touched
    t, c = melody(s, notes)
    s.invert_notes()
    assert [n.pitch for n in c.take.notes] == [5950, 5500, 5200]


def test_double_melody(s):
    t, c = melody(s, [(0, 1, 60, -50), (1, 1, 64)])
    s.double_melody(None, "Violin", octave=1)
    new = s._track()
    assert new.id != t.id and [n.pitch for n in new.clips[0].take.notes] == [7150, 7600]
    assert all(abs(a.p - b.p) < 0.05 for a, b in zip(new.clips[0].take.notes, c.take.notes))


def test_identify_maqam(s):
    s.set_maqam("Rast", 6000.0)
    melody(s, [(i, 1, 60 + int(d // 100), d % 100) for i, d in enumerate(
        (0, 200, 350, 500, 700, 900, 1050, 1200, 1050, 900, 700, 500, 350, 200, 0))], 16)
    assert "Rast" in s.identify_maqam()


def test_latch_holds_until_stop(s):
    s.add_track("A")
    s.add_point("pan", 0.5, 0)
    s.add_point("pan", -0.5, 8, "hold")
    s.cycle_automation_mode()
    s.cycle_automation_mode()
    s.transport, s.play_from, clock = "playing", (0, 0), [2.0]
    s.play_position = lambda: clock[0]
    s.set_pan(1.0)
    clock[0] = 6.0
    s._end_ride()
    assert [round(s.automation_value("pan", b), 2) for b in (1, 2, 5.9, 8)] == [
        pytest.approx(0.375, abs=0.006), 1.0, 1.0, -0.5]
    assert s.undo() == "Undone: Write automation" or s.automation_value("pan", 5) is not None


def test_regions_and_markers(s):
    s.set_tempo(120)
    s.cursor = 4
    assert s.add_marker() == "Marker 1, bar 2, beat 1"
    assert "already a marker" in s.add_marker()
    s.rename_marker("Verse")
    s.select_time(8, 16)
    s.add_region("Chorus")
    s.go_start()
    assert s.step_marker(1) == "Verse, bar 2, beat 1"
    assert s.step_marker(1) == "start of Chorus, bar 3, beat 1"
    assert s.step_marker(1) == "end of Chorus, bar 5, beat 1"
    assert s.step_marker(1) == "No more markers."
    assert s.select_region(s.project.regions[0]["id"]) == "Chorus, 8 beats"
    assert s.go_to_marker(1).startswith("Verse")
    assert s.go_to_marker(5) == "There is no marker 5."


def test_note_velocity_length_and_range(s):
    t, c = melody(s, [(0, 1, 60, 0, 0.5), (1, 1, 60), (2, 1, 62)])
    assert s.change_velocity(10).startswith("velocity 7")
    assert s.change_length(-5) == "0.008 beats"
    assert s.select_notes(same_pitch=True) == "2 notes selected"
    s.move_notes(10)
    assert c.len >= 11


def test_cancelling_without_a_rendering_says_so(s):
    assert s.cancel_render() == "Nothing is being rendered."


def test_stretch_and_pitch_of_a_recording(s):
    s.set_tempo(120)
    t, c = recording(s, 4.0)
    length = c.len
    assert s.set_stretch(1.25) == "Stretched to 125 percent"
    assert c.len == pytest.approx(length * 1.25)
    assert s.set_item_pitch(-0.5) == "pitch -0.5 semitones"
    text = s.item_text(c)
    assert "stretched to 125 percent" in text and "pitch -0.5 semitones" in text
    part = sync.engine_clips(s.project, c)[0]
    assert (part["stretch"], part["pitch"], part["rate"]) == (1.25, -50.0, 1.0)
    # Cut in the middle: the right half begins where that sound is in the file.
    s.place_cursor(c.pos + c.len / 2)
    s.split_items()
    right = t.clips[-1]
    assert right.take.offset == pytest.approx(s.project.seconds(c.len) / 1.25)
    s.undo()
    s.undo()
    s.undo()
    c = s.project.track(t.id).clips[0]
    assert (c.take.stretch, c.take.pitch, c.len) == (1.0, 0.0, length)
    s.redo()
    assert s.project.track(t.id).clips[0].take.stretch == 1.25


def test_stretch_to_the_cursor_and_refusals(s):
    s.set_tempo(120)
    t, c = recording(s, 4.0)
    s.place_cursor(c.pos + c.len * 2)
    assert "can be heard" in s.stretch_to_cursor()
    assert c.end == pytest.approx(s.cursor) and c.take.stretch == pytest.approx(2.0)
    s.place_cursor(c.pos + 0.01)
    assert "too far" in s.stretch_to_cursor()
    assert c.take.stretch == pytest.approx(2.0)
    again = model.Clip.load(c.data())
    assert again.take.stretch == c.take.stretch
    old = c.data()
    for k in ("stretch", "pitch"):
        del old["takes"][0][k]
    assert model.Clip.load(old).take.stretch == 1.0         # a project from before


def test_waiting_for_a_stretch_is_said_only_when_it_is_long(s):
    said, later = [], []
    y = s.sync
    y.notice, y.after = said.append, lambda seconds, fn: later.append(fn)
    y._prepare("t", ["a", "b"])
    y._clip_over({"track": "t", "clip": "a"}, False)
    y._clip_over({"track": "t", "clip": "b"}, False)
    later.pop()()
    assert said == []
    y._prepare("t", ["a"])
    later.pop()()
    assert said == ["Preparing the sound"]
    y._clip_over({"track": "t", "clip": "gone"}, False)
    y._clip_over({"track": "t", "clip": "a"}, False)
    assert said == ["Preparing the sound", "Ready"]
    y._prepare("t", ["a"])
    y._clip_over({"track": "t", "clip": "a", "e": "bad file"}, True)
    assert "bad file" in said[-1]


def test_gain_reduction_in_words(s):
    t = s.project.tracks[0] if s.project.tracks else None
    if t is None:
        s.add_track("One")
        t = s.project.tracks[0]
    s.track_id = t.id
    f = model.Fx({"format": "builtin", "uid": "compressor", "name": "Compressor"})
    t.fx.append(f)
    s.history.commit("test")        # a refusal takes back what was not committed
    s.levels({t.id: {"peakL": -6, "peakR": -6}})
    assert "No built-in compressor" in s.reduction_text()
    s.transport = "playing"
    s.levels({t.id: {"peakL": -6, "peakR": -6, "reduction": {f.id: 7.25}}})
    s.levels({t.id: {"peakL": -6, "peakR": -6, "reduction": {f.id: 3}}})
    assert s.reduction_text().startswith("Compressor 3 dB down, at most 7.")
    s.transport = "stopped"
