# -*- coding: UTF-8 -*-
"""The studio with the real engine on its null sound device. Skipped where the
engine has not been built (engine/build-native, or MAQAM_ENGINE)."""
import array
import math
import os
import random
import time
import wave

import pytest

from studio_help import HERE, Bench, melody
from studio import model, plugins

ENGINE = os.environ.get("MAQAM_ENGINE") or os.path.join(
    HERE, os.pardir, "engine", "build-native", "maqamengine")
pytestmark = pytest.mark.skipif(not os.path.isfile(ENGINE), reason="the engine is not built")

PIANO = plugins.soundfont()


@pytest.fixture
def bench(tmp_path):
    made = Bench(tmp_path, engine=False, command=[ENGINE])
    made.studio.sync.device = {"type": "null"}
    made.start()
    yield made
    made.close()


def samples(path):
    with wave.open(path) as w:
        assert w.getsampwidth() == 2
        data = array.array("h", w.readframes(w.getnframes()))
        return [x / 32768.0 for x in data[::w.getnchannels()]], w.getframerate()


def strength(data, rate, hz):
    """How much of one frequency there is (Goertzel)."""
    k = 2 * math.cos(2 * math.pi * hz / rate)
    a = b = 0.0
    for i, x in enumerate(data):
        x *= 0.5 - 0.5 * math.cos(2 * math.pi * i / len(data))
        a, b = x + k * a - b, a
    return math.sqrt(max(0.0, a * a + b * b - k * a * b)) / len(data)


def render(bench, path, **how):
    done = []
    text = bench.studio.render(path, fmt="wav16", done=done.append, **how)
    assert text == "Rendering", text
    assert bench.until(lambda: done, 60) and done == [True], bench.said


def quarter_tone(bench, path):
    """Is the rendered note E half-flat, and neither E nor E flat?"""
    data, rate = samples(path)
    part = data[int(rate * 0.3):int(rate * 0.3) + 32768]
    level = {n: strength(part, rate, 440.0 * 2 ** ((n - 6900) / 1200.0))
             for n in (6300, 6340, 6350, 6360, 6400)}
    assert max(level, key=level.get) == 6350, level
    assert level[6350] > 5 * max(level[6300], level[6400]), level


def held(s, preset="Violin"):
    s.add_track("Tune", PIANO, preset)
    c = model.Clip(model.Take("midi"), 0.0, 4.0)
    c.take.notes = [model.Note(0, 4, 64, -50, 0.8)]
    s.project.track(s.track_id).clips.append(c)
    s.item_id, s.selected = c.id, {c.id}
    s.history.commit("test")


def test_a_rendered_quarter_tone_is_a_quarter_tone(bench, tmp_path):
    held(bench.studio)
    bench.settle()
    path = str(tmp_path / "a.wav")
    render(bench, path, stems=True)
    quarter_tone(bench, path)
    quarter_tone(bench, str(tmp_path / "a - Tune.wav"))
    assert any("2 files rendered" in x and "LUFS" in x for x in bench.said)


def test_a_sound_of_another_keyboard_plays_quarter_tones(bench, tmp_path):
    """The .sfz a Korg sound is turned into, on a studio track."""
    from test_soundsets_core import kmp, ksf, soundsets
    folder = tmp_path / "Oud"
    folder.mkdir()
    (folder / "A.KSF").write_bytes(ksf("low"))
    (folder / "OUD.KMP").write_bytes(kmp("Oud", [(69, 127, 0, 0, "A.KSF")]))
    opened = soundsets.open(str(folder))
    path = opened.export_sfz(opened.items[0], folder=str(tmp_path))
    s = bench.studio
    s.add_track("Oud", dict(plugins.builtin("sampler"), path=path))
    c = model.Clip(model.Take("midi"), 0.0, 4.0)
    c.take.notes = [model.Note(0, 4, 64, -50, 0.8)]
    s.project.track(s.track_id).clips.append(c)
    s.history.commit("test")
    out = str(tmp_path / "oud.wav")
    render(bench, out)
    quarter_tone(bench, out)
    # collected, and opened again when the place it came from is gone
    home, done = str(tmp_path / "home" / "a.mqproj"), []
    s.save_project(home, done.append)
    assert bench.until(lambda: done)
    s.collect_files()
    assert bench.until(lambda: "1 file copied into the project folder" in bench.said)
    assert bench.until(lambda: not s.dirty)
    bench.settle()
    os.rename(path, path + ".gone")
    os.rename(str(folder), str(folder) + " gone")
    s.open_project(home)
    assert bench.until(lambda: len([x for x in bench.said if x.startswith("Opened")]) == 1), \
        bench.said
    bench.settle()
    assert not s.sync.failed
    again = str(tmp_path / "again.wav")
    render(bench, again)
    quarter_tone(bench, again)


def test_freeze_sounds_the_same(bench, tmp_path):
    s = bench.studio
    held(s)
    s.set_volume(-6)
    s.set_pan(0.0)
    bench.settle()
    before, after = str(tmp_path / "a.wav"), str(tmp_path / "b.wav")
    render(bench, before)
    s.freeze_track()
    assert bench.until(lambda: "Tune is frozen" in bench.said, 30), bench.said
    bench.settle()
    render(bench, after)
    quarter_tone(bench, after)
    a, rate = samples(before)
    b, _rate = samples(after)

    def level(x):
        x = x[rate // 2:rate * 2]
        return 10 * math.log10(sum(v * v for v in x) / len(x))
    assert abs(level(a) - level(b)) < 0.5
    s.unfreeze_track()
    assert s.project.tracks[0].fx


def test_split_drone_goes_on(bench, tmp_path):
    s = bench.studio
    held(s)
    s.cursor = 2.0
    s.split_items()
    s.step_track(0)
    s.delete_items()
    s.select_items()
    path = str(tmp_path / "a.wav")
    render(bench, path)
    quarter_tone(bench, path)


def test_a_killed_engine_comes_back_with_the_project(bench, tmp_path):
    s = bench.studio
    held(s)
    bench.settle()
    s.add_fx(plugins.builtin("compressor"))
    bench.settle()
    fid = s.project.tracks[0].fx[1].id
    box = []
    s.fx_params(fid, box.append)
    assert bench.until(lambda: box)
    p = next(x for x in box[0] if not x.get("steps") and not x["readOnly"])
    changed = []
    s.set_param(fid, p, value=0.31, done=changed.append)
    assert bench.until(lambda: changed)
    bench.link._process.kill()
    assert bench.until(lambda: any("engine is back" in x for x in bench.said))
    bench.settle()
    again = []
    s.fx_params(fid, again.append)
    assert bench.until(lambda: again)
    assert next(x for x in again[0] if x["id"] == p["id"])["value"] == pytest.approx(0.31, abs=.01)
    path = str(tmp_path / "a.wav")
    render(bench, path)
    quarter_tone(bench, path)


def test_live_notes_are_recorded_with_their_tuning(bench):
    s = bench.studio
    s.add_track("Oud", PIANO)
    bench.settle()
    s.record()
    bench.settle()
    time.sleep(0.2)
    voice = bench.link.note_on(64, -50, 0.8)
    time.sleep(0.3)
    bench.link.note_off(voice)
    time.sleep(0.1)
    bench.settle()
    s.stop()
    assert bench.until(lambda: "Oud: 1 note" in bench.said), bench.said
    n = s.project.tracks[0].clips[0].take.notes[0]
    assert n.pitch == 6350 and n.len == pytest.approx(0.5, abs=0.15)


def test_playing_meters_and_exact_stop(bench):
    s = bench.studio
    held(s)
    bench.settle()
    s.select_time(0, 1)
    s.play_selection()
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        s.poll_meters()
        bench.settle()
        time.sleep(0.05)
    assert s.loudest[s.track_id][0] > -60 and s.loudest["master"][0] > -60
    assert bench.until(lambda: s.transport == "stopped", 5)


def test_random_editing_is_never_refused(bench):
    """Whatever the studio sends, the engine must accept without a warning."""
    s, rng = bench.studio, random.Random(5)
    melody(s, [(i, 1, 60 + i, -50) for i in range(4)])

    def any_fx():
        every = [f.id for t in s.project.tracks for f in t.fx]
        return rng.choice(every) if every else "none"
    work = [lambda: s.add_track("A", PIANO), s.delete_track, s.duplicate_track, s.add_bus,
            lambda: s.add_fx(plugins.builtin("eq")), lambda: s.step_track(rng.choice((-1, 1))),
            lambda: s.move_track(rng.choice((-1, 1))), s.make_folder, s.toggle_mute,
            lambda: s.nudge_volume(-1), s.split_items, s.duplicate_items, s.undo, s.undo, s.redo,
            lambda: s.toggle_bypass(any_fx()), lambda: s.move_fx(any_fx(), 1),
            lambda: s.remove_fx(any_fx()), s.toggle_marked, s.insert_midi_item, s.copy_fx,
            s.paste_fx, lambda: s.go_to(rng.randrange(8)), lambda: s.step_item(1),
            lambda: s.add_point("vol", -3), lambda: s.set_tempo(rng.randrange(60, 200)),
            lambda: s.set_meter(rng.randrange(2, 11), 8), s.add_drone,
            lambda: s.play(), s.stop,
            lambda: s.set_send(rng.choice([t.id for t in s.project.all_tracks()]))]
    for i in range(200):
        rng.choice(work)()
        if len(s.project.tracks) > 12:
            s.delete_track()
        if i % 20 == 0:
            bench.settle()
    bench.settle()
    allowed = ("loaded", "clips")
    odd = [x for x in bench.said if not any(a in x for a in allowed)]
    assert odd == []
    got = bench.ask("meter.get")
    assert set(got) == {t.id for t in s.project.all_tracks()}


def test_the_takht_plays_with_its_own_instruments(bench, tmp_path):
    s = bench.studio
    s.new_project(("ready", "takht"))
    bench.settle()
    assert bench.until(lambda: not s._presets_under_way(), 10)
    s.time_selection = (0.0, 4.0)
    s.add_iqaa("Maqsum", ("Darbuka", "Riqq", "Daff"))
    s.add_drone()
    s.time_selection = None
    for t in [t for t in s.project.tracks if t.kind == "track" and not t.clips]:
        c = model.Clip(model.Take("midi"), 0.0, 4.0)
        drum = t.fx[0].desc["uid"] == "percussion"
        c.take.notes = [model.Note(i, 1, 36 if drum else 62 + i, 0 if drum else -50)
                        for i in range(4)]
        t.clips.append(c)
    s.history.commit("test")
    bench.settle()
    assert s.sync.failed == {} and bench.said == []
    room = next(t for t in s.project.tracks if t.kind == "bus").fx[0]
    rows = []
    s.fx_params(room.id, rows.append)
    assert bench.until(lambda: rows)
    assert {p["id"]: p["text"] for p in rows[0]}["mix"].startswith("100")
    path = str(tmp_path / "t.wav")
    render(bench, path, stems=True)
    names = [t.name for t in s.project.tracks if t.clips]
    assert len(names) == 10
    for name in names:
        data, _rate = samples(str(tmp_path / ("t - %s.wav" % name)))
        assert max(map(abs, data)) > 0.01, name
    loud = max(map(abs, samples(path)[0]))
    assert 0.02 < loud <= 1.0


def test_every_quick_instrument_plays_quarter_tones(bench, tmp_path):
    s = bench.studio
    for uid, preset in (("pluck", "Oud"), ("pluck", "Qanun"), ("pluck", "Buzuq"),
                        ("analog", "Ney"), ("analog", "Violin"), ("analog", "Drone")):
        s.new_project()
        s.add_track(preset, plugins.builtin(uid), preset)
        c = model.Clip(model.Take("midi"), 0.0, 4.0)
        c.take.notes = [model.Note(0, 4, 64, -50, 0.8)]
        s.project.tracks[0].clips.append(c)
        s.history.commit("test")
        path = str(tmp_path / (preset + ".wav"))
        render(bench, path)
        data, rate = samples(path)
        part = data[int(rate * 0.3):int(rate * 0.3) + 65536]
        # Double strings are a few cents apart on purpose, so look at the
        # middle of what sounds around the note.
        level = {n: strength(part, rate, 440.0 * 2 ** ((6350 + n - 6900) / 1200.0)) ** 2
                 for n in range(-24, 25, 3)}
        middle = sum(n * x for n, x in level.items()) / sum(level.values())
        assert abs(middle) < 3 and max(data) > 0.01, (preset, middle)


def test_a_stretched_recording_keeps_its_pitch_and_a_shifted_one_its_length(bench, tmp_path):
    s, rate = bench.studio, 44100
    source = str(tmp_path / "tone.wav")
    with wave.open(source, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(array.array("h", [int(9000 * math.sin(2 * math.pi * 330 * i / rate))
                                        for i in range(2 * rate)]).tobytes())
    done = []
    s.import_file(source, done.append)
    assert bench.until(lambda: done)
    c = s.current_item()
    length = c.len
    for change, hz, long in ((lambda: s.set_stretch(1.5), 330, 1.5),
                             (lambda: s.set_item_pitch(-0.5), 330 * 2 ** (-0.5 / 12), 1.5)):
        change()
        bench.settle()
        assert c.len == pytest.approx(length * long)
        out = str(tmp_path / "out.wav")
        render(bench, out)
        data, r = samples(out)
        part = data[int(r * 2.2):int(r * 2.2) + 32768]     # past the end of the file as recorded
        level = {k: strength(part, r, hz * 2 ** (k / 1200.0)) for k in (-100, -50, 0, 50, 100)}
        assert max(level, key=level.get) == 0 and level[0] > 0.02, level
