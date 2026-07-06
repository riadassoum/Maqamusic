# -*- coding: utf-8 -*-
"""
abc.py — ABC notation import/export (V3 BACKBONE, dormant).

ABC is a compact, text-based music notation widely used for folk and traditional
music — including a lot of Middle-Eastern and modal repertoire — and it is fully
plain text, which makes it exceptionally friendly to screen readers. A whole tune
can be read, written, and edited as ordinary text. That makes ABC a natural fit
for an accessible music tool, alongside the graphical-notation interchange of
MusicXML.

This module converts between ABC and the Score model (score.py). It is part of
the version 3.0 backbone and is NOT exposed to the user yet.

Scope for the backbone: a single voice, the header fields that matter (X, T, M,
L, K, Q), note letters with octave marks, accidentals, and durations. Quarter
tones use the common ABC microtone convention of a half-sharp/half-flat marked
with a leading "^/" (up) or "_/" (down), which several ABC tools accept; on
import we read those back into cents.

Pure standard library. No audio, no NVDA.
"""

import re

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


_LETTER_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SEMI_LETTER = {0: ("C", 0), 1: ("C", 1), 2: ("D", 0), 3: ("D", 1),
                4: ("E", 0), 5: ("F", 0), 6: ("F", 1), 7: ("G", 0),
                8: ("G", 1), 9: ("A", 0), 10: ("A", 1), 11: ("B", 0)}


# ---------------------------------------------------------------------------
# Export: Score -> ABC
# ---------------------------------------------------------------------------

def write_abc(score, path=None):
    """Serialize the first track of a Score to ABC text. (ABC is single-voice by
    nature; multi-track export would write one tune per voice — a later step.)"""
    lines = []
    lines.append("X:1")
    lines.append("T:%s" % (score.title or "Maqam Keyboard"))
    ts = score.time_signatures[0] if score.time_signatures else _score.TimeSignature(0, 4, 4)
    lines.append("M:%d/%d" % (ts.numerator, ts.denominator))
    # default note length: an eighth note is the usual ABC unit
    lines.append("L:1/8")
    bpm = int(round(score.tempo_at(0)))
    lines.append("Q:1/4=%d" % bpm)
    lines.append("K:C")  # key signature; maqam pieces are written in C with accidentals

    track = score.tracks[0] if score.tracks else _score.Track()
    tpq = score.ticks_per_quarter
    eighth = tpq / 2.0

    body = []
    prev_end = 0
    for n in sorted(track.notes, key=lambda x: x.start):
        # rest for any gap
        if n.start > prev_end:
            gap_units = max(1, int(round((n.start - prev_end) / eighth)))
            body.append("z%s" % (gap_units if gap_units != 1 else ""))
        body.append(_note_to_abc(n, eighth))
        prev_end = max(prev_end, n.end)

    # group the note tokens into bars of the meter for readability
    lines.append(" ".join(body) + " |")
    text = "\n".join(lines) + "\n"
    if path is not None:
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(text)
    return text


def _note_to_abc(note, eighth_ticks):
    pc = note.pitch_midi % 12
    octave = note.pitch_midi // 12 - 1
    letter, sharp = _SEMI_LETTER[pc]

    prefix = ""
    if sharp:
        prefix = "^"
    # quarter-tone marks
    if abs(note.cents) >= 25:
        prefix = "^/" if note.cents > 0 else "_/"
    elif sharp:
        prefix = "^"

    # ABC octave conventions: C, = C3; C = C4; c = C5; c' = C6
    if octave <= 3:
        token = letter + ("," * (4 - octave))
    elif octave == 4:
        token = letter
    else:
        token = letter.lower() + ("'" * (octave - 5))

    # duration in eighth-note units
    units = note.duration / float(eighth_ticks)
    dur = ""
    if abs(units - 1.0) > 0.01:
        if units >= 1:
            dur = str(int(round(units)))
        else:
            dur = "/%d" % int(round(1.0 / units))
    return prefix + token + dur


# ---------------------------------------------------------------------------
# Import: ABC -> Score
# ---------------------------------------------------------------------------

_NOTE_RE = re.compile(r"(\^/|_/|\^|_|=)?([A-Ga-g])([,']*)(\d*)(/\d+)?")


def read_abc(text):
    """Parse a single-tune ABC string into a Score. Reads the header fields and
    the note line; ignores decorations it doesn't model yet."""
    score = _score.Score()
    unit = 0.5  # default L:1/8 means each unit is half a quarter note
    meter = (4, 4)
    bpm = 120.0
    title = ""
    body_lines = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("%"):
            continue
        m = re.match(r"^([A-Za-z]):\s*(.*)$", line)
        if m and len(m.group(1)) == 1 and m.group(1).isupper():
            field, val = m.group(1), m.group(2).strip()
            if field == "T":
                title = val
            elif field == "M":
                mm = re.match(r"(\d+)\s*/\s*(\d+)", val)
                if mm:
                    meter = (int(mm.group(1)), int(mm.group(2)))
            elif field == "L":
                lm = re.match(r"(\d+)\s*/\s*(\d+)", val)
                if lm:
                    unit = int(lm.group(1)) / float(lm.group(2)) * 4.0  # in quarter notes
            elif field == "Q":
                qm = re.search(r"=\s*(\d+)", val)
                if qm:
                    bpm = float(qm.group(1))
            # other header fields (X, K, etc.) are noted but not needed here
            continue
        body_lines.append(line)

    score.title = title
    score.set_tempo(bpm)
    score.time_signatures = [_score.TimeSignature(0, meter[0], meter[1])]
    track = score.new_track(name="ABC")
    tpq = score.ticks_per_quarter

    cur_tick = 0
    body = " ".join(body_lines)
    i = 0
    while i < len(body):
        ch = body[i]
        if ch in "|: \t][":
            i += 1
            continue
        if ch == "z" or ch == "Z":  # rest
            j = i + 1
            num = ""
            while j < len(body) and body[j].isdigit():
                num += body[j]; j += 1
            mult = int(num) if num else 1
            cur_tick += int(round(unit * tpq * mult))
            i = j
            continue
        m = _NOTE_RE.match(body, i)
        if not m:
            i += 1
            continue
        accidental, letter, octmark, num, frac = m.groups()
        base = _LETTER_SEMI[letter.upper()]
        octave = 4
        if letter.islower():
            octave = 5
        octave += octmark.count("'") - octmark.count(",")
        cents = 0.0
        alter = 0
        if accidental == "^":
            alter = 1
        elif accidental == "_":
            alter = -1
        elif accidental == "^/":
            cents = 50.0
        elif accidental == "_/":
            cents = -50.0
        midi_key = (octave + 1) * 12 + base + alter
        # duration
        mult = int(num) if num else 1
        if frac:
            denom = int(frac[1:])
            dur_q = unit * mult / denom
        else:
            dur_q = unit * mult
        dur_ticks = max(1, int(round(dur_q * tpq)))
        track.add(_score.Note(midi_key, cur_tick, dur_ticks, velocity=90, cents=cents))
        cur_tick += dur_ticks
        i = m.end()

    track.sort()
    return score
