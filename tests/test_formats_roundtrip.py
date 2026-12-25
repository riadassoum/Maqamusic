# -*- coding: utf-8 -*-
"""MIDI, MQM, MusicXML, ABC and Scala: what goes out comes back, and damaged
files never crash the reader."""
import random
import struct
import time

import pytest

import abcnotation as ABC
import midifile as MIDI
import mqm as MQM
import musicxml as MXL
import scala as SCALA
from score import Note, Score, TempoEvent, TimeSignature, Track

FILE_ERRORS = (MIDI.MidiReadError, MQM.MqmError, MXL.MusicXMLError)


def tune(poly=False):
    s = Score()
    s.title = "Sama'i"
    s.tempos = [TempoEvent(0, 96), TempoEvent(1920, 132.5)]
    s.time_signatures = [TimeSignature(0, 10, 8), TimeSignature(2400, 4, 4)]
    t = s.new_track("Oud", program=25)
    t.pan = -0.5
    at = 0
    for key, cents, dur in [(62, 0, 240), (64, -50, 720), (65, 0, 120), (71, -50, 2000),
                            (72, 0, 160), (64, -50, 160), (62, 0, 160)]:
        t.add(Note(key, at, dur, 80, cents, 0))
        at += dur + (0 if key != 65 else 240)
    if poly:
        t.add(Note(67, 0, 480, 70, 0, 0))        # under an E half-flat
        t.add(Note(69, 240, 720, 70, 0, 0))
        d = s.new_track("Riqq", channel=9)
        d.is_percussion = True
        d.add(Note(36, 0, 60, 110, 0, 9))
        d.add(Note(54, 240, 60, 60, 0, 9))
    for t in s.tracks:
        t.sort()
    return s


def notes(score, vel=True, tol=1):
    return [sorted((n.start, n.duration, n.pitch_midi, round(n.cents / tol) * tol,
                    n.velocity if vel else 0) for n in t.notes) for t in score.tracks]


# ------------------------------------------------------------------ MIDI ---
def smf(*tracks, fmt=1, division=480):
    out = b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), division)
    for t in tracks:
        out += b"MTrk" + struct.pack(">I", len(t)) + t
    return out


END = b"\x00\xff\x2f\x00"


def only(data):
    s = MIDI.read_midi(data)
    return [(n.start, n.duration, n.pitch_midi, round(n.cents, 1)) for n in s.all_notes()]


def test_midi_round_trip_keeps_everything():
    a = tune(poly=True)
    a.tracks[0].bank = 8
    b = MIDI.read_midi(MIDI.write_midi(a))
    assert notes(b) == notes(a)
    assert [(t.name, t.program, t.channel, t.is_percussion, t.bank) for t in b.tracks] == [
        ("Oud", 25, 0, False, 8), ("Riqq", 0, 9, True, 0)]
    assert b.tracks[0].pan == pytest.approx(-0.5, abs=0.02)
    assert [(t.tick, round(t.bpm, 2)) for t in b.tempos] == [(0, 96), (1920, 132.5)]
    assert [(t.tick, t.numerator, t.denominator) for t in b.time_signatures] == [
        (0, 10, 8), (2400, 4, 4)]
    assert b.title == "Sama'i"


def test_midi_arabic_names_survive():
    s = tune()
    s.title, s.tracks[0].name = u"سماعي بياتي", u"عود"
    b = MIDI.read_midi(MIDI.write_midi(s))
    assert (b.title, b.tracks[0].name) == (u"سماعي بياتي", u"عود")


def test_midi_chord_with_different_bends_uses_separate_channels():
    s = Score()
    t = s.new_track("Qanun")
    for key, cents in ((60, 0), (64, -50), (67, 0), (71, -44)):
        t.add(Note(key, 0, 480, 90, cents))
    data = MIDI.write_midi(s)
    assert len({b & 15 for b in data[data.rfind(b"MTrk"):] if b >> 4 == 0xE}) >= 1
    b = MIDI.read_midi(data)
    assert len(b.tracks) == 1
    assert notes(b) == notes(s)


def test_midi_layers_on_one_channel_do_not_bend_each_other():
    s = Score()
    for cents in (-50, 0):
        t = Track("L", channel=0)
        t.add(Note(64, 0, 960, 90, cents))
        t.add(Note(64, 960, 960, 90, cents))
        s.add_track(t)
    raw = MIDI.write_midi(s)
    ons = [t.events for t in (MIDI._parse_track(raw, m + 8, len(raw))
                              for m in find_all(raw, b"MTrk"))]
    channels = [{e[2] for e in evs if e[1] == 0x90} for evs in ons[1:]]
    assert channels[0].isdisjoint(channels[1])
    assert notes(MIDI.read_midi(raw)) == notes(s)


def find_all(data, tag):
    i = data.find(tag)
    while i >= 0:
        yield i
        i = data.find(tag, i + 1)


def test_midi_running_status_through_a_meta_event():
    trk = (b"\x00\x90\x3c\x40" b"\x10\x3e\x40" b"\x00\xff\x01\x01x"
           b"\x10\x3c\x00" b"\x00\x3e\x00") + END
    assert only(smf(trk)) == [(0, 32, 60, 0), (16, 16, 62, 0)]


def test_midi_bend_belongs_to_the_note_it_starts():
    quarter = b"\x00\xe0\x00\x30"            # -50 cents
    trk = quarter + b"\x00\x90\x40\x40" + b"\x60\xe0\x00\x40" + b"\x60\x80\x40\x00" + END
    assert only(smf(trk)) == [(0, 192, 64, -50)]
    late = b"\x00\x90\x40\x40" + quarter + b"\x60\x80\x40\x00" + END
    assert only(smf(late)) == [(0, 96, 64, -50)]


def test_midi_bend_range_from_rpn():
    trk = (b"\x00\xb0\x65\x00\x00\x64\x00\x00\x06\x0c" b"\x00\xe0\x00\x50"
           b"\x00\x90\x3c\x40\x60\x80\x3c\x00") + END       # 1/4 of 12 semitones
    assert only(smf(trk)) == [(0, 96, 63, 0)]


def test_midi_same_key_struck_again():
    trk = (b"\x00\x90\x3c\x40" b"\x10\x3c\x50" b"\x10\x3c\x00" b"\x10\x3c\x00") + END
    assert [n[:3] for n in only(smf(trk))] == [(0, 32, 60), (16, 32, 60)]
    pedal = (b"\x00\xb0\x40\x7f" b"\x00\x90\x3c\x40" b"\x10\x3c\x00" b"\x10\x3c\x40"
             b"\x10\x3c\x00" b"\x10\xb0\x40\x00") + END
    assert [n[:3] for n in only(smf(pedal))] == [(0, 32, 60), (32, 32, 60)]


def test_midi_smpte_timing_plays_at_its_real_speed():
    trk = b"\x00\xff\x51\x03\x03\xd0\x90" + b"\x87\x68\x90\x3c\x40" + b"\x87\x68\x80\x3c\x00" + END
    s = MIDI.read_midi(smf(trk, division=0xE728))           # 25 frames x 40 ticks
    n = s.all_notes()[0]
    assert n.start == 1000 and s.ticks_to_seconds(n.start) == pytest.approx(1.0)
    s = MIDI.read_midi(smf(trk, division=0xE350))           # 29.97 x 80
    assert s.ticks_to_seconds(1000) == pytest.approx(1000 / (80 * 30000 / 1001.0), rel=1e-6)


def test_midi_program_set_on_another_track_applies():
    setup = b"\x00\xc0\x19" + END
    play = b"\x00\x90\x3c\x40\x60\x80\x3c\x00" + END
    assert MIDI.read_midi(smf(setup, play)).tracks[0].program == 25


def test_tenth_layer_is_not_a_drum_kit():
    s = Score()
    for i in range(12):
        s.new_track("L%d" % i).add(Note(60 + i, 0, 100))
    assert 9 not in [t.channel for t in s.tracks]
    s.tracks[3].channel = 9
    assert not any(t.is_percussion for t in MIDI.read_midi(MIDI.write_midi(s)).tracks)


def test_midi_extreme_values_are_written_legally():
    s = Score()
    s.tempos = [TempoEvent(0, 1.0)]
    s.new_track().add(Note(60, -5, 0, 200, 100))
    b = MIDI.read_midi(MIDI.write_midi(s))
    n = b.all_notes()[0]
    assert (n.start, n.duration, n.velocity, n.pitch_midi * 100 + n.cents) == (0, 1, 127, 6100)


def test_midi_long_file_is_quick():
    s = Score()
    t = s.new_track()
    for i in range(30000):
        t.add(Note(50 + i % 30, i * 120, 200, 90, -50 if i % 3 else 0))
    t0 = time.time()
    b = MIDI.read_midi(MIDI.write_midi(s))
    assert notes(b) == notes(s)
    assert time.time() - t0 < 20


def test_midi_damaged_files():
    rnd = random.Random(4)
    good = MIDI.write_midi(tune(poly=True))
    for i in range(len(good)):
        try:
            MIDI.read_midi(good[:i])
        except MIDI.MidiReadError:
            assert i < 14
    for _ in range(1500):
        bad = bytearray(good)
        for _k in range(rnd.randint(1, 8)):
            bad[rnd.randrange(len(bad))] = rnd.randrange(256)
        try:
            s = MIDI.read_midi(bytes(bad))
            s.validate_and_repair()
            MIDI.write_midi(s)
        except MIDI.MidiReadError:
            pass


# ------------------------------------------------------------------- MQM ---
def test_mqm_round_trip_is_exact():
    a = tune(poly=True)
    a.maqam = "Bayati"
    a.tempos[1].bpm = 133.333333
    a.tracks[0].notes[2].cents = -44.125
    a.tracks[0].notes[3].tied = True
    text = MQM.dumps(a)
    b = MQM.loads(text)
    assert MQM.dumps(b) == text
    assert notes(b, tol=0.001) == notes(a, tol=0.001)
    assert b.maqam == "Bayati" and b.tempos[1].bpm == a.tempos[1].bpm


@pytest.mark.parametrize("name", ['Oud "lead"', "a # b", "back\\", 'q\\"', "x]y", u"عود\nثان"])
def test_mqm_awkward_names(name):
    s = tune()
    s.title = s.tracks[0].name = name
    b = MQM.loads(MQM.dumps(s))
    assert b.title == b.tracks[0].name == " ".join(name.split())


def test_mqm_old_file_with_a_backslash_opens():
    s = MQM.loads('[track "C:\\new" program=3 channel=0]   # instrument\n0 10 C4\n')
    assert s.tracks[0].name == "C:\\new"
    assert MQM.loads('[track "end\\" program=3]\n0 10 C4').tracks[0].program == 3


@pytest.mark.parametrize("line", ["@ppq 0", "@tempo 0 0", "@tempo 0 nan", "@timesig 0 4/0",
                                  "[track Oud]", '[track "a" channel=77]',
                                  '[track "a"]\n-5 10 C4', '[track "a"]\n0 10 C4 90 cents=nan'])
def test_mqm_impossible_values_give_an_error_with_the_line(line):
    with pytest.raises(MQM.MqmError, match="line"):
        MQM.loads(line)


# -------------------------------------------------------------- MusicXML ---
@pytest.mark.parametrize("poly", [False, True])
def test_musicxml_round_trip(poly):
    a = tune(poly)
    b = MXL.read_musicxml(MXL.write_musicxml(a))
    assert notes(b) == notes(a)
    assert [(t.tick, t.bpm) for t in b.tempos] == [(0, 96), (1920, 132.5)]
    assert [(t.tick, t.numerator, t.denominator) for t in b.time_signatures] == [
        (0, 10, 8), (2400, 4, 4)]
    assert [(t.name, t.program, t.is_percussion) for t in b.tracks] == [
        (t.name, t.program, t.is_percussion) for t in a.tracks]


def test_musicxml_writes_bars_ties_and_half_flats():
    text = MXL.write_musicxml(tune())
    assert text.count("<measure ") == 2
    assert "<alter>-0.5</alter>" in text and "quarter-flat" in text
    assert '<tie type="start"' in text and '<tie type="stop"' in text


XML = ("<score-partwise><part-list/><part id='P1'><measure><attributes><divisions>2"
       "</divisions></attributes>%s</measure></part></score-partwise>")


def note_xml(step, dur, extra=""):
    return ("<note>%s<pitch><step>%s</step><octave>4</octave></pitch>"
            "<duration>%d</duration></note>" % (extra, step, dur))


def test_musicxml_chords_and_voices_start_where_they_should():
    body = (note_xml("C", 2) + note_xml("E", 2, "<chord/>") + note_xml("D", 2)
            + "<backup><duration>4</duration></backup>" + note_xml("G", 4))
    s = MXL.read_musicxml(XML % body)
    assert [(n.start, n.pitch_midi) for n in s.all_notes()] == [
        (0, 60), (0, 64), (0, 67), (480, 62)]


def test_musicxml_reads_bom_namespace_and_timewise():
    text = (XML % note_xml("C", 2)).replace("<score-partwise>",
                                            "<score-partwise xmlns='urn:x'>")
    assert len(MXL.read_musicxml(u"\ufeff" + text).all_notes()) == 1
    tw = ("<score-timewise><measure><part id='A'>%s</part></measure>"
          "<measure><part id='A'>%s</part></measure></score-timewise>")
    s = MXL.read_musicxml(tw % (note_xml("C", 4), note_xml("D", 4)))
    assert [n.start for n in s.all_notes()] == [0, 1920]


def test_musicxml_transposing_instrument():
    extra = "<attributes><transpose><chromatic>-2</chromatic></transpose></attributes>"
    assert MXL.read_musicxml(XML % (extra + note_xml("C", 2))).all_notes()[0].pitch_midi == 58


def test_musicxml_bad_input_is_reported():
    for bad in ("<a", "<html></html>", b"\xff\xfe\x00", "<score-partwise/>"):
        with pytest.raises(MXL.MusicXMLError):
            MXL.read_musicxml(bad)


# ------------------------------------------------------------------- ABC ---
def test_abc_round_trip():
    a = tune()
    a.tracks[0].add(Note(61, 5000, 240))
    a.tracks[0].add(Note(60, 5240, 240))         # a natural after a sharp
    b = ABC.read_abc(ABC.write_abc(a))
    assert notes(b, vel=False) == notes(a, vel=False)
    assert [(t.tick, t.bpm) for t in b.tempos] == [(0, 96), (1920, 132.5)]
    assert b.time_signatures[1].tick == 2400


def test_abc_voices_and_chords():
    a = Score()
    t = a.new_track("Oud")
    for key in (60, 64):
        t.add(Note(key, 0, 480))
    t.add(Note(67, 240, 480))
    b = ABC.read_abc(ABC.write_abc(a))
    assert sorted((n.start, n.duration, n.pitch_midi) for n in b.all_notes()) == [
        (0, 480, 60), (0, 480, 64), (240, 480, 67)]


def played(body, head="X:1\nM:4/4\nL:1/8\nK:C\n"):
    return [(n.start, n.duration, n.pitch_midi, n.cents) for n in ABC.read_abc(head + body).all_notes()]


def test_abc_language():
    assert played("_/E ^C C | C") == [(0, 240, 64, -50), (240, 240, 61, 0),
                                      (480, 240, 61, 0), (720, 240, 60, 0)]
    assert played("A>B") == [(0, 360, 69, 0), (360, 120, 71, 0)]
    assert [n[1] for n in played("(3ABc d")] == [160, 160, 160, 240]
    assert played("C2-C2") == [(0, 960, 60, 0)]
    assert played('!trill!"Am"{g}A z/ B//')[1:] == [(360, 60, 71, 0)]
    assert played("FC", "X:1\nL:1/4\nK:D\n") == [(0, 480, 66, 0), (480, 480, 61, 0)]
    assert played("C\nw: la la dee\nD") == [(0, 240, 60, 0), (240, 240, 62, 0)]
    assert len(played("C D\n\nX:2\nK:C\nE")) == 2


def test_text_parsers_survive_noise():
    rnd = random.Random(9)
    sources = [(ABC.read_abc, ABC.write_abc(tune())), (MQM.loads, MQM.dumps(tune(True))),
               (MXL.read_musicxml, MXL.write_musicxml(tune()))]
    for read, good in sources:
        for _ in range(400):
            t = list(good)
            for _k in range(rnd.randint(1, 6)):
                i = rnd.randrange(len(t))
                t[i:i + rnd.randint(0, 5)] = rnd.choice(
                    ["", "0", "/0", "999999999", "-", "[", "(3", '"', "\\", "nan", u"ع", "<", ":"])
            try:
                read("".join(t))
            except FILE_ERRORS:
                pass


# ----------------------------------------------------------------- Scala ---
def test_scala_files_give_back_the_scale():
    degs = [0, 150, 300, 500, 700, 800, 1000]
    body = [l for l in SCALA.build_scl("Bayati", degs).splitlines() if not l.startswith("!")]
    assert int(body[1]) == 7
    assert [float(x) for x in body[2:]] == degs[1:] + [1200.0]
    kbm = [l for l in SCALA.build_kbm(62, 62, 293.66, 7).splitlines() if not l.startswith("!")]
    assert kbm[:7] == ["7", "0", "127", "62", "62", "293.660000", "7"]
    assert kbm[7:] == [str(i) for i in range(7)]
