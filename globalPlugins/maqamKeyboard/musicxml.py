# -*- coding: utf-8 -*-
"""
musicxml.py — sheet-music import/export in MusicXML.

MusicXML is the interchange format for sheet music — virtually every notation
program (MuseScore, Finale, Sibelius, Dorico) reads and writes it. This module
converts between MusicXML and the add-on's Score model (score.py).

Pure standard library (xml.etree). No audio, no NVDA. Safe to import anywhere.

Design notes:
  * MusicXML measures notes in "divisions" per quarter note; we map those to the
    Score's ticks_per_quarter.
  * Quarter tones: <alter> carries semitone alteration as a real number: +0.5 is
    a half-sharp, -0.5 a half-flat. We translate that to/from Note.cents. Finer
    offsets are written as decimals of <alter>, and the <accidental> sign shows
    the nearest quarter tone.
  * Read: several parts and voices (<backup>, <forward>), chords, ties, tempo and
    metre changes, transposing instruments, percussion. Repeats are not unfolded;
    grace notes, lyrics and articulations are passed over.
  * Written: bars with ties over the bar line, chords and voices.
"""

import math
import xml.etree.ElementTree as ET

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


# step (note letter) -> semitones above C within an octave
_STEP_TO_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


# ---------------------------------------------------------------------------
# Import: MusicXML -> Score
# ---------------------------------------------------------------------------

class MusicXMLError(Exception):
    pass


def _number(el, path, default=None):
    """The number in a child element, or default if it is absent or not one."""
    try:
        value = float(el.findtext(path))
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) and abs(value) < 1e9 else default


def _parse_root(path_or_text):
    try:
        if isinstance(path_or_text, (bytes, bytearray)):
            root = ET.fromstring(bytes(path_or_text))
        elif isinstance(path_or_text, str) and (
                path_or_text.lstrip(u"\ufeff \t\r\n")[:1] == "<"):
            root = ET.fromstring(path_or_text.lstrip(u"\ufeff \t\r\n"))
        else:
            root = ET.parse(path_or_text).getroot()
    except (ET.ParseError, ValueError, LookupError) as e:
        raise MusicXMLError("not readable as XML: %s" % e)
    for el in root.iter():              # some programs add a namespace
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _parts(root):
    """[(part id, [measure elements])] for both layouts of the format."""
    if root.tag == "score-timewise":
        order, found = [], {}
        for measure in root.findall("measure"):
            for part in measure.findall("part"):
                pid = part.get("id", "")
                if pid not in found:
                    order.append(pid)
                    found[pid] = []
                found[pid].append(part)
        return [(pid, found[pid]) for pid in order]
    return [(p.get("id", ""), p.findall("measure")) for p in root.findall("part")]


def read_musicxml(path_or_text):
    """Parse MusicXML (a path, or a string/bytes of XML) into a Score. Raises
    MusicXMLError when the text is not MusicXML."""
    root = _parse_root(path_or_text)
    parts = _parts(root)
    if not parts:
        raise MusicXMLError("no <part> elements found")

    score = _score.Score()
    score.time_signatures = []
    score.title = (root.findtext("work/work-title")
                   or root.findtext("movement-title") or "").strip()

    declared = {}
    for sp in root.findall("part-list/score-part"):
        declared[sp.get("id", "")] = sp

    tempos = {}
    signatures = {}
    for pi, (pid, measures) in enumerate(parts):
        sp = declared.get(pid)
        name = ((sp.findtext("part-name") if sp is not None else "") or "").strip()
        track = score.new_track(name=name or "Part %d" % (pi + 1))
        drum_keys = {}
        if sp is not None:
            for mi in sp.findall("midi-instrument"):
                key = _number(mi, "midi-unpitched")
                if key is not None:     # counted from 1 in the format
                    drum_keys[mi.get("id", "")] = max(0, min(127, int(key) - 1))
            mi = sp.find("midi-instrument")
            if mi is not None:
                track.program = max(0, min(127, int(_number(mi, "midi-program", 1)) - 1))
                track.pan = max(-1.0, min(1.0, _number(mi, "pan", 0.0) / 90.0))
                if _number(mi, "midi-channel") == 10:
                    track.channel, track.is_percussion = 9, True
        _read_part(score, track, measures, drum_keys, tempos, signatures)
        track.sort()

    score.time_signatures = [_score.TimeSignature(t, n, d)
                             for t, (n, d) in sorted(signatures.items())]
    if not score.time_signatures:
        score.time_signatures = [_score.TimeSignature(0, 4, 4)]
    score.tempos = [_score.TempoEvent(t, b) for t, b in sorted(tempos.items())]
    if not score.tempos or score.tempos[0].tick > 0:
        score.tempos.insert(0, _score.TempoEvent(0, 120.0))
    return score


_BEAT_UNITS = {"whole": 4.0, "half": 2.0, "quarter": 1.0, "eighth": 0.5, "16th": 0.25}


def _read_part(score, track, measures, drum_keys, tempos, signatures):
    tpq = score.ticks_per_quarter
    divisions = 1.0
    transpose = 0.0
    bar_start = 0           # in ticks; positions inside a bar are kept exact
    tied = {}               # pitch -> Note waiting for its continuation

    for measure in measures:
        cur = furthest = 0.0            # quarter notes from the start of the bar
        chord_at = 0.0

        def tick(at):
            return bar_start + int(round(at * tpq))

        for el in measure:
            if el.tag == "attributes":
                d = _number(el, "divisions")
                if d and d > 0:
                    divisions = d
                t = el.find("time")
                if t is not None:
                    num, den = _metre(t)
                    if num:
                        signatures.setdefault(tick(cur), (num, den))
                tr = el.find("transpose")
                if tr is not None:
                    transpose = (_number(tr, "chromatic", 0.0)
                                 + 12 * _number(tr, "octave-change", 0.0))
            elif el.tag == "backup":
                cur = max(0.0, cur - max(0.0, _number(el, "duration", 0.0)) / divisions)
            elif el.tag == "forward":
                cur += max(0.0, _number(el, "duration", 0.0)) / divisions
            elif el.tag in ("direction", "sound"):
                bpm = _tempo(el)
                if bpm:
                    tempos.setdefault(tick(cur), bpm)
            elif el.tag == "note":
                if el.find("grace") is not None:
                    continue
                length = max(0.0, _number(el, "duration", 0.0)) / divisions
                if el.find("chord") is not None:
                    at = chord_at           # sounds with the note before it
                else:
                    at = chord_at = cur
                    cur += length
                _read_note(track, el, tick(at), tick(at + length), transpose,
                           drum_keys, tied)
            furthest = max(furthest, cur)
        bar_start += int(round(furthest * tpq))


def _metre(time_el):
    try:
        beats = sum(int(x) for x in time_el.findtext("beats", "").split("+"))
        den = int(time_el.findtext("beat-type", ""))
    except ValueError:
        return 0, 0
    return (beats, den) if 0 < beats < 256 and 0 < den <= 128 else (0, 0)


def _tempo(el):
    sound = el if el.tag == "sound" else el.find("sound")
    try:
        bpm = float(sound.get("tempo")) if sound is not None else 0.0
    except (TypeError, ValueError):
        bpm = 0.0
    if not bpm:
        mark = el.find("direction-type/metronome")
        if mark is not None:
            unit = _BEAT_UNITS.get(mark.findtext("beat-unit", ""), 0)
            if mark.find("beat-unit-dot") is not None:
                unit *= 1.5
            bpm = unit * _number(mark, "per-minute", 0.0)
    return bpm if 1.0 <= bpm <= 10000.0 else 0.0


def _read_note(track, el, start, end, transpose, drum_keys, tied):
    pitch = el.find("pitch")
    unpitched = el.find("unpitched")
    if pitch is not None:
        step = (pitch.findtext("step") or "").strip().upper()
        octave = _number(pitch, "octave")
        if step not in _STEP_TO_SEMITONE or octave is None:
            return
        alter = _number(pitch, "alter", 0.0)
        semis = (int(octave) + 1) * 12 + _STEP_TO_SEMITONE[step]
        # The whole semitones of <alter> go to the key and the rest to cents, so
        # E with -0.5 stays "E, 50 cents down".
        whole = int(alter)
        shift = int(math.floor(transpose))
        key = semis + whole + shift
        cents = (alter - whole + transpose - shift) * 100.0
    elif unpitched is not None:
        inst = el.find("instrument")
        key = drum_keys.get(inst.get("id", "") if inst is not None else "", 38)
        cents = 0.0
        track.channel, track.is_percussion = 9, True
    else:
        return                              # a rest
    if not 0 <= key <= 127:
        return
    try:
        velocity = int(round(float(el.get("dynamics", 100.0)) * 0.9))
    except ValueError:
        velocity = 90
    ties = [t.get("type") for t in el.findall("tie")]
    slot = (key, round(cents, 2))
    note = tied.pop(slot, None) if "stop" in ties else None
    if note is not None and note.end == start:
        note.duration = max(1, end - note.start)
    else:
        note = _score.Note(key, start, max(1, end - start),
                           max(1, min(127, velocity)), cents, track.channel)
        track.add(note)
    if "start" in ties:
        tied[slot] = note


# ---------------------------------------------------------------------------
# Export: Score -> MusicXML
# ---------------------------------------------------------------------------

_ACCIDENTAL = {0.5: "quarter-sharp", -0.5: "quarter-flat", 1: "sharp"}
_MAX_BARS = 20000


def _bars(score, length):
    """[(start, end, numerator, denominator)] covering length ticks. A change of
    metre inside a bar ends that bar early."""
    tpq = score.ticks_per_quarter
    changes = sorted(score.time_signatures or [], key=lambda t: t.tick)
    changes = [t for t in changes if t.numerator > 0 and t.denominator > 0]
    num, den = 4, 4
    bars = []
    at = 0
    while at < max(1, length):
        while changes and changes[0].tick <= at:
            num, den = changes[0].numerator, changes[0].denominator
            changes.pop(0)
        end = at + max(1, int(round(tpq * 4.0 * num / den)))
        if changes and changes[0].tick < end:
            end = changes[0].tick
        if len(bars) >= _MAX_BARS:
            end = max(end, length)
        bars.append((at, end, num, den))
        at = end
    return bars


def write_musicxml(score, path=None):
    """Serialize a Score to MusicXML (score-partwise) text. Writes the file if a
    path is given; returns the XML string either way."""
    root = ET.Element("score-partwise", version="3.1")
    ET.SubElement(ET.SubElement(root, "work"), "work-title").text = (
        _clean(score.title) or "Maqam Keyboard")

    part_list = ET.SubElement(root, "part-list")
    tracks = score.tracks or [_score.Track(name="Music")]
    for i, tr in enumerate(tracks):
        pid = "P%d" % (i + 1)
        sp = ET.SubElement(part_list, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = _clean(tr.name) or "Part %d" % (i + 1)
        inst = ET.SubElement(sp, "score-instrument", id=pid + "-I1")
        ET.SubElement(inst, "instrument-name").text = _clean(tr.name) or "Part %d" % (i + 1)
        midi = ET.SubElement(sp, "midi-instrument", id=pid + "-I1")
        ET.SubElement(midi, "midi-channel").text = str(
            10 if tr.is_percussion else (tr.channel & 15) + 1)
        ET.SubElement(midi, "midi-program").text = str((tr.program & 127) + 1)
        if abs(tr.pan) > 0.005:
            ET.SubElement(midi, "pan").text = "%g" % round(tr.pan * 90, 2)

    bars = _bars(score, score.length_ticks())
    for i, tr in enumerate(tracks):
        part = ET.SubElement(root, "part", id="P%d" % (i + 1))
        _write_part(part, score, tr, bars, tempos=score.tempos if i == 0 else [])

    xml_bytes = ET.tostring(root, encoding="utf-8")
    if xml_bytes.startswith(b"<?xml"):
        xml_bytes = xml_bytes.split(b"\n", 1)[1]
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


def _clean(text):
    """Drop the control characters XML cannot hold."""
    return "".join(c for c in (text or "") if c >= " " or c in "\t\n")


def _write_part(part, score, track, bars, tempos):
    tpq = score.ticks_per_quarter
    voices = _score.split_voices(track.notes)
    # cut every chord at the bar lines: per bar, per voice, its pieces in order
    pieces = [{} for _ in bars]
    starts = [b[0] for b in bars]
    for vi, voice in enumerate(voices):
        bi = 0
        for start, dur, notes in voice:
            end = start + dur
            while bi + 1 < len(bars) and starts[bi + 1] <= start:
                bi += 1
            k, at = bi, start
            while at < end and k < len(bars):
                stop = min(end, bars[k][1]) if k + 1 < len(bars) else end
                pieces[k].setdefault(vi, []).append(
                    (at, stop, notes, at > start, stop < end))
                at, k = stop, k + 1

    tempos = sorted(tempos, key=lambda e: e.tick)
    metre = None
    for bi, (start, end, num, den) in enumerate(bars):
        measure = ET.SubElement(part, "measure", number=str(bi + 1))
        if bi == 0 or (num, den) != metre:
            attributes = ET.SubElement(measure, "attributes")
            if bi == 0:
                ET.SubElement(attributes, "divisions").text = str(tpq)
            time_el = ET.SubElement(attributes, "time")
            ET.SubElement(time_el, "beats").text = str(num)
            ET.SubElement(time_el, "beat-type").text = str(den)
            if bi == 0:
                clef = ET.SubElement(attributes, "clef")
                if track.is_percussion:
                    ET.SubElement(clef, "sign").text = "percussion"
                else:
                    ET.SubElement(clef, "sign").text = "G"
                    ET.SubElement(clef, "line").text = "2"
            metre = (num, den)
        while tempos and (tempos[0].tick < end or bi == len(bars) - 1):
            te = tempos.pop(0)
            _write_tempo(measure, te, max(0, te.tick - start))
        at = start
        for vi in range(max(1, len(voices))):
            here = pieces[bi].get(vi, [])
            if vi and not here:
                continue
            if vi and at > start:
                ET.SubElement(ET.SubElement(measure, "backup"), "duration").text = str(at - start)
                at = start
            for p_start, p_end, notes, tie_in, tie_out in here:
                if p_start > at:
                    _write_rest(measure, p_start - at, vi, tpq)
                for ni, n in enumerate(notes):
                    _append_pitched_note(measure, n, p_end - p_start, tpq, vi,
                                         ni > 0, tie_in, tie_out)
                at = p_end
            if at < end:
                _write_rest(measure, end - at, vi, tpq)
                at = end


def _write_tempo(measure, tempo, offset):
    direction = ET.SubElement(measure, "direction", placement="above")
    mark = ET.SubElement(ET.SubElement(direction, "direction-type"), "metronome")
    ET.SubElement(mark, "beat-unit").text = "quarter"
    ET.SubElement(mark, "per-minute").text = "%g" % round(tempo.bpm, 3)
    if offset:
        # <forward> and <backup> put the change on its exact beat
        i = len(measure) - 1
        fwd, back = ET.Element("forward"), ET.Element("backup")
        ET.SubElement(fwd, "duration").text = ET.SubElement(back, "duration").text = str(offset)
        measure.insert(i, fwd)
        measure.append(back)
    ET.SubElement(direction, "sound", tempo="%s" % round(tempo.bpm, 6))


def _write_rest(measure, ticks, voice, divisions):
    ne = ET.SubElement(measure, "note")
    ET.SubElement(ne, "rest")
    ET.SubElement(ne, "duration").text = str(ticks)
    ET.SubElement(ne, "voice").text = str(voice + 1)
    _write_type(ne, ticks, divisions)


def _append_pitched_note(measure, note, ticks, divisions, voice, chord, tie_in, tie_out):
    ne = ET.SubElement(measure, "note")
    if note.velocity != 90:                     # percent of a forte of 90
        ne.set("dynamics", "%.2f" % (note.velocity / 0.9))
    if chord:
        ET.SubElement(ne, "chord")
    pitch = ET.SubElement(ne, "pitch")
    step, alter, octave, rest = _score.spell_pitch(note.pitch_midi, note.cents)
    exact = round(alter + rest / 100.0, 4)
    ET.SubElement(pitch, "step").text = step
    if abs(exact) > 1e-6:
        ET.SubElement(pitch, "alter").text = "%g" % exact
    ET.SubElement(pitch, "octave").text = str(octave)
    ET.SubElement(ne, "duration").text = str(ticks)
    if tie_in:
        ET.SubElement(ne, "tie", type="stop")
    if tie_out:
        ET.SubElement(ne, "tie", type="start")
    ET.SubElement(ne, "voice").text = str(voice + 1)
    _write_type(ne, ticks, divisions)
    if alter in _ACCIDENTAL:
        ET.SubElement(ne, "accidental").text = _ACCIDENTAL[alter]
    if tie_in or tie_out:
        notations = ET.SubElement(ne, "notations")
        if tie_in:
            ET.SubElement(notations, "tied", type="stop")
        if tie_out:
            ET.SubElement(notations, "tied", type="start")


_TYPES = [(4.0, "whole"), (2.0, "half"), (1.0, "quarter"), (0.5, "eighth"),
          (0.25, "16th"), (0.125, "32nd"), (0.0625, "64th")]


def _write_type(ne, ticks, divisions):
    """The printed note shape nearest to a length: <duration> is what counts, the
    shape is approximate where a length has no single symbol."""
    quarters = ticks / float(divisions)
    name, dots = min(((n, d) for _q, n in _TYPES for d in (0, 1)),
                     key=lambda nd: abs(dict((n, q) for q, n in _TYPES)[nd[0]]
                                        * (1.5 if nd[1] else 1.0) - quarters))
    ET.SubElement(ne, "type").text = name
    if dots:
        ET.SubElement(ne, "dot")
