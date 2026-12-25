# -*- coding: utf-8 -*-
"""
abcnotation.py — ABC notation import/export.

ABC is a compact, text-based music notation widely used for folk and traditional
music. It is plain text, so a whole tune can be read, written and edited with a
screen reader. This module converts between ABC and the Score model (score.py).

Quarter tones use the ABC microtone marks "^/" (half-sharp) and "_/" (half-flat),
which abcMIDI and abc2svg accept. Anything finer than a quarter tone is rounded.

Read: headers and inline fields, key signatures, accidentals that last to the bar
line, chords, tuplets, broken rhythm, ties, several voices, tempo and metre
changes. Repeats are not unfolded; grace notes, decorations, chord symbols and
lyrics are passed over. Of a file with several tunes the first is read.

Pure standard library. No audio, no NVDA.
"""

from fractions import Fraction
import re

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


_LETTER_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


# ---------------------------------------------------------------------------
# Export: Score -> ABC
# ---------------------------------------------------------------------------

def write_abc(score, path=None):
    """Serialize a Score to ABC text. A track is a voice; notes that overlap in one
    track take a voice each. Percussion is left out: ABC has no drum notation that
    other programs agree on."""
    tpq = score.ticks_per_quarter
    lines = ["X:1", "T:%s" % (" ".join((score.title or "").split()) or "Maqam Keyboard")]
    metres = sorted(score.time_signatures or [_score.TimeSignature(0, 4, 4)],
                    key=lambda t: t.tick)
    lines.append("M:%d/%d" % (metres[0].numerator, metres[0].denominator))
    lines.append("L:1/8")
    lines.append("Q:1/4=%s" % _bpm_text(score.tempo_at(0)))

    voices = []
    for tr in score.tracks:
        if tr.is_percussion or tr.channel == 9:
            continue
        for v in _score.split_voices(tr.notes):
            voices.append((tr.name, v))
    if len(voices) > 1:
        for i, (name, _v) in enumerate(voices):
            clean = " ".join((name or "").replace('"', "'").split())
            lines.append('V:%d%s' % (i + 1, ' name="%s"' % clean if clean else ""))
    lines.append("K:C")  # maqam pieces are written in C with accidentals

    tempos = [(t.tick, t.bpm) for t in sorted(score.tempos, key=lambda e: e.tick) if t.tick > 0]
    for i, (_name, voice) in enumerate(voices):
        if len(voices) > 1:
            lines.append("V:%d" % (i + 1))
        lines.extend(_voice_lines(voice, metres, tempos if i == 0 else [], tpq))
    text = "\n".join(lines) + "\n"
    if path is not None:
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(text)
    return text


def _bpm_text(bpm):
    return ("%.3f" % bpm).rstrip("0").rstrip(".")


def _voice_lines(voice, metres, tempos, tpq):
    """The bars of one voice, four to a line. Notes are cut at bar lines and tied."""
    out, bar, bars = [], [], []
    marks = {}                  # what the accidentals of this bar have set
    num, den = metres[0].numerator, metres[0].denominator
    changes = [m for m in metres[1:]]
    tempos = list(tempos)
    bar_start = 0
    at = 0

    def bar_end():
        end = bar_start + max(1, int(round(tpq * 4.0 * num / max(1, den))))
        if changes and bar_start < changes[0].tick < end:
            end = changes[0].tick
        return end

    def close_bar():
        bars.append(" ".join(bar) + " |")
        del bar[:]
        marks.clear()

    # (start, end, notes) with the silences filled in
    events = []
    for start, dur, notes in voice:
        if start > at:
            events.append((at, start, None))
        events.append((start, start + dur, notes))
        at = start + dur
    for start, end, notes in events:
        pos = start
        while pos < end:
            while changes and changes[0].tick <= pos:
                m = changes.pop(0)
                num, den = max(1, m.numerator), max(1, m.denominator)
                bar.append("[M:%d/%d]" % (num, den))
            limit = bar_end()
            stop = min(end, limit)
            while tempos and tempos[0][0] <= pos:
                bar.append("[Q:1/4=%s]" % _bpm_text(tempos.pop(0)[1]))
            if tempos:                  # a change inside a note splits it with a tie
                stop = min(stop, tempos[0][0])
            length = _length_text(Fraction(2 * (stop - pos), tpq))
            if notes is None:
                bar.append("z" + length)
            else:
                tokens = [_pitch_text(n, marks) for n in notes]
                body = tokens[0] if len(tokens) == 1 else "[%s]" % "".join(tokens)
                bar.append(body + length + ("-" if stop < end else ""))
            pos = stop
            if stop == limit:
                close_bar()
                bar_start = limit
    if bar or not bars:
        close_bar()
    for i in range(0, len(bars), 4):
        out.append(" ".join(bars[i:i + 4]))
    return out


def _length_text(units):
    """A length in eighths as ABC writes it: "", "2", "/2", "3/2"."""
    if units == 1:
        return ""
    if units.denominator == 1:
        return str(units.numerator)
    return "%s/%d" % (units.numerator if units.numerator != 1 else "", units.denominator)


_MARKS = {0: "=", 0.5: "^/", 1: "^", -0.5: "_/"}


def _pitch_text(note, marks):
    letter, alter, octave, _rest = _score.spell_pitch(note.pitch_midi, note.cents)
    # An accidental stays in force until the bar line, so it is written only when
    # it changes, and a natural is written to cancel it.
    prefix = ""
    if marks.get((letter, octave), 0) != alter:
        prefix = _MARKS[alter]
        marks[(letter, octave)] = alter
    # C, = C3; C = C4; c = C5; c' = C6
    if octave <= 4:
        return prefix + letter + "," * (4 - octave)
    return prefix + letter.lower() + "'" * (octave - 5)


# ---------------------------------------------------------------------------
# Import: ABC -> Score
# ---------------------------------------------------------------------------

_LEN = r"(\d{0,6})(/\d{1,6}|/+)?"
_PITCH = r"(\^\^|__|\^/|_/|\^|_|=)?([A-Ga-g])([,']{0,9})"
_NOTE_RE = re.compile(_PITCH + _LEN)
_REST_RE = re.compile(r"([zxZX])" + _LEN)
_TUPLET_RE = re.compile(r"\((\d)(?::(\d?))?(?::(\d?))?")
_FIELD_RE = re.compile(r"^([A-Za-z+]):\s*(.*)$")
_INLINE_RE = re.compile(r"\[([A-Za-z]):([^\]]*)\]")
_ALTER = {"^": 1, "^^": 2, "_": -1, "__": -2, "^/": 0.5, "_/": -0.5, "=": 0}

_SHARPS = "FCGDAEB"
_MAJOR_FIFTHS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F": -1}
_MODES = {"": 0, "maj": 0, "ion": 0, "mix": -1, "dor": -2, "m": -3, "min": -3,
          "aeo": -3, "phr": -4, "loc": -5, "lyd": 1}


def _key_signature(text):
    """{letter: alteration} for a K: field, explicit accidentals included."""
    text = text.strip()
    sig = {}
    m = re.match(r"([A-G])([#b]?)\s*([A-Za-z]*)", text)
    if m and not text.lower().startswith("none"):
        mode = m.group(3).lower()
        mode = mode if mode in ("", "m") else mode[:3]
        fifths = _MAJOR_FIFTHS[m.group(1)] + {"#": 7, "b": -7, "": 0}[m.group(2)]
        fifths += _MODES.get(mode, 0)
        for i in range(min(7, abs(fifths))):
            if fifths > 0:
                sig[_SHARPS[i]] = 1
            else:
                sig[_SHARPS[6 - i]] = -1
    for acc, letter in re.findall(r"(?:^|\s)(\^\^|__|\^/|_/|\^|_|=)([A-Ga-g])\b", text):
        sig[letter.upper()] = _ALTER[acc]
    return sig


def _length(num, frac):
    mult = Fraction(int(num) if num else 1)
    if frac:
        if frac.strip("/"):
            mult /= int(frac[1:]) or 1
        else:
            mult /= 2 ** len(frac)
    return mult


class _Voice(object):
    def __init__(self, track, unit, key):
        self.track = track
        self.at = Fraction(0)       # position in quarter notes, kept exact
        self.unit = unit
        self.key = key
        self.marks = {}
        self.tuplet = (0, Fraction(1))
        self.last = None            # (start, [notes]) for ties and broken rhythm
        self.tied = {}              # pitch -> Note
        self.broken = Fraction(1)


def read_abc(text):
    """Parse the first tune of an ABC text into a Score."""
    score = _score.Score()
    score.tempos, score.time_signatures = [], []
    tpq = score.ticks_per_quarter
    state = {"unit": None, "metre": (4, 4), "key": {}}
    voices = {}
    names = {}
    current = [None]
    in_body = False
    signatures, tempos = {}, {}

    def tick(at):
        return int(round(at * tpq))

    def unit():
        if state["unit"] is not None:
            return state["unit"]
        n, d = state["metre"]       # ABC's rule when L: is absent
        return Fraction(1, 4) if Fraction(n, d) < Fraction(3, 4) else Fraction(1, 2)

    def voice(vid=None):
        if vid is None:
            if current[0] is not None:
                return current[0]
            vid = "1"
        if vid not in voices:
            track = score.new_track(name=names.get(vid) or (
                "ABC" if not voices else "Voice %s" % vid))
            voices[vid] = _Voice(track, None, None)
        current[0] = voices[vid]
        return current[0]

    def field(name, val):
        val = val.split("%", 1)[0].strip()
        if name == "T":
            score.title = score.title or val
        elif name == "M":
            m = re.match(r"(\d{1,3}(?:\+\d{1,3})*)\s*/\s*(\d{1,3})", val)
            metre = None
            if val.startswith("C|"):
                metre = (2, 2)
            elif val.startswith("C"):
                metre = (4, 4)
            elif m and int(m.group(2)):
                metre = (sum(int(x) for x in m.group(1).split("+")), int(m.group(2)))
            if metre and 0 < metre[0] < 256:
                state["metre"] = metre
                signatures[tick(current[0].at) if in_body and current[0] else 0] = metre
        elif name == "L":
            m = re.match(r"(\d{1,4})(?:\s*/\s*(\d{1,4}))?", val)
            if m and int(m.group(1)) and int(m.group(2) or 1):
                state["unit"] = Fraction(int(m.group(1)), int(m.group(2) or 1)) * 4
        elif name == "Q":
            bpm = _tempo(val, unit())
            if bpm:
                tempos[tick(current[0].at) if in_body and current[0] else 0] = bpm
        elif name == "K":
            sig = _key_signature(val)
            if in_body and current[0]:
                current[0].key = sig
                current[0].marks = {}
            else:
                state["key"] = sig
        elif name == "V":
            m = re.match(r"(\S+)", val)
            if m:
                label = re.search(r'(?:name|nm)\s*=\s*"([^"]*)"', val)
                if label:
                    names[m.group(1)] = label.group(1)
                    if m.group(1) in voices:
                        voices[m.group(1)].track.name = label.group(1)
                if in_body:
                    voice(m.group(1))

    for raw in text.lstrip(u"\ufeff").splitlines():
        line = raw.strip()
        if not line:
            if in_body:
                break                   # an empty line ends the tune
            continue
        if line.startswith("%"):
            continue
        m = _FIELD_RE.match(line)
        if m and not line.startswith("|"):
            name = m.group(1)
            if name == "X" and in_body:
                break                   # the next tune
            if name.isupper():
                field(name, m.group(2))
                if name == "K":
                    in_body = True
            continue                    # lower case: lyrics and comments (w: s: r:)
        in_body = True
        _read_line(line, voice, field, state, unit, tick)

    if not voices:
        voice()
    score.time_signatures = [_score.TimeSignature(t, n, d)
                             for t, (n, d) in sorted(signatures.items())]
    if not score.time_signatures or score.time_signatures[0].tick > 0:
        score.time_signatures.insert(0, _score.TimeSignature(0, 4, 4))
    score.tempos = [_score.TempoEvent(t, b) for t, b in sorted(tempos.items())]
    if not score.tempos or score.tempos[0].tick > 0:
        score.tempos.insert(0, _score.TempoEvent(0, 120.0))
    for tr in score.tracks:
        tr.sort()
    return score


def _tempo(val, unit):
    m = re.search(r"(?:(\d{1,3})\s*/\s*(\d{1,3})(?:\s+\d+/\d+)*\s*=\s*)?(\d{1,4}(?:\.\d+)?)\s*(?:\"|$)", val)
    if not m:
        return 0.0
    beat = unit if "=" in val else Fraction(1)      # "C=100": beats of the unit note
    if m.group(1):
        if not int(m.group(1)) or not int(m.group(2)):
            return 0.0
        beat = Fraction(int(m.group(1)), int(m.group(2))) * 4
    bpm = float(m.group(3)) * float(beat)
    return bpm if 1.0 <= bpm <= 10000.0 else 0.0


def _read_line(line, voice, field, state, unit, tick):
    i = 0
    while i < len(line):
        ch = line[i]
        v = voice()
        if ch == "%":
            break
        if ch == "|":
            v.marks = {}
            i += 1
            continue
        m = _INLINE_RE.match(line, i)
        if m:
            field(m.group(1), m.group(2))
            i = m.end()
            continue
        if ch in "!+\"{":               # decoration, chord symbol, grace notes
            end = line.find("}" if ch == "{" else ch, i + 1)
            i = end + 1 if end > 0 else i + 1
            continue
        if ch == "(":
            m = _TUPLET_RE.match(line, i)
            if m:
                p = int(m.group(1))
                metre = state["metre"]
                usual = {2: 3, 3: 2, 4: 3, 6: 2, 8: 3}.get(
                    p, 3 if metre[0] % 3 == 0 and metre[1] == 8 else 2)
                q = int(m.group(2) or usual)
                if p > 1 and q:
                    v.tuplet = (int(m.group(3) or p), Fraction(q, p))
                i = m.end()
            else:
                i += 1                  # a slur
            continue
        if ch in "<>":
            run = re.match(r"<+|>+", line[i:]).group(0)
            i += len(run)
            small = Fraction(1, 2 ** min(len(run), 6))
            _rescale_last(v, 2 - small if ch == ">" else small, tick)
            v.broken = small if ch == ">" else 2 - small
            continue
        if ch == "-":
            if v.last:
                for n in v.last[2]:
                    v.tied[(n.pitch_midi, n.cents)] = n
            i += 1
            continue
        m = _REST_RE.match(line, i)
        if m:
            size = _length(m.group(2), m.group(3))
            if m.group(1) in "ZX":      # whole bars
                size = min(size, 10000) * Fraction(4 * state["metre"][0], state["metre"][1])
                v.at += size
                v.last = None
            else:
                _advance(v, [], size * unit(), tick)
            i = m.end()
            continue
        if ch == "[" and _NOTE_RE.match(line, i + 1):
            end = line.find("]", i)
            end = end if end > 0 else len(line)
            found = [n.groups() for n in _NOTE_RE.finditer(line, i + 1, end)]
            tail = re.compile(_LEN).match(line, min(end + 1, len(line)))
            size = _length(*tail.groups()) * _length(found[0][3], found[0][4])
            _advance(v, [_pitch(v, state, g) for g in found], size * unit(), tick)
            i = tail.end()
            continue
        m = _NOTE_RE.match(line, i)
        if m:
            g = m.groups()
            _advance(v, [_pitch(v, state, g)], _length(g[3], g[4]) * unit(), tick)
            i = m.end()
            continue
        i += 1


def _pitch(v, state, groups):
    mark, letter, octmark = groups[:3]
    octave = (5 if letter.islower() else 4) + octmark.count("'") - octmark.count(",")
    slot = (letter.upper(), octave)
    if mark:
        v.marks[slot] = _ALTER[mark]
    key = v.key if v.key is not None else state["key"]
    alter = v.marks.get(slot, key.get(letter.upper(), 0))
    whole = int(alter)
    return ((octave + 1) * 12 + _LETTER_SEMI[letter.upper()] + whole,
            (alter - whole) * 100.0)


def _advance(v, pitches, size, tick):
    """Place a note, a chord or a rest (no pitches) and move the voice on."""
    left, ratio = v.tuplet
    if left:
        size *= ratio
        v.tuplet = (left - 1, ratio)
    size *= v.broken
    v.broken = Fraction(1)
    start, end = v.at, min(v.at + size, Fraction(1000000))
    notes = []
    tied, v.tied = v.tied, {}
    for key, cents in pitches:
        if not 0 <= key <= 127:
            continue
        note = tied.get((key, cents))
        if note is not None and note.end == tick(start):
            note.duration = max(1, tick(end) - note.start)
        else:
            note = _score.Note(key, tick(start), max(1, tick(end) - tick(start)),
                               velocity=90, cents=cents, channel=v.track.channel)
            v.track.add(note)
        notes.append(note)
    v.last = (start, size, notes)
    v.at = end


def _rescale_last(v, factor, tick):
    """Broken rhythm: "A>B" lengthens the note already placed."""
    if not v.last:
        return
    start, size, notes = v.last
    v.at = start + size * factor
    for n in notes:
        n.duration = max(1, tick(v.at) - n.start)
    v.last = (start, size * factor, notes)
