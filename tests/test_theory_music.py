# -*- coding: utf-8 -*-
"""Maqamat, iqa'at, intonation, and the arithmetic of the score tools."""
import math
import threading
import wave

import pytest

import arrangement as ARR
import automation as AUTO
import iqaat as IQ
import maqamanalysis as AN
import maqamat as MAQ
import maqamtheory as TH
import midtools as MT
import mixing as MIX
import ornaments as ORN
import session as SESSION
import transforms as TR
from score import (Note, Score, TempoEvent, TimeSignature, Track, midi_to_name,
                   recording_to_score, spell_pitch)

BY_NAME = {m["n"]: m for m in MAQ.MAQAMS}


# ---------------------------------------------------------------- maqamat ---
def test_list_order_is_stable():
    """Settings store the position in the list."""
    assert [m["n"] for m in MAQ.MAQAMS][:4] == ["Rast", "Bayati", "Hijaz", "Saba"]
    assert len(MAQ.MAQAMS) == len(BY_NAME) == 28
    assert len(IQ.IQAAT) == len({r["n"] for r in IQ.IQAAT}) == 37


@pytest.mark.parametrize("m", MAQ.MAQAMS, ids=lambda m: m["n"])
def test_what_sounds_is_what_is_written(m):
    assert MAQ.active_degrees(m) == m["deg"]
    assert MAQ.active_name(m) == m["n"]
    assert TH.maqam_family(m["n"]) == MAQ.MAQAM_INFO[m["n"]][0]
    assert m["q"] == any(d % 100 for d in m["deg"]) or m["tonicCents"]


@pytest.mark.parametrize("name,tonic,degrees", [
    ("Yakah", "G", [0, 200, 350, 500, 700, 850, 1000]),
    ("Awj Iraq", "B", [0, 150, 350, 450, 750, 850, 1050]),
    ("Rahat al-Arwah", "B", [0, 150, 350, 450, 750, 850, 1050]),
    ("Bastanigar", "E", [0, 150, 350, 500, 650, 750, 1050]),
    ("Hijazkar Kurd", "C", [0, 100, 300, 500, 700, 800, 1000]),
    ("Awj Ara", "B", [0, 100, 400, 500, 700, 800, 1100]),
    ("Shadd Araban", "G", [0, 100, 400, 500, 700, 800, 1100]),
    ("Suzidil", "A", [0, 100, 400, 500, 700, 800, 1100])])
def test_corrected_maqamat(name, tonic, degrees):
    assert (BY_NAME[name]["tonic"], BY_NAME[name]["deg"]) == (tonic, degrees)


def test_ajnas_are_named_by_the_maqam_itself():
    def pair(n):
        return tuple(j[2] for j in TH.maqam_ajnas(BY_NAME[n])[:2])
    assert pair("Sikah") == ("Sikah", "Rast")
    assert pair("Athar Kurd") == ("Athar Kurd", "Hijaz")
    assert pair("Saba") == ("Saba", "Hijaz")
    assert pair("Mahur") == ("Rast", "Ajam")
    assert "third" in TH.describe_maqam(BY_NAME["Sikah"])
    ar = TH.compare_maqamat("Rast", "Suznak", arabic=True)
    assert MAQ.JINS_AR["Rast"] in ar and "1.0" not in ar


def test_positions_and_sayr():
    assert [TH.position_name(c) for c in (-500, -300, -150, 0, 350, 1050)] == [
        "Yegah", "Ushayran", "Iraq", "Rast", "Sikah", "Awj"]
    assert TH.generate_sayr(BY_NAME["Hijazkar"])[0] == 7
    assert TH.generate_sayr(BY_NAME["Rast"])[0] == 0
    for m in MAQ.MAQAMS:
        assert TH.generate_sayr(m)[-1] == 0


def test_every_jins_can_be_reached_again():
    for m in MAQ.MAQAMS:
        if "lower" in m and m["join"] != 350:
            lows = MAQ.LOWER_CHOICES_5 if m["join"] >= 700 else MAQ.LOWER_CHOICES_4
            ups = MAQ.UPPER_CHOICES_5 if m["join"] >= 700 else MAQ.UPPER_CHOICES_4
            assert m["lower"] in lows and m["upper"] in ups, m["n"]


# ------------------------------------------------------------- intonation ---
@pytest.mark.parametrize("key", MAQ.INTONATION_ORDER)
def test_intonations_stay_close_and_in_order(key):
    for m in MAQ.MAQAMS:
        degs = MAQ.tuned_degrees(m, key)
        assert len(degs) == len(m["deg"]) and degs[0] == 0
        assert all(a < b for a, b in zip(degs, degs[1:])) and degs[-1] < 1200
        assert max(abs(a - b) for a, b in zip(degs, m["deg"])) <= 50, (m["n"], degs)
        assert abs(MAQ.tonic_offset(m, key) - m.get("tonicCents", 0)) <= 40


def test_sikah_degree_differs_by_region():
    third = [MAQ.tuned_degrees(BY_NAME["Rast"], k)[2] for k in
             ("egyptian", "24tet", "cairo1932", "syrian", "turkish")]
    assert third == sorted(third) and third[0] == 342 and third[3] == 356
    assert third[4] == pytest.approx(17 * 1200 / 53.0, abs=0.01)


def test_default_pitch_is_unchanged_and_the_note_sikah_agrees():
    rast, sikah = BY_NAME["Rast"], BY_NAME["Sikah"]
    assert MAQ.freq_for(rast, 0, 0) == pytest.approx(261.63 / 2)
    assert MAQ.freq_for(rast, 2, 0, intonation="24tet") == MAQ.freq_for(rast, 2, 0)
    for key in MAQ.INTONATION_ORDER:         # E half-flat as Rast's 3rd and as a tonic
        a, b = MAQ.freq_for(rast, 2, 0, intonation=key), MAQ.freq_for(sikah, 0, 0, intonation=key)
        assert abs(1200 * math.log(a / b, 2)) < 1


# ---------------------------------------------------------------- iqa'at ---
@pytest.mark.parametrize("r", IQ.IQAAT, ids=lambda r: r["n"])
def test_cycle_length_and_ornament(r):
    assert len(r["pat"]) * 4 == r["beats"] * r["res"]
    assert set(r["pat"]) <= set("DTt-")
    orn = ORN.ORNAMENTED[r["n"]]
    assert len(orn) == len(r["pat"])
    assert all(o == p or (p == "-" and o == "t") for o, p in zip(orn, r["pat"]))


@pytest.mark.parametrize("name,strokes", [
    ("Malfuf", "D--T--T-"), ("Fallahi", "DT-TD-T-"), ("Samai Thaqil", "D--T-DDT--"),
    ("Yuruk Semai", "DTTDT-"), ("Nawakht", "D-TD-TT"), ("Awis", "D-TD-TTDD-T"),
    ("Jurjina", "D-TT-D-T--"), ("Mukhammas", "D-D-D-T-T-TTD-TT"),
    ("Muhajjar", "D-D-D---T---D--T--T-T---T-T-"), ("Aksak Semai", "D-TT-D-T-T"),
    ("Nawari", "T-D---T-D---T---"), ("Karachi", "T---T-D-")])
def test_sourced_strokes(name, strokes):
    assert "".join(next(r for r in IQ.IQAAT if r["n"] == name)["pat"]) == strokes


# --------------------------------------------------------------- session ---
def test_overdub_on_an_empty_session_does_not_lock_up():
    s = SESSION.Session()
    done = []
    t = threading.Thread(target=lambda: done.append(s.start_overdub()), daemon=True)
    t.start()
    t.join(5)
    assert done == [True] and s.state == SESSION.RECORDING


def test_recording_with_drum_hits():
    s = recording_to_score([(0.0, 1, 440.0), (0.5, 1, ("drum", 36)), (1.0, 1, 220.0)])
    assert [(t.is_percussion, len(t.notes)) for t in s.tracks] == [(False, 2), (True, 1)]
    assert s.tracks[0].notes[0].duration == 960          # the hit does not cut the note
    assert len(recording_to_score([(0.0, 1, ("drum", 38))]).tracks) == 1


# ------------------------------------------------------------ transforms ---
def melody(*pitches, drums=False):
    s = Score()
    t = s.new_track("M")
    for i, (key, cents) in enumerate(pitches):
        t.add(Note(key, i * 480, 480, 90, cents))
    if drums:
        d = s.new_track("D", channel=9)
        d.is_percussion = True
        d.add(Note(36, 0, 100, channel=9))
    return s


def pitches(s, i=0):
    return [n.pitch_midi * 100 + n.cents for n in s.tracks[i].notes]


def test_pitch_transforms_leave_drums_alone():
    for fn in (lambda s: TR.transpose(s, 5), lambda s: TR.invert(s, 60),
               lambda s: TR.retune_to_maqam(s, "Bayati", 62)):
        s = melody((60, 0), (64, 0), drums=True)
        fn(s)
        assert s.tracks[1].notes[0].pitch_midi == 36
    assert TR.harmonize_parallel(melody((60, 0), drums=True), 4, track_index=1) is None


def test_transpose_and_retune():
    s = melody((64, -50), (127, 0))
    TR.transpose(s, 5)
    assert pitches(s) == [6850, 12000]
    TR.transpose(s, 0.5)
    assert pitches(s) == [6900, 12050]
    s = melody((64, 0), (71, 0), (60, 0))
    assert TR.retune_to_maqam(s, "Rast", 60) == 2
    assert [(n.pitch_midi, n.cents) for n in s.tracks[0].notes] == [(64, -50), (71, -50), (60, 0)]
    s = melody((66, 40))
    TR.retune_to_maqam(s, "Sikah", 63.5)                 # E half-flat
    assert pitches(s) == [6700]


def test_tempo_change_is_applied_once_and_to_the_whole_map():
    s = melody((60, 0), (62, 0), (64, 0))
    s.tempos = [TempoEvent(0, 100), TempoEvent(480, 50)]
    before = s.ticks_to_seconds(s.length_ticks())
    TR.stretch_to_tempo(s, 100, 200)
    assert s.ticks_to_seconds(s.length_ticks()) == pytest.approx(before / 2)


def test_scale_time_keeps_tempo_changes_under_their_notes():
    s = melody((60, 0), (62, 0))
    s.tempos = [TempoEvent(0, 100), TempoEvent(480, 50)]
    TR.scale_time(s, 2)
    assert s.tempos[1].tick == s.tracks[0].notes[1].start == 960


def test_legato_moves_whole_chords_and_quantize_rounds():
    s = Score()
    t = s.new_track()
    for key in (60, 64):
        t.add(Note(key, 0, 10))
    t.add(Note(67, 480, 10))
    TR.legato(s, 0)
    assert [n.duration for n in t.notes] == [480, 480, 10]
    s = melody((60, 0))
    s.tracks[0].notes[0].start = 119
    TR.quantize(s, 120, 0.5)
    assert s.tracks[0].notes[0].start in (119, 120)
    TR.quantize(s, 0)


def test_drone_on_a_half_flat_tonic():
    s = melody((64, -50))
    assert pitches(s, 0) == [6350]
    d = TR.add_drone(s, 51.5)
    assert [n.pitch_midi * 100 + n.cents for n in d.notes] == [5150, 5850]


def test_spelling():
    assert spell_pitch(64, -50)[:3] == ("E", -0.5, 4)
    assert spell_pitch(63, 50)[:3] == ("E", -0.5, 4)
    assert midi_to_name(64, -50) == "E4 half-flat"


# ---------------------------------------------- midtools, mixing, arranging ---
def test_tools_keep_metre_pan_and_drums():
    s = melody((60, 0), drums=True)
    s.time_signatures = [TimeSignature(0, 10, 8)]
    s.tempos.append(TempoEvent(480, 90))
    s.tracks[0].pan = -0.4
    mixer = MIX.MixerModel()
    mixer.ensure_strips_for_score(s)
    for out in (MT.transpose_track(s, 0, 2), MIX.apply_to_score(s, mixer)):
        assert out.time_signatures[0].numerator == 10 and len(out.tempos) == 2
        assert out.tracks[0].pan == pytest.approx(-0.4)
        assert out.tracks[1].is_percussion and out.tracks[1].channel == 9
    assert [t.is_percussion for t in MT.merge_tracks(s).tracks] == [False, True]
    assert MT.ambitus(s)[2] == 0
    assert "changes 1 time:" in MT.describe_tempo(s)


def test_arrangement():
    s = melody((60, 0), (62, 0))
    s.tracks[0].program = 40
    s.tracks[0].notes[1].duration = 900
    clip = ARR.Clip.from_score_range(s, 0, 960)
    assert clip.length_ticks == 960                       # a ringing note adds no time
    a = ARR.Arrangement()
    a.copy_track_settings(s)
    a.place(clip, 0)
    sec = a.add_section("A", 0, 960)
    regions, _ = a.duplicate_section(sec, at_tick=480)    # used to add copies for ever
    assert len(regions) == 1 and len(a.regions) == 2
    assert a.flatten().tracks[0].program == 40


def test_automation_holds_step_on_time():
    lane = AUTO.AutomationLane({"what": "volume"})
    lane.add(0, 1.0, AUTO.HOLD)
    lane.add(1, 0.5)
    lane.add(2, 0.5)
    assert [lane.value_at(t) for t in (0, 0.99, 1, 1.5)] == [1.0, 1.0, 0.5, 0.5]


# -------------------------------------------------------------- analysis ---
@pytest.mark.parametrize("name,tonic", [("Rast", "C"), ("Bayati", "D"), ("Saba", "D"),
                                        ("Suzidil", "A"), ("Shadd Araban", "G"),
                                        ("Sikah", "E half-flat")])
def test_detects_a_plain_scale(name, tonic):
    m = BY_NAME[name]
    base = {"C": 60, "D": 62, "E": 63.5, "G": 67, "A": 69}[m["tonic"]] * 100
    path = [0, 1, 2, 3, 4, 5, 6, 7, 6, 5, 4, 3, 2, 1, 0, 0]
    s = Score()
    t = s.new_track()
    for i, d in enumerate(path):
        c = base + TH.degree_to_cents(m, d)
        key = int(math.floor(c / 100 + 0.5))
        t.add(Note(key, i * 480, 480 if i < 15 else 1920, 90, c - key * 100))
    d = s.new_track(channel=9)
    d.is_percussion = True
    for i in range(16):
        d.add(Note(42, i * 480, 480, channel=9))          # must not be heard as F sharp
    found = AN.detect_maqam(s)
    assert (found["maqam"], found["tonic"]) == (name, tonic)


def test_transcriber_follows_a_quarter_tone(tmp_path):
    import transcribe as TX
    rate, f = 22050, 440.0 * 2 ** (-0.5 / 12)             # exactly between two semitones
    path = str(tmp_path / "q.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            int(9000 * math.sin(2 * math.pi * f * (1 + 0.003 * math.sin(i / 1500.0)) * i / rate)
                ).to_bytes(2, "little", signed=True) for i in range(rate * 2)))
    score, _info = TX.transcribe_file(path, detect_tempo=False)
    longest = max(score.all_notes(), key=lambda n: n.duration)
    assert longest.duration > 480
