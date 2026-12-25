# -*- coding: UTF-8 -*-
"""The studio together with an engine process: by default the stand-in of
fake_engine.py, which checks everything it is sent."""
import base64
import json
import os
import random
import time

import pytest

from studio_help import Bench, melody
from studio import actions, model, plugins, sync

OUD = plugins.builtin("pluck")
REVERB = plugins.builtin("reverb")
VITAL = {"format": "vst3", "path": "C:/v/Vital.vst3", "uid": "X1", "name": "Vital",
         "vendor": "Tytel", "instrument": True, "effect": False, "bits": 64}


@pytest.fixture
def bench(tmp_path):
    made = Bench(tmp_path)
    yield made
    made.close()


def values(bench, fid):
    return [round(v, 4) for v in bench.dump()["fx"][fid]["values"]]


def params(bench, fid):
    box = []
    bench.studio.fx_params(fid, box.append)
    assert bench.until(lambda: box)
    return {p["id"]: p for p in box[0]}


def set_param(bench, fid, pid, **how):
    box = []
    bench.studio.set_param(fid, params(bench, fid)[pid], done=box.append, **how)
    assert bench.until(lambda: box)
    return box[0]


def same(bench):
    """The engine holds exactly what a fresh push of the project would give."""
    d = bench.dump()
    p = bench.studio.project
    want = json.loads(json.dumps({t.id: sync.engine_track(p, t) for t in p.all_tracks()}))
    assert d["tracks"] == want
    assert d["order"] == [t.id for t in p.tracks]
    assert {tid: chain for tid, chain in d["chains"].items()} == {
        t.id: [f.id for f in t.fx] for t in p.all_tracks()}
    assert d["project"] == json.loads(json.dumps(sync.engine_project(p)))
    for t in p.all_tracks():
        for f in t.fx:
            assert d["fx"][f.id]["bypass"] == f.bypass


def test_edits_reach_the_engine(bench):
    s = bench.studio
    s.add_track("Oud", OUD, "Qanun")
    fid = s.project.tracks[0].fx[0].id
    s.set_volume(-6)
    s.add_bus("Room")
    s.add_fx(REVERB)
    room = s.track_id
    s.step_track(-1)
    s.set_send(room, -10)
    s.insert_midi_item()
    s.set_tempo(90)
    same(bench)
    d = bench.dump()
    assert d["fx"][fid]["preset"] == 1              # Qanun was found by name
    assert "Reverb loaded" in bench.said
    assert not [x for x in bench.said if "assert" in x.lower() or "error" in x.lower()]
    for _i in range(6):
        s.undo()
        same(bench)
    for _i in range(6):
        s.redo()
        same(bench)


def test_random_editing_never_drifts_from_the_engine(bench):
    s, rng = bench.studio, random.Random(3)
    melody(s, [(i, 1, 60 + i) for i in range(4)])
    work = [lambda: s.add_track("A", OUD), s.delete_track, s.duplicate_track, s.add_bus,
            lambda: s.add_fx(REVERB), lambda: s.step_track(rng.choice((-1, 1))),
            lambda: s.move_track(rng.choice((-1, 1))), s.make_folder, s.toggle_mute,
            lambda: s.nudge_volume(-1), s.split_items, s.duplicate_items, s.undo, s.undo, s.redo,
            lambda: s.toggle_bypass(any_fx()), lambda: s.move_fx(any_fx(), 1),
            lambda: s.remove_fx(any_fx()), s.toggle_marked, s.insert_midi_item, s.copy_fx,
            s.paste_fx, lambda: s.go_to(rng.randrange(8)), lambda: s.step_item(1),
            lambda: s.set_send(rng.choice([t.id for t in s.project.all_tracks()]))]

    def any_fx():
        every = [f.id for t in s.project.tracks for f in t.fx]
        return rng.choice(every) if every else "none"
    for i in range(300):
        rng.choice(work)()
        if i % 25 == 0:
            same(bench)
    same(bench)
    assert not [x for x in bench.said if "Error" in x or "There is no" in x], bench.said


def test_parameters_in_real_units_and_undo(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    assert params(bench, fid)["cutoff"]["text"] == "10010 Hz"
    assert set_param(bench, fid, "cutoff", text="1020 Hz") == "1020 Hz"
    assert set_param(bench, fid, "mix", value=0.25) == "25%"
    assert s.undo() == "Undone: Mix of Plucked strings"
    assert values(bench, fid) == [0.0501, 1.0, 0.0]
    s.undo()
    assert values(bench, fid)[0] == 0.5
    s.redo()
    assert values(bench, fid)[0] == 0.0501
    s.toggle_favourite_param(fid, "drive")
    box = []
    s.fx_params(fid, box.append)
    bench.until(lambda: box)
    assert box[0][0]["id"] == "drive" and box[0][0]["favourite"]


def test_undoing_something_else_keeps_plugin_tweaks(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    s.rename_track("Lute")
    set_param(bench, fid, "mix", value=0.3)
    bench.ask("test.tweak", {"fx": fid, "index": 0, "value": 0.7})
    bench.settle()
    s.toggle_mute()
    s.undo()
    assert values(bench, fid) == [0.7, 0.3, 0.0]


def test_deleting_and_undoing_brings_back_the_sound(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    bench.ask("test.tweak", {"fx": fid, "index": 2, "value": 0.9})
    bench.settle()
    s.duplicate_track()
    copy = s.project.tracks[1].fx[0].id
    assert copy != fid and values(bench, copy)[2] == 0.9
    s.step_track(-1)
    s.delete_track()
    s.undo()
    assert values(bench, fid)[2] == 0.9


def test_crash_restores_everything(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    melody(s, [(0, 1, 64, -50)])
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    set_param(bench, fid, "cutoff", value=0.2)
    bench.ask("test.tweak", {"fx": fid, "extra": 42})   # nothing reports this one
    s.sync.editors.add(fid)                              # but its window is open
    done = []
    s.sync.refresh(lambda: done.append(1))
    assert bench.until(lambda: done)
    bench.link.notify("test.crash")
    assert bench.until(lambda: "The audio engine is back and the project is restored."
                       in bench.said)
    same(bench)
    f = bench.dump()["fx"][fid]
    assert f["extra"] == 42 and round(f["values"][0], 3) == 0.2
    assert "The audio engine stopped. Your project is safe." in bench.said


def test_a_crashed_plugin_can_be_reloaded(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    set_param(bench, fid, "cutoff", value=0.2)
    bench.ask("test.event", {"ev": "fx.crashed", "fx": fid, "name": "x"})
    bench.settle()
    assert any("crashed. The rest goes on" in x for x in bench.said)
    assert "not running" in s.track_text()
    s.reload_fx(fid)
    assert values(bench, fid)[0] == 0.2
    assert "not running" not in s.track_text()


def test_a_broken_plugin_is_named_once(bench):
    s = bench.studio
    s.add_track("X")
    s.add_fx(dict(VITAL, name="Broken"))
    bench.settle()
    assert [x for x in bench.said if "could not be loaded" in x] == [
        "Broken could not be loaded. The file is damaged."]
    s.undo()
    bench.settle()
    assert s.project.tracks[0].fx == []


def test_a_plugin_without_quarter_tones_is_announced(bench):
    s = bench.studio
    s.add_track("X")
    s.add_fx(dict(VITAL, name="Valhalla Synth"))
    bench.settle()
    assert any("cannot play quarter tones" in x for x in bench.said)
    fid = s.project.tracks[0].fx[0].id
    s.set_tuning(fid, "bend")
    assert bench.dump()["fx"][fid]["tuning"] == "bend"


def test_presets_snapshots_and_chains(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    box = []
    s.fx_presets(fid, box.append)
    bench.until(lambda: box)
    assert box[0] == [("plugin", 0, "Oud"), ("plugin", 1, "Qanun"), ("plugin", 2, "Buzuq")]
    s.load_preset(fid, *box[0][1])
    assert values(bench, fid) == [0.2, 0.2, 0.2]
    assert bench.said[-1] == "Qanun"
    s.switch_snapshot(fid)
    bench.settle()
    set_param(bench, fid, "mix", value=0.8)
    s.switch_snapshot(fid)
    assert values(bench, fid) == [0.2, 0.2, 0.2]
    s.switch_snapshot(fid)
    assert values(bench, fid) == [0.2, 0.8, 0.2]
    s.save_preset(fid, "Warm")
    bench.settle()
    s.load_preset(fid, "plugin", 0, "Oud")
    assert values(bench, fid) == [0.1, 0.1, 0.1]
    s.load_preset(fid, "own", "Warm", "Warm")
    assert values(bench, fid) == [0.2, 0.8, 0.2]
    assert s.undo() == "Undone: Load preset"
    assert values(bench, fid) == [0.1, 0.1, 0.1]
    s.save_chain("My oud")
    bench.settle()
    s.add_track("Second")
    assert s.catalogue.chains() == ["My oud"]
    s.load_chain("My oud")
    assert values(bench, s.project.tracks[1].fx[0].id) == [0.1, 0.1, 0.1]


def test_scan_search_and_favourites(bench):
    s, seen = bench.studio, []
    s.scan_plugins(progress=lambda done, total, path: seen.append((done, total)))
    assert bench.until(lambda: any("plug-ins found" in x for x in bench.said))
    assert bench.said[-1] == "2 plug-ins found, 1 does not work" and seen == [(1, 2)]
    cat = plugins.Catalogue(s.catalogue.folder)         # kept for next time
    assert [d["name"] for d in cat.search("tytel")] == ["Vital"]
    assert "Vital" not in [d["name"] for d in cat.search(kind="effect")]
    cat.toggle_favourite(cat.search("vital")[0])
    assert cat.search(kind="instrument")[0]["name"] == "Vital"


def test_overdub_record_and_loop_takes(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    assert s.record() == "Recording Oud"
    voice = bench.link.note_on(64, -50, 0.8)
    time.sleep(0.05)
    bench.link.note_off(voice)
    bench.settle()
    s.stop()
    assert bench.until(lambda: "Oud: 1 note" in bench.said)
    c = s.project.tracks[0].clips[0]
    assert c.take.notes[0].pitch == 6350
    # Overdub joins the item, takes are kept side by side.
    for mode, note in (("overdub", 60), ("takes", 62)):
        s.record_mode = mode
        s.recorded_midi({"track": s.track_id, "start": c.pos, "len": 0.01, "pass": 0,
                         "notes": [{"p": 0, "len": 0.01, "key": note, "cents": 0, "vel": 1}]})
    c = s.project.tracks[0].clips[0]
    assert len(s.project.tracks[0].clips) == 1
    assert len(c.takes) == 2 and len(c.takes[0].notes) == 2 and c.take.notes[0].key == 62
    s.record_mode = "replace"
    s.recorded_midi({"track": s.track_id, "start": 0, "len": 8, "pass": 0,
                     "notes": [{"p": 0, "len": 1, "key": 70, "cents": 0, "vel": 1}]})
    assert [x.take.notes[0].key for x in s.project.tracks[0].clips] == [70]


def test_audio_recording_lands_in_our_folder_and_moves_on_save(bench, tmp_path):
    s = bench.studio
    s.add_track("Voice")
    s.set_input("audio", 1)
    s.record()
    bench.settle()
    s.stop()
    assert bench.until(lambda: s.project.tracks[0].clips)
    first = s.project.tracks[0].clips[0].take
    assert os.path.dirname(first.file).startswith(s.folder) and first.offset == 0.05
    path = tmp_path / "songs" / "one.mqproj"
    done = []
    s.save_project(str(path), done.append)
    assert bench.until(lambda: done) and done == [True]
    assert s.project.tracks[0].clips[0].take.file == str(
        path.parent / "media" / os.path.basename(first.file))
    assert not s.dirty and s.project_name() == "one"


def test_save_carries_what_was_done_in_the_plugins_window(bench, tmp_path):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    s.open_editor(fid)
    bench.ask("test.tweak", {"fx": fid, "extra": 7})
    path, done = str(tmp_path / "x"), []
    s.save_project(path, done.append)
    assert bench.until(lambda: done)
    s.new_project()
    assert s.project.tracks == []
    s.open_project(path + ".mqproj", done.append)
    assert bench.until(lambda: len(done) == 2)
    assert "Opened x, 1 track" in bench.said
    assert bench.dump()["fx"][fid]["extra"] == 7
    same(bench)


def test_autosave_and_recovery(tmp_path):
    bench = Bench(tmp_path)
    s = bench.studio
    melody(s, [(0, 1, 64, -50)])
    s.autosave()
    folder = os.path.join(s.folder, "autosave")
    assert bench.until(lambda: os.path.isdir(folder) and any(
        f.endswith(".mqproj") for f in os.listdir(folder)))
    bench.close()                       # NVDA dies: nobody calls close() on the studio
    again = Bench(tmp_path)
    found = again.studio.abandoned()
    assert len(found) == 1
    again.studio.recover(found[0][0], found[0][2])
    assert again.until(lambda: again.studio.project.tracks)
    assert again.studio.project.tracks[0].clips[0].take.notes[0].pitch == 6350
    assert again.studio.dirty
    again.studio.close()                # a proper end leaves nothing behind
    assert again.studio.abandoned() == []
    again.close()


def test_freeze_and_unfreeze(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    melody_track = s.project.tracks[0]
    c = model.Clip(model.Take("midi"), 2.0, 4.0)
    c.take.notes = [model.Note(0, 1, 64, -50)]
    melody_track.clips.append(c)
    s.history.commit("x")
    bench.settle()
    fid = melody_track.fx[0].id
    set_param(bench, fid, "mix", value=0.4)
    assert s.freeze_track() == "Freezing Oud"
    assert bench.until(lambda: "Oud is frozen" in bench.said)
    t = s.project.tracks[0]
    assert t.fx == [] and t.clips[0].kind == "audio" and t.clips[0].pos == 2.0
    assert os.path.isfile(t.clips[0].take.file)
    assert s.split_items() == "There is no item to split here."
    s.cursor = 3
    assert s.split_items() == "Oud is frozen. Unfreeze it first."
    same(bench)
    s.unfreeze_track()
    assert s.project.tracks[0].clips[0].take.notes[0].pitch == 6350
    assert values(bench, fid)[1] == 0.4
    s.undo()
    s.undo()
    assert not s.project.tracks[0].frozen
    same(bench)


def test_render_stems_and_regions(bench, tmp_path):
    s = bench.studio
    assert s.render(str(tmp_path / "x.wav")) == "The project is empty."
    melody(s, [(0, 1, 60)], 8)
    seen = []
    s.render(str(tmp_path / "mix.wav"), stems=True, normalise=-14.0, progress=seen.append)
    assert bench.until(lambda: any("rendered" in x for x in bench.said))
    text = [x for x in bench.said if "rendered" in x][0]
    assert text.startswith("2 files rendered, 4.8 seconds, -14 LUFS, true peak -1 dB")
    assert seen and (tmp_path / "mix - Oud.wav").is_file()
    s.select_time(0, 4)
    s.add_region("Verse")
    s.select_time(4, 8)
    s.add_region("Chorus: 2")
    s.render(str(tmp_path / "part.wav"), what="regions")
    assert bench.until(lambda: len([x for x in bench.said if "rendered" in x]) == 2)
    assert (tmp_path / "part - Verse.wav").is_file()
    assert (tmp_path / "part - Chorus_ 2.wav").is_file()


def test_import_audio_and_midi(bench, tmp_path):
    import fake_engine
    s = bench.studio
    wav = str(tmp_path / "voice.wav")
    fake_engine.silence(wav, 3.0)
    s.import_file(wav)
    assert bench.until(lambda: s.project.tracks)
    c = s.project.tracks[0].clips[0]
    assert c.take.seconds == 3.0 and c.len == 5.0
    s.import_file(str(tmp_path / "none.wav"))
    assert bench.until(lambda: "The file does not exist." in bench.said)
    s.new_project()
    melody(s, [(0, 1, 64, -50)])
    s.export_notes(str(tmp_path / "x.mid"))
    assert bench.until(lambda: "Saved x.mid" in bench.said)
    s.import_file(str(tmp_path / "x.mid"))
    assert bench.until(lambda: len(s.project.tracks) == 2)
    f = s.project.tracks[1].fx[0]
    assert f.desc["path"] == plugins.BUNDLED
    path = bench.dump()["fx"][f.id]["desc"]["path"]
    assert os.path.isfile(path)


def test_meters_and_the_clip_alarm(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    assert s.peak_text() == "Nothing has been measured yet. Play first."
    s.play()
    s.poll_meters()
    bench.settle()
    s.poll_meters()
    bench.settle()
    assert len([x for x in bench.said if x.startswith("Master clips: 0.4 dB")]) == 1
    assert "-14.2 LUFS overall" in s.loudness_text()
    assert s.compare_levels() == "Oud -5.5 dB"
    s.stop()
    assert s.go_loudest().startswith("Oud was loudest here")


def test_transport_follows_the_engine(bench):
    s = bench.studio
    s.add_track("Oud")
    s.play(2.0)
    bench.settle()
    assert s.transport == "playing" and s.play_position() >= 2.0
    s.stop()
    s.play(4.0)                     # at once: old news must not stop it again
    bench.settle()
    assert s.transport == "playing"
    bench.ask("transport.stop")     # the engine stops by itself
    bench.settle()
    assert s.transport == "stopped"
    s.select_time(0, 0.2)
    s.play_selection()
    assert s.transport == "playing"
    assert bench.until(lambda: s.transport == "stopped", 3)


def test_exclusive_mode_needs_two_agreements(bench, monkeypatch):
    s = bench.studio
    monkeypatch.setattr(actions, "EXCLUSIVE_TRIAL", 0.15)
    s.set_device({"type": "wasapi", "exclusive": True})
    assert "exclusive" not in bench.dump()["device"]        # nobody agreed
    s.set_device({"type": "wasapi", "exclusive": True}, exclusive_confirmed=True)
    assert bench.ask("test.dump")["device"].get("exclusive")
    assert bench.until(lambda: any("shared mode" in x for x in bench.said))
    assert "exclusive" not in bench.dump()["device"]        # it went back by itself
    s.set_device({"type": "wasapi", "exclusive": True}, exclusive_confirmed=True)
    s.keep_exclusive()
    time.sleep(0.3)
    assert bench.dump()["device"].get("exclusive")
    s._write_settings()
    assert "exclusive" not in open(os.path.join(s.folder, "settings.json")).read()
    bench.link.notify("test.crash")
    assert bench.until(lambda: any("engine is back" in x for x in bench.said))
    assert "exclusive" not in bench.dump()["device"]


def test_without_an_engine_editing_still_works(tmp_path):
    bench = Bench(tmp_path, engine=False, command=["/nowhere/engine"])
    s, done = bench.studio, []
    s.start(done.append)
    assert bench.until(lambda: done) and done == [False]
    assert any("could not start" in x for x in bench.said)
    s.add_track("Oud", OUD)
    s.insert_midi_item()
    assert s.play() == "The audio engine is not running."
    assert s.render(str(tmp_path / "x.wav")) == "The audio engine is not running."
    s.save_project(str(tmp_path / "x"), done.append)
    assert bench.until(lambda: len(done) == 2) and done[1]


def test_state_is_what_the_plugin_gave(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    done = []
    s.sync.refresh(lambda: done.append(1))
    bench.until(lambda: done)
    state = list(s.sync.states().values())[0][0]
    assert json.loads(base64.b64decode(state))[0] == [0.5, 1.0, 0.0]


def test_edits_made_while_rendering_are_made_up_for(bench):
    s = bench.studio
    melody(s, [(0, 1, 60)])
    bench.ask("test.rendering", {"on": True})
    s.set_volume(-9)
    s.add_track("Oud", OUD)
    s.play()
    bench.settle()
    assert s.transport == "stopped" and "Rendering is under way." in bench.said
    assert not s.sync.failed and len(bench.said) == 1
    bench.ask("test.rendering", {"on": False})
    s.sync.rendered()
    same(bench)


def test_play_that_cannot_start_does_not_pretend(bench):
    bench.ask("test.unplug")
    assert bench.studio.play() == ""
    bench.settle()
    assert bench.studio.transport == "stopped"
    assert bench.said == ["No sound device is open."]


def test_loading_the_same_preset_twice_does_not_block_undo(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    fid = s.project.tracks[0].fx[0].id
    s.load_preset(fid, "plugin", 1, "Qanun")
    bench.settle()
    s.load_preset(fid, "plugin", 1, "Qanun")
    bench.settle()
    s.undo()
    assert values(bench, fid) == [0.5, 1.0, 0.0]


def test_loop_rounds_become_takes_and_one_undo(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    s.select_time(0, 4)
    s.toggle_loop()
    s.set_count_in(1)
    s.toggle_punch()
    sent, real = [], s.sync.ask
    s.sync.ask = lambda m, p, done=None: sent.append((m, p)) or real(m, p, done)
    s.record()
    request = [p for m, p in sent if m == "transport.record"][0]
    assert request["countInBars"] == 1 and request["punch"] == {"start": 0.0, "end": 4.0}
    assert os.path.isdir(request["dir"])
    for n in range(3):
        s.recorded_midi({"track": s.track_id, "start": 0.0, "len": 4.0, "pass": n,
                         "notes": [{"p": 0, "len": 1, "key": 60 + n, "cents": 0, "vel": 1}]})
    c = s.project.tracks[0].clips[0]
    assert len(s.project.tracks[0].clips) == 1 and [t.notes[0].key for t in c.takes] == [60, 61, 62]
    assert s.undo() == "Undone: Recording"
    assert s.project.tracks[0].clips == []


def test_own_templates_and_collecting(bench, tmp_path):
    import fake_engine
    s, done = bench.studio, []
    s.new_project(("ready", "takht"))
    bench.settle()
    s.insert_midi_item()
    fid = s.project.tracks[0].fx[0].id
    bench.ask("test.tweak", {"fx": fid, "index": 0, "value": 0.77})
    bench.settle()
    s.save_as_template("Mine")
    s.save_track_template("My oud")
    assert bench.until(lambda: {"Saved Mine", "Saved My oud"} <= set(bench.said))
    s.new_project(("own", "Mine"))
    bench.settle()
    assert len(s.project.tracks) == 7 and not any(t.clips for t in s.project.tracks)
    assert values(bench, s.project.tracks[0].fx[0].id)[0] == 0.77
    s.add_track_from_template("My oud")
    t = s._track()
    assert t.name == "Oud 2" and values(bench, t.fx[0].id)[0] == 0.77
    ids = [f.id for t in s.project.tracks for f in t.fx]
    assert len(ids) == len(set(ids))
    wav = str(tmp_path / "far" / "a.wav")
    os.makedirs(os.path.dirname(wav))
    fake_engine.silence(wav, 1.0)
    s.import_file(wav)
    assert bench.until(lambda: any(x.startswith("Imported a") for x in bench.said))
    assert s.collect_files() == "Save the project first."
    s.save_project(str(tmp_path / "home" / "x"), done.append)
    assert bench.until(lambda: done)
    s.collect_files()
    assert bench.until(lambda: "1 file copied into the project folder" in bench.said)
    assert s.project.track(s.track_id).clips[0].take.file.startswith(str(tmp_path / "home"))


def test_collecting_brings_loaded_instruments_and_their_samples(tmp_path):
    import base64
    import json
    import shutil
    import fake_engine
    from studio import plugins, projectfile
    far = tmp_path / "Load sounds" / "Set"
    os.makedirs(str(far / "Oud samples"))
    fake_engine.silence(str(far / "Oud samples" / "low one.wav"), 0.1)
    fake_engine.silence(str(far / "Oud samples" / "high.wav"), 0.1)
    sfz = far / "Oud.sfz"
    sfz.write_text("// sample=not me.wav\n<control> default_path=Oud samples\\\n"
                   "<region> sample=low one.wav lokey=0 hikey=60\n"
                   "<region> sample=high.wav\nlokey=61\n<region> sample=lost.wav\n",
                   encoding="utf-8")
    font = tmp_path / "far.sf2"
    font.write_bytes(b"RIFF")
    p, home = model.Project(), tmp_path / "home"
    state = base64.b64encode(json.dumps({"params": {"a": 1.0}, "file": str(sfz)}).encode()).decode()
    for desc in (dict(plugins.builtin("sampler"), path=str(sfz)), plugins.soundfont(str(font)),
                 plugins.soundfont()):
        t = model.Track("x")
        t.fx = [model.Fx(desc)]
        p.tracks.append(t)
    p.tracks[0].fx[0].state = state
    frozen = model.Track("y")
    frozen.frozen = {"clips": [], "fx": [p.tracks[0].fx[0].data()]}
    p.tracks.append(frozen)
    files = projectfile.media_files(p)
    assert files == sorted([str(sfz), str(font)])
    where, missing = projectfile.copy_media(files, str(home))
    assert [os.path.basename(m) for m in missing] == ["lost.wav"]
    projectfile.repoint(p, where)
    projectfile.save(p, str(home / "a.mqproj"))
    # to another computer, where nothing of the old place is left
    shutil.move(str(home), str(tmp_path / "moved"))
    shutil.rmtree(str(tmp_path / "Load sounds"))
    text = (tmp_path / "moved" / "a.mqproj").read_text(encoding="utf-8")
    assert "Load sounds" not in text
    q, missing, _backup = projectfile.load(str(tmp_path / "moved" / "a.mqproj"))
    new = q.tracks[0].fx[0].desc["path"]
    assert new.startswith(str(tmp_path / "moved")) and q.tracks[3].frozen["fx"][0]["desc"]["path"] == new
    assert [os.path.isfile(x) for x in projectfile._sfz_samples(new)] == [True, True, False]
    assert os.path.isfile(q.tracks[1].fx[0].desc["path"])
    assert q.tracks[2].fx[0].desc["path"] == plugins.BUNDLED
    assert json.loads(base64.b64decode(q.tracks[0].fx[0].state)) == {"params": {"a": 1.0}}
    assert projectfile.copy_media(projectfile.media_files(q), str(tmp_path / "moved"))[0][new] == new


def test_a_computer_without_sound_is_told_so(tmp_path):
    from studio_help import FAKE
    bench = Bench(tmp_path, command=FAKE + ["--no-device"])
    assert len(bench.said) == 1 and bench.said[0].startswith("No sound device was found.")
    bench.close()


def test_plugins_run_in_a_process_of_their_own(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    s.add_fx(dict(VITAL, name="Vital"), tid=s.track_id)
    bench.settle()
    f = s.project.track(s.track_id).fx[0]
    assert f.isolated and model.Fx.load({"desc": VITAL}).isolated
    asked = []
    ask = s.sync.ask
    s.sync.ask = lambda method, params, done=None: asked.append((method, params)) or ask(
        method, params, done)
    s.reload_fx(f.id)
    assert [p["isolated"] for m, p in asked if m == "fx.add"] == [True]
    assert "less safe" in s.toggle_isolated(f.id)
    built = model.Fx({"format": "builtin", "uid": "reverb", "name": "Reverb"})
    s.project.track(s.track_id).fx.append(built)
    s.history.commit("test")
    bench.settle()
    assert [p["isolated"] for m, p in asked if m == "fx.add"][-1] is False
    assert "always runs inside" in s.toggle_isolated(built.id)


def test_crashed_plugins_are_named_and_loaded_again_with_one_key(bench):
    s = bench.studio
    s.add_track("Oud", OUD)
    bench.settle()
    f = s.project.tracks[0].fx[0]
    assert "running" in s.reload_crashed()
    bench.ask("test.event", {"ev": "fx.crashed", "fx": f.id, "name": "x"})
    bench.settle()
    assert "%s crashed. The rest goes on. Control Shift P loads it again." % f.name in bench.said
    assert f.name in s.reload_crashed()
    bench.settle()
    assert "not running" not in s.track_text()


def test_every_route_for_quarter_tones_has_words(bench):
    s = bench.studio
    texts = [s.tuning_route_text(r) for r in s.TUNING_ROUTES]
    assert len(set(texts)) == len(texts) and not set(texts) & set(s.TUNING_ROUTES)
    assert "not in chords" in s.tuning_route_text("mono")
