# -*- coding: utf-8 -*-
"""
musicxml.py — sheet-music import/export in MusicXML (V3 BACKBONE, dormant).

MusicXML is the universal interchange format for sheet music — virtually every
notation program (MuseScore, Finale, Sibelius, Dorico) reads and writes it. This
module converts between MusicXML and the add-on's Score model (score.py), so a
piece can come from, or go to, real notation software, and be heard through
either sound engine.

This is part of the version 3.0 backbone. It is NOT exposed to the user yet; it
is built and tested here so the sheet-music pillar of 3.0 can grow steadily. The
focus is a clean, correct core: notes (pitch, octave, duration, voice), rests,
divisions, key/time signatures, and — importantly for Arabic music — microtones
written with the standard <alter> values (0.5 / -0.5 for quarter tones), which
ordinary notation tools increasingly understand.

Pure standard library (xml.etree). No audio, no NVDA. Safe to import anywhere.

Design notes:
  * MusicXML measures notes in "divisions" per quarter note; we map those to the
    Score's ticks_per_quarter.
  * Quarter tones: <alter> carries semitone alteration as a real number. +1 is a
    sharp, -1 a flat, +0.5 a half-sharp (quarter tone up), -0.5 a half-flat
    (quarter tone down). We translate that to/from the Note.cents field.
  * This first cut handles a single part well and several parts adequately. Beams,
    slurs, lyrics, articulations and the like are intentionally out of scope for
    the backbone and can be layered on later.
"""

import xml.etree.ElementTree as ET

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


# step (note letter) -> semitones above C within an octave
_STEP_TO_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SEMITONE_TO_STEP = {0: ("C", 0), 1: ("C", 1), 2: ("D", 0), 3: ("D", 1),
                     4: ("E", 0), 5: ("F", 0), 6: ("F", 1), 7: ("G", 0),
                     8: ("G", 1), 9: ("A", 0), 10: ("A", 1), 11: ("B", 0)}


# ---------------------------------------------------------------------------
# Import: MusicXML -> Score
# ---------------------------------------------------------------------------

class MusicXMLError(Exception):
    pass


def read_musicxml(path_or_text):
    """Parse MusicXML (a path, or a string/bytes of XML) into a Score."""
    if isinstance(path_or_text, (bytes, bytearray)):
        root = ET.fromstring(path_or_text)
    elif isinstance(path_or_text, str) and path_or_text.lstrip()[:1] == "<":
        root = ET.fromstring(path_or_text)
    else:
        tree = ET.parse(path_or_text)
        root = tree.getroot()

    # MusicXML may be wrapped (score-partwise) — find part elements
    parts = root.findall(".//part")
    if not parts:
        raise MusicXMLError("no <part> elements found")

    score = _score.Score()
    # title
    title_el = root.find(".//work/work-title")
    if title_el is not None and title_el.text:
        score.title = title_el.text.strip()

    first_divisions = [None]

    for pi, part in enumerate(parts):
        track = score.new_track(name="Part %d" % (pi + 1))
        divisions = 1
        cur_tick = 0
        for measure in part.findall("measure"):
            # attributes can set divisions, key, time at the start of a measure
            attr = measure.find("attributes")
            if attr is not None:
                d = attr.find("divisions")
                if d is not None and d.text:
                    divisions = int(d.text)
                    if first_divisions[0] is None:
                        first_divisions[0] = divisions
                # time signature
                t = attr.find("time")
                if t is not None:
                    beats = t.find("beats")
                    beat_type = t.find("beat-type")
                    if beats is not None and beat_type is not None:
                        score.time_signatures.append(_score.TimeSignature(
                            cur_tick, int(beats.text), int(beat_type.text)))

            # ticks per division in the Score's resolution
            tpq = score.ticks_per_quarter
            def dur_to_ticks(d_divs):
                return int(round(d_divs / float(divisions) * tpq))

            for note_el in measure.findall("note"):
                dur_el = note_el.find("duration")
                d_divs = int(dur_el.text) if dur_el is not None and dur_el.text else 0
                dur_ticks = dur_to_ticks(d_divs)
                is_chord = note_el.find("chord") is not None
                is_rest = note_el.find("rest") is not None

                if is_rest:
                    if not is_chord:
                        cur_tick += dur_ticks
                    continue

                pitch = note_el.find("pitch")
                if pitch is None:
                    if not is_chord:
                        cur_tick += dur_ticks
                    continue
                step = pitch.find("step").text
                octave = int(pitch.find("octave").text)
                alter_el = pitch.find("alter")
                alter = float(alter_el.text) if alter_el is not None and alter_el.text else 0.0

                # MIDI key from step+octave, plus the integer part of alter;
                # the fractional part (e.g. 0.5) becomes cents for quarter tones.
                base = _STEP_TO_SEMITONE[step]
                whole_alter = int(alter) if alter >= 0 else -int(-alter)
                frac_alter = alter - whole_alter
                midi_key = (octave + 1) * 12 + base + whole_alter
                cents = frac_alter * 100.0

                # chord notes share the previous note's start
                start = cur_tick if not is_chord else cur_tick
                note = _score.Note(midi_key, start, max(1, dur_ticks),
                                   velocity=90, cents=cents)
                track.add(note)
                if not is_chord:
                    cur_tick += dur_ticks
        track.sort()

    if first_divisions[0]:
        # nothing else needed; Score already uses its own ticks
        pass
    if not score.time_signatures:
        score.time_signatures = [_score.TimeSignature(0, 4, 4)]
    return score


# ---------------------------------------------------------------------------
# Export: Score -> MusicXML
# ---------------------------------------------------------------------------

def write_musicxml(score, path=None):
    """Serialize a Score to MusicXML (score-partwise) text. Writes the file if a
    path is given; returns the XML string either way.

    Quarter tones are written via <alter> with half values (0.5 / -0.5), the
    convention notation software uses for microtones."""
    DIVISIONS = score.ticks_per_quarter  # use the Score's own resolution directly

    root = ET.Element("score-partwise", version="3.1")
    work = ET.SubElement(root, "work")
    wt = ET.SubElement(work, "work-title")
    wt.text = score.title or "Maqam Keyboard"

    part_list = ET.SubElement(root, "part-list")
    tracks = score.tracks or [_score.Track(name="Music")]
    for i, tr in enumerate(tracks):
        sp = ET.SubElement(part_list, "score-part", id="P%d" % (i + 1))
        pn = ET.SubElement(sp, "part-name")
        pn.text = tr.name or ("Part %d" % (i + 1))

    # one part per track; we lay all notes into a single long measure per part
    # for the backbone (bar-splitting by time signature can come later).
    ts = score.time_signatures[0] if score.time_signatures else _score.TimeSignature(0, 4, 4)
    for i, tr in enumerate(tracks):
        part = ET.SubElement(root, "part", id="P%d" % (i + 1))
        measure = ET.SubElement(part, "measure", number="1")
        attributes = ET.SubElement(measure, "attributes")
        div_el = ET.SubElement(attributes, "divisions")
        div_el.text = str(DIVISIONS)
        time_el = ET.SubElement(attributes, "time")
        ET.SubElement(time_el, "beats").text = str(ts.numerator)
        ET.SubElement(time_el, "beat-type").text = str(ts.denominator)
        clef = ET.SubElement(attributes, "clef")
        ET.SubElement(clef, "sign").text = "G"
        ET.SubElement(clef, "line").text = "2"

        notes = sorted(tr.notes, key=lambda n: (n.start, n.pitch_midi))
        prev_end = 0
        for n in notes:
            # insert a rest if there is a gap before this note
            if n.start > prev_end:
                gap = n.start - prev_end
                rest_el = ET.SubElement(measure, "note")
                ET.SubElement(rest_el, "rest")
                ET.SubElement(rest_el, "duration").text = str(max(1, gap))
                ET.SubElement(rest_el, "type").text = _duration_type(gap, DIVISIONS)
            _append_pitched_note(measure, n, DIVISIONS)
            prev_end = max(prev_end, n.end)

    xml_bytes = ET.tostring(root, encoding="utf-8")
    # a DOCTYPE makes the file load cleanly in notation programs
    doctype = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
               b'<!DOCTYPE score-partwise PUBLIC '
               b'"-//Recordare//DTD MusicXML 3.1 Partwise//EN" '
               b'"http://www.musicxml.org/dtds/partwise.dtd">\n')
    out = doctype + xml_bytes
    if path is not None:
        with open(path, "wb") as fp:
            fp.write(out)
    return out.decode("utf-8")


def _append_pitched_note(measure, note, divisions):
    ne = ET.SubElement(measure, "note")
    pitch = ET.SubElement(ne, "pitch")
    # split the note's cents into a notated alteration
    pc = note.pitch_midi % 12
    octave = note.pitch_midi // 12 - 1
    step, sharp = _SEMITONE_TO_STEP[pc]
    alter = float(sharp)
    # add quarter-tone alteration from cents (round to nearest 0.5)
    if abs(note.cents) >= 25:
        alter += 0.5 if note.cents > 0 else -0.5
    ET.SubElement(pitch, "step").text = step
    if abs(alter) > 1e-6:
        ET.SubElement(pitch, "alter").text = ("%g" % alter)
    ET.SubElement(pitch, "octave").text = str(octave)
    ET.SubElement(ne, "duration").text = str(max(1, note.duration))
    ET.SubElement(ne, "type").text = _duration_type(note.duration, divisions)


def _duration_type(ticks, divisions):
    """Map a tick length to the nearest MusicXML note-type word. Approximate —
    enough for the file to open and play; precise notation is a later concern."""
    quarter = divisions
    ratios = [
        (4 * quarter, "whole"),
        (2 * quarter, "half"),
        (quarter, "quarter"),
        (quarter / 2.0, "eighth"),
        (quarter / 4.0, "16th"),
        (quarter / 8.0, "32nd"),
    ]
    best = "quarter"
    best_diff = None
    for dur, name in ratios:
        diff = abs(ticks - dur)
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best = name
    return best
