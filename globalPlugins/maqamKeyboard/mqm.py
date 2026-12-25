# -*- coding: utf-8 -*-
"""
The Maqamusic text format (.mqm).

A .mqm file is a plain, human-readable text description of a whole piece — the
exact same information a MIDI file carries, but written so a person can read and
edit it by hand: fix one wrong note, nudge a timing, change an instrument, adjust
a layer's volume or pan, or rewrite a whole part, all in writing. It is designed
to round-trip losslessly with our Score model: converting MIDI -> mqm -> MIDI
with no edits yields the same music, note for note.

Design goals:
  * human first — line-based, with comments (#), clear keywords, no punctuation
    soup; a musician can learn it in a couple of minutes;
  * complete — every field the Score/Track/Note model has can be written and read
    back, so nothing is lost;
  * forgiving on input — extra spaces, blank lines, and comments are ignored, and
    fields that are left off take sensible defaults;
  * per-layer — each track is its own clearly-delimited block, so a layer can be
    read, rewritten, or removed on its own.

FORMAT (by example):

    # Anything after a hash on its own line, or after fields, is a comment.
    @title    My Piece
    @maqam    Rast
    @ppq      480                 # ticks per quarter note (timebase)
    @tempo    0 120               # tempo: at tick 0, 120 BPM (repeatable)
    @timesig  0 4/4               # time signature: at tick 0, 4/4 (repeatable)

    [track "Melody" program=40 channel=0 pan=0.0]
    # each note line:  START  DURATION  PITCH  [VELOCITY]  [options]
    # START and DURATION are in ticks; PITCH is a MIDI note (0-127) or a note
    # name like C4 / A#3 / Bb4; VELOCITY defaults to 100.
    # options (space separated, key=value):
    #   cents=+50     microtonal offset in cents (for quarter tones)
    #   ch=2          override the note's channel (defaults to the track's)
    #   tied          this note ties into the next
    0     240   C4    100
    240   240   D4    100   cents=-50
    480   480   E4    90    tied

    [track "Rhythm" percussion channel=9]
    # a percussion track: pitches are GM drum numbers (or drum names)
    0     120   36    100          # kick
    120   120   38    90           # snare

A track header line is:
    [track "NAME" program=P channel=C pan=X percussion]
where NAME is quoted, and program/channel/pan are optional (defaults 0/next/0.0);
the word `percussion` (or `drums`) marks a drum track. bank=B appears when an
instrument comes from another bank. Inside a name or a title a double quote, a
hash and a backslash are written with a backslash before them.

This module has no dependencies beyond the Score model and the standard library,
so it runs inside NVDA's frozen Python.
"""

import re

try:
    from . import score as _score
except Exception:  # pragma: no cover - allow flat import for tests
    import score as _score


# ---- note-name <-> midi helpers ---------------------------------------------
_NOTE_TO_SEMI = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
_SEMI_TO_NAME = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name_to_midi(text):
    """Parse a note name like C4, A#3, Bb4, F#2 into a MIDI number, or return None
    if it isn't a note name. Octave 4 = middle-C octave (C4 = 60), matching common
    MIDI/scientific pitch convention used throughout the add-on."""
    m = re.match(r"^([A-Ga-g])([#b]?)(-?\d+)$", text.strip())
    if not m:
        return None
    letter, acc, octv = m.group(1).lower(), m.group(2), int(m.group(3))
    semi = _NOTE_TO_SEMI[letter]
    if acc == "#":
        semi += 1
    elif acc == "b":
        semi -= 1
    midi = (octv + 1) * 12 + semi
    return max(0, min(127, midi))


def midi_to_note_name(midi):
    """MIDI number -> a note name like C4. Always uses sharps (never flats) so the
    output is deterministic and round-trips through note_name_to_midi."""
    midi = max(0, min(127, int(midi)))
    name = _SEMI_TO_NAME[midi % 12]
    octv = (midi // 12) - 1
    return "%s%d" % (name, octv)


# ---- General-MIDI instrument names ------------------------------------------
# The 128 standard GM program names, so a track header can be annotated with the
# instrument's name (as a comment) and so an instrument can be chosen by name.
GM_NAMES = [
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano",
    "Honky-tonk Piano", "Electric Piano 1", "Electric Piano 2", "Harpsichord",
    "Clavi", "Celesta", "Glockenspiel", "Music Box", "Vibraphone", "Marimba",
    "Xylophone", "Tubular Bells", "Dulcimer", "Drawbar Organ", "Percussive Organ",
    "Rock Organ", "Church Organ", "Reed Organ", "Accordion", "Harmonica",
    "Tango Accordion", "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)",
    "Electric Guitar (jazz)", "Electric Guitar (clean)", "Electric Guitar (muted)",
    "Overdriven Guitar", "Distortion Guitar", "Guitar harmonics", "Acoustic Bass",
    "Electric Bass (finger)", "Electric Bass (pick)", "Fretless Bass",
    "Slap Bass 1", "Slap Bass 2", "Synth Bass 1", "Synth Bass 2", "Violin",
    "Viola", "Cello", "Contrabass", "Tremolo Strings", "Pizzicato Strings",
    "Orchestral Harp", "Timpani", "String Ensemble 1", "String Ensemble 2",
    "SynthStrings 1", "SynthStrings 2", "Choir Aahs", "Voice Oohs", "Synth Voice",
    "Orchestra Hit", "Trumpet", "Trombone", "Tuba", "Muted Trumpet", "French Horn",
    "Brass Section", "SynthBrass 1", "SynthBrass 2", "Soprano Sax", "Alto Sax",
    "Tenor Sax", "Baritone Sax", "Oboe", "English Horn", "Bassoon", "Clarinet",
    "Piccolo", "Flute", "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi",
    "Whistle", "Ocarina", "Lead 1 (square)", "Lead 2 (sawtooth)",
    "Lead 3 (calliope)", "Lead 4 (chiff)", "Lead 5 (charang)", "Lead 6 (voice)",
    "Lead 7 (fifths)", "Lead 8 (bass + lead)", "Pad 1 (new age)", "Pad 2 (warm)",
    "Pad 3 (polysynth)", "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)",
    "Pad 7 (halo)", "Pad 8 (sweep)", "FX 1 (rain)", "FX 2 (soundtrack)",
    "FX 3 (crystal)", "FX 4 (atmosphere)", "FX 5 (brightness)", "FX 6 (goblins)",
    "FX 7 (echoes)", "FX 8 (sci-fi)", "Sitar", "Banjo", "Shamisen", "Koto",
    "Kalimba", "Bag pipe", "Fiddle", "Shanai", "Tinkle Bell", "Agogo",
    "Steel Drums", "Woodblock", "Taiko Drum", "Melodic Tom", "Synth Drum",
    "Reverse Cymbal", "Guitar Fret Noise", "Breath Noise", "Seashore",
    "Bird Tweet", "Telephone Ring", "Helicopter", "Applause", "Gunshot",
]


def gm_name(program):
    """The GM instrument name for a program number (0-127), or a plain label."""
    try:
        p = int(program)
        if 0 <= p < len(GM_NAMES):
            return GM_NAMES[p]
    except Exception:
        pass
    return "program %s" % program


def program_for_name(text):
    """Find a GM program number from an instrument name (case-insensitive, and a
    partial match is accepted, e.g. 'violin' or 'flute'), or None if not found."""
    if text is None:
        return None
    t = text.strip().lower()
    if not t:
        return None
    # exact first
    for i, nm in enumerate(GM_NAMES):
        if nm.lower() == t:
            return i
    # then a startswith / contains match
    for i, nm in enumerate(GM_NAMES):
        if nm.lower().startswith(t):
            return i
    for i, nm in enumerate(GM_NAMES):
        if t in nm.lower():
            return i
    return None


def _number(value, places):
    """A number without needless zeros: 120, -50, 33.333333."""
    text = ("%.*f" % (places, value)).rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _escape(text):
    """Free text on one line, safe between quotes and from comment stripping."""
    text = " ".join(str(text).split())
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("#", "\\#")


def _unescape(text):
    # any other backslash is left alone: older files wrote names as they were
    return re.sub(r'\\([\\"#])', r"\1", text)


# ---- serialise: Score -> mqm text -------------------------------------------
def dumps(score, note_names=True):
    """Serialise a Score to .mqm text. If note_names is True, pitches are written
    as note names (C4) for melodic tracks and as plain numbers for percussion
    tracks (where a "note" is a drum number); if False, all pitches are numbers.

    The output is deterministic, so saving the same Score twice gives identical
    text — friendly to diffing and to the editor."""
    lines = []
    lines.append("# Maqamusic file (.mqm) — edit freely; re-save to MIDI when done.")
    if getattr(score, "title", ""):
        lines.append("@title %s" % _escape(score.title))
    if getattr(score, "maqam", ""):
        lines.append("@maqam %s" % _escape(score.maqam))
    lines.append("@ppq %d" % score.ticks_per_quarter)
    for te in getattr(score, "tempos", []) or []:
        lines.append("@tempo %d %s" % (te.tick, _number(te.bpm, 6)))
    for ts in getattr(score, "time_signatures", []) or []:
        lines.append("@timesig %d %d/%d" % (ts.tick, ts.numerator, ts.denominator))
    lines.append("")

    for tr in score.tracks:
        header = ['[track "%s"' % _escape(tr.name or "")]
        header.append("program=%d" % tr.program)
        header.append("channel=%d" % tr.channel)
        # pan only if not centred, to keep the file tidy (0.0 is the default)
        if abs(getattr(tr, "pan", 0.0)) > 1e-6:
            header.append("pan=%s" % _number(tr.pan, 6))
        if getattr(tr, "bank", 0):
            header.append("bank=%d" % tr.bank)
        perc = bool(getattr(tr, "is_percussion", False))
        if perc:
            header.append("percussion")
        line = " ".join(header) + "]"
        # annotate the header with the instrument's name as a comment, so a person
        # reading the file knows what program=40 means. It's a comment, so it is
        # ignored on read and the round-trip stays exact; only program=N matters.
        if not perc:
            line += "   # instrument: %s" % gm_name(tr.program)
        else:
            line += "   # percussion"
        lines.append(line)
        # column hint comment for the human
        lines.append("# start  dur  pitch  vel  [options]")
        for n in sorted(tr.notes, key=lambda x: (x.start, x.pitch_midi)):
            if note_names and not perc:
                pitch = midi_to_note_name(n.pitch_midi)
            else:
                pitch = str(n.pitch_midi)
            parts = [str(n.start), str(n.duration), pitch, str(n.velocity)]
            opts = []
            if abs(getattr(n, "cents", 0.0)) > 1e-6:
                c = _number(n.cents, 6)
                opts.append("cents=%s%s" % ("" if c[0] == "-" else "+", c))
            if n.channel != tr.channel:
                opts.append("ch=%d" % n.channel)
            if getattr(n, "tied", False):
                opts.append("tied")
            if opts:
                parts.append(" ".join(opts))
            lines.append("  ".join(parts))
        lines.append("")   # blank line between tracks
    return "\n".join(lines).rstrip() + "\n"


# ---- parse: mqm text -> Score -----------------------------------------------
class MqmError(Exception):
    """Raised on a malformed .mqm file, with a line number and message."""
    pass


def _strip_comment(line):
    """Remove a trailing comment (# ...). A '#' only starts a comment when it is at
    the start of the line or preceded by whitespace — this way a sharp in a note
    name (A#4) is NOT mistaken for a comment. A '#' inside the quoted track name is
    also preserved."""
    in_q = escaped = False
    for i, ch in enumerate(line):
        if escaped:              # \" does not close the name, \# is a hash
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            in_q = not in_q
        elif ch == "#" and not in_q:
            # comment only if at line start or after whitespace
            if i == 0 or line[i - 1].isspace():
                return line[:i]
    return line


_TRACK_RE = re.compile(r'^\[track\s+"((?:[^"\\]|\\.)*)"(.*)\]\s*$', re.IGNORECASE)
# files from before names were escaped may end one with a bare backslash
_TRACK_RE_OLD = re.compile(r'^\[track\s+"([^"]*)"(.*)\]\s*$', re.IGNORECASE)


def loads(text):
    """Parse .mqm text into a Score. Raises MqmError with a line number on a
    malformed file. Unknown @directives and blank lines are ignored so the format
    can grow without breaking old files."""
    score = _score.Score()
    score.tempos = []
    score.time_signatures = []
    cur = None                 # current Track being filled
    saw_ppq = False
    lineno = 0
    for raw in text.lstrip(u"\ufeff").splitlines():
        lineno += 1
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        s = line.strip()
        # directives
        if s.startswith("@"):
            _parse_directive(score, s, lineno)
            if s.split()[0].lower() == "@ppq":
                saw_ppq = True
            continue
        # track header
        mt = _TRACK_RE.match(s) or _TRACK_RE_OLD.match(s)
        if mt:
            cur = _parse_track_header(score, mt, lineno)
            continue
        if s.startswith("["):
            raise MqmError("line %d: a track line looks like [track \"Name\" program=0]"
                           % lineno)
        # otherwise, a note line belonging to the current track
        if cur is None:
            raise MqmError("line %d: note before any [track] header" % lineno)
        _parse_note_line(cur, s, lineno)

    # defaults so the score is always valid
    if not score.tempos:
        score.tempos = [_score.TempoEvent(0, 120.0)]
    if not score.time_signatures:
        score.time_signatures = [_score.TimeSignature(0, 4, 4)]
    # keep notes sorted per track
    for tr in score.tracks:
        tr.notes.sort(key=lambda x: (x.start, x.pitch_midi))
    return score


def _parse_directive(score, s, lineno):
    parts = s.split()
    key = parts[0].lower()
    try:
        if key == "@title":
            score.title = _unescape(s[len("@title"):].strip())
        elif key == "@maqam":
            score.maqam = _unescape(s[len("@maqam"):].strip())
        elif key == "@ppq":
            ppq = int(parts[1])
            if ppq < 1:
                raise ValueError
            score.ticks_per_quarter = ppq
        elif key == "@tempo":
            tick = int(parts[1])
            bpm = float(parts[2])
            if tick < 0 or not 1.0 <= bpm <= 10000.0:    # also refuses nan
                raise ValueError
            score.tempos.append(_score.TempoEvent(tick, bpm))
            score.tempos.sort(key=lambda e: e.tick)
        elif key == "@timesig":
            tick = int(parts[1])
            num, den = [int(x) for x in parts[2].split("/")]
            if tick < 0 or num < 1 or den < 1:
                raise ValueError
            score.time_signatures.append(
                _score.TimeSignature(tick, num, den))
            score.time_signatures.sort(key=lambda e: e.tick)
        # unknown @directives are ignored on purpose (forward compatibility)
    except (IndexError, ValueError):
        raise MqmError("line %d: bad %s directive: %s" % (lineno, key, s))


def _parse_track_header(score, match, lineno):
    name = _unescape(match.group(1))
    rest = match.group(2) or ""
    program = 0
    channel = None
    bank = 0
    pan = 0.0
    perc = False
    for tok in rest.split():
        tl = tok.lower()
        if tl in ("percussion", "drums", "drum"):
            perc = True
        elif "=" in tok:
            k, v = tok.split("=", 1)
            k = k.lower()
            try:
                if k == "program":
                    program = int(v)
                elif k == "channel":
                    channel = int(v)
                    if not 0 <= channel <= 15:
                        raise ValueError
                elif k == "bank":
                    bank = max(0, min(127, int(v)))
                elif k == "pan":
                    pan = float(v)
                    if pan != pan:
                        raise ValueError
            except ValueError:
                raise MqmError("line %d: bad track field '%s'" % (lineno, tok))
    if channel is None:
        channel = 9 if perc else _score.default_channel(len(score.tracks))
    program = max(0, min(127, program))
    tr = _score.Track(name=name, program=program, channel=channel,
                      is_percussion=perc)
    tr.pan = max(-1.0, min(1.0, pan))
    tr.bank = bank
    score.tracks.append(tr)
    return tr


def _parse_note_line(track, s, lineno):
    toks = s.split()
    if len(toks) < 3:
        raise MqmError("line %d: a note needs at least start, duration and pitch"
                       % lineno)
    try:
        start = int(toks[0])
        dur = int(toks[1])
    except ValueError:
        raise MqmError("line %d: start and duration must be whole numbers (ticks)"
                       % lineno)
    if start < 0:
        raise MqmError("line %d: a note can't start before 0" % lineno)
    dur = max(1, dur)
    pitch = _parse_pitch(toks[2], lineno)
    velocity = 100
    idx = 3
    # optional velocity (a bare number in the 4th column)
    if idx < len(toks) and re.match(r"^\d+$", toks[idx]):
        velocity = max(1, min(127, int(toks[idx])))
        idx += 1
    cents = 0.0
    channel = track.channel
    tied = False
    for tok in toks[idx:]:
        tl = tok.lower()
        if tl == "tied":
            tied = True
        elif tl.startswith("cents="):
            try:
                cents = float(tok.split("=", 1)[1])
                if not -12800 <= cents <= 12800:
                    raise ValueError
            except ValueError:
                raise MqmError("line %d: bad cents value '%s'" % (lineno, tok))
        elif tl.startswith("ch="):
            try:
                channel = int(tok.split("=", 1)[1])
                if not 0 <= channel <= 15:
                    raise ValueError
            except ValueError:
                raise MqmError("line %d: bad channel '%s'" % (lineno, tok))
        # unknown options ignored for forward compatibility
    note = _score.Note(pitch, start, dur, velocity, cents, channel, tied)
    track.notes.append(note)


def _parse_pitch(tok, lineno):
    """A pitch is a MIDI number (0-127) or a note name (C4, A#3) or, on a
    percussion track, a drum name. Numbers win; then note names; then drum names."""
    if re.match(r"^\d+$", tok):
        v = int(tok)
        if 0 <= v <= 127:
            return v
        raise MqmError("line %d: pitch %d out of range 0-127" % (lineno, v))
    mid = note_name_to_midi(tok)
    if mid is not None:
        return mid
    dn = _drum_name_to_number(tok)
    if dn is not None:
        return dn
    raise MqmError("line %d: don't understand pitch '%s'" % (lineno, tok))


# a small set of drum names so percussion lines can be written by name too
_DRUM_NAME_TO_NUM = {
    "kick": 36, "bass": 36, "snare": 38, "rim": 37, "clap": 39,
    "closedhat": 42, "hihat": 42, "openhat": 46, "pedalhat": 44,
    "lowtom": 45, "midtom": 47, "hitom": 50, "floortom": 41,
    "crash": 49, "ride": 51, "ridebell": 53, "china": 52, "splash": 55,
    "cowbell": 56, "tambourine": 54, "tamb": 54, "shaker": 82,
    "maracas": 70, "cabasa": 69, "claves": 75, "woodblock": 76,
    "bongo": 60, "conga": 63, "triangle": 81,
}


def _drum_name_to_number(tok):
    return _DRUM_NAME_TO_NUM.get(tok.lower().replace(" ", "").replace("-", ""))


# ---- per-layer helpers (for the editor) -------------------------------------
def track_to_text(track, index=0, note_names=True):
    """Serialise ONE track to its own text block (header + notes), so the editor
    can show and edit each layer independently."""
    tmp = _score.Score()
    tmp.tracks = [track]
    full = dumps(tmp, note_names=note_names)
    # dumps writes a file header too; strip everything before the [track line so
    # the per-layer view is just that layer.
    idx = full.find("[track")
    return full[idx:] if idx >= 0 else full


def split_layers(score, note_names=True):
    """Return a list of (track_name, text) for each track, for a layered editor."""
    out = []
    for i, tr in enumerate(score.tracks):
        out.append((tr.name or ("Track %d" % (i + 1)),
                    track_to_text(tr, i, note_names=note_names)))
    return out


def parse_layer(text):
    """Parse a single-layer text block (one [track] header and its notes) back
    into a Track. Raises MqmError on a malformed block."""
    sc = loads(text)
    if not sc.tracks:
        raise MqmError("no track found in this layer")
    return sc.tracks[0]
