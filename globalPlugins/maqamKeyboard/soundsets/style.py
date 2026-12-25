# -*- coding: UTF-8 -*-
"""Accompaniment styles: sections of notes, and the rules that carry each part
from the chord it was recorded on to the chord that is played.

Yamaha names its transposition tables but does not publish them. The rules here
follow what its manuals say each table is for: chord tones keep their role (root,
third, fifth, seventh), the rest move by scale step."""

# Chords in Yamaha's numbering: name, chord tones by role, scale of seven steps.
_MAJ, _LYD, _MIX, _DOR, _AEO = ((0, 2, 4, 5, 7, 9, 11), (0, 2, 4, 6, 7, 9, 11),
                                (0, 2, 4, 5, 7, 9, 10), (0, 2, 3, 5, 7, 9, 10),
                                (0, 2, 3, 5, 7, 8, 10))
_MM, _LOC, _DIM = (0, 2, 3, 5, 7, 9, 11), (0, 1, 3, 5, 6, 8, 10), (0, 2, 3, 5, 6, 8, 9)
_CHORDS = [
    # name, third, fifth, seventh (None = the chord has none), scale
    ("maj", 4, 7, None, _MAJ), ("6", 4, 7, 9, _MAJ), ("maj7", 4, 7, 11, _MAJ),
    ("maj7#11", 4, 7, 11, _LYD), ("add9", 4, 7, None, _MAJ), ("maj9", 4, 7, 11, _MAJ),
    ("69", 4, 7, 9, _MAJ), ("aug", 4, 8, None, (0, 2, 4, 5, 8, 9, 11)),
    ("min", 3, 7, None, _AEO), ("m6", 3, 7, 9, _DOR), ("m7", 3, 7, 10, _AEO),
    ("m7b5", 3, 6, 10, _LOC), ("madd9", 3, 7, None, _AEO), ("m9", 3, 7, 10, _DOR),
    ("m11", 3, 7, 10, _DOR), ("mmaj7", 3, 7, 11, _MM), ("mmaj9", 3, 7, 11, _MM),
    ("dim", 3, 6, None, _DIM), ("dim7", 3, 6, 9, _DIM), ("7", 4, 7, 10, _MIX),
    ("7sus4", 5, 7, 10, _MIX), ("7b5", 4, 6, 10, (0, 2, 4, 5, 6, 9, 10)),
    ("9", 4, 7, 10, _MIX), ("7#11", 4, 7, 10, (0, 2, 4, 6, 7, 9, 10)),
    ("13", 4, 7, 10, _MIX), ("7b9", 4, 7, 10, (0, 1, 4, 5, 7, 9, 10)),
    ("7b13", 4, 7, 10, (0, 2, 4, 5, 7, 8, 10)), ("7#9", 4, 7, 10, (0, 3, 4, 5, 7, 9, 10)),
    ("maj7aug", 4, 8, 11, (0, 2, 4, 5, 8, 9, 11)), ("7aug", 4, 8, 10, (0, 2, 4, 5, 8, 9, 10)),
    ("1+8", 0, 0, None, _MAJ), ("1+5", 0, 7, None, _MAJ), ("sus4", 5, 7, None, _MAJ),
    ("sus2", 2, 7, None, _MAJ),
]
CHORDS = tuple(c[0] for c in _CHORDS)
_BY_NAME = {c[0]: n for n, c in enumerate(_CHORDS)}
_BY_NAME.update({"major": 0, "": 0, "minor": 8, "m": 8, "min7": 10, "dom7": 19})
ALL = (1 << 34) - 1

# transposition tables
BYPASS, MELODY, CHORD, BASS, MELODIC, HARMONIC, NATURAL, DORIAN = range(8)


class Rule(object):
    """How one channel follows the chord."""

    def __init__(self, fixed=False, table=MELODY, root=0, chord=2, high=11, low_note=0,
                 high_note=127, chords=ALL, roots=0xFFF, fifth=False, bass=False):
        self.fixed, self.table, self.root, self.chord = fixed, table, root, chord
        self.high, self.low_note, self.high_note = high, low_note, high_note
        self.chords, self.roots, self.fifth, self.bass = chords, roots, fifth, bass

    def plays(self, root, chord):
        return bool(self.chords >> chord & 1 and self.roots >> root & 1)

    def _interval(self, iv, chord):
        """Where an interval over the recorded root goes, in semitones over the
        played root; may leave 0..11 so that the melody keeps its direction."""
        if self.table == BYPASS:
            return iv
        _n, t3, t5, t7, scale = _CHORDS[chord]
        src = _CHORDS[self.chord] if self.chord < len(_CHORDS) else _CHORDS[2]
        if self.table >= MELODIC:
            lower = {MELODIC: (4,), HARMONIC: (4, 9), NATURAL: (4, 9, 11), DORIAN: (4, 11)}[self.table]
            from_minor, to_minor = src[1] == 3, t3 == 3
            if to_minor and not from_minor and iv in lower:
                iv -= 1
            elif from_minor and not to_minor and iv + 1 in lower:
                iv += 1
            if self.fifth and iv == 7:
                iv = t5
            return iv
        if iv == 0:
            return 0
        if iv == src[1]:
            return t3
        if iv == src[2]:
            return t5
        if iv == src[3] or (src[3] is None and iv in (10, 11)):
            if t7 is not None:
                return t7
            return 12 if self.table == CHORD else scale[6]
        if self.table == CHORD:         # an added note goes to the nearest note of the chord
            tones = [0, t3, t5, 12] + ([t7] if t7 is not None else [])
            return min(tones, key=lambda x: (abs(x - iv), x))
        steps = src[4]
        if iv in steps:
            return scale[steps.index(iv)]
        below = max(s for s in steps if s < iv)
        return scale[steps.index(below)] + iv - below       # a passing note stays one

    def move(self, key, root, chord, bass=None):
        """The key that is played for a recorded one."""
        if self.table == BYPASS and self.fixed:
            return key
        iv = (key - self.root) % 12
        base = key - iv                         # the recorded root under this note
        new = self._interval(iv, chord)
        if (self.bass or self.table == BASS) and bass is not None and iv == 0:
            new += (bass - root + 6) % 12 - 6
        if self.fixed:
            want = (root + new) % 12
            up = (want - key) % 12
            out = key + (up if up <= 6 else up - 12)
        else:
            shift = root - self.root
            if root > self.high:
                shift -= 12
            out = base + shift + new
        low, high = self.low_note, self.high_note
        if high - low >= 11:
            while out < low:
                out += 12
            while out > high:
                out -= 12
        return out if 0 <= out <= 127 else None


FOLLOW_NOT = Rule(True, BYPASS)


class ChannelInfo(object):
    """part: "drums", "bass", "chord1", "chord2", "pad", "phrase1" or "phrase2".
    item: id of the program in the same set that this part was made for, or "".
    Without it, program is a General MIDI number (for drums, a kit number)."""

    item = ""

    def __init__(self, ch, name="", part="phrase1", program=0, bank_msb=0, bank_lsb=0,
                 drums=False, volume=100, pan=64, rule=FOLLOW_NOT):
        self.ch, self.name, self.part, self.program = ch, name, part, program
        self.bank_msb, self.bank_lsb, self.drums = bank_msb, bank_lsb, drums
        self.volume, self.pan, self.rule = volume, pan, rule


class Section(object):
    def __init__(self, name, kind, letter, length, notes, channels, variants=None):
        # variants: {chord number: (notes, the rule of each)}, for keyboards that
        # record another phrase for minor chords, or phrases on different chords
        self.variants = variants
        self.name, self.kind, self.letter, self.length = name, kind, letter, length
        self.notes, self.channels = notes, channels


class Style(object):
    def __init__(self, name, tempo, meter, channels, sections):
        self.name, self.tempo, self.meter = name, tempo, meter
        self.channels, self.sections = channels, sections

    def render(self, section, root=0, chord="maj", bass=None):
        """[(beat, length, channel, key, velocity)] as this chord wants them."""
        number = _BY_NAME.get(chord, chord if isinstance(chord, int) else 0)
        if not 0 <= number < len(_CHORDS):
            number = 0
        root %= 12
        out = []
        notes, rules = section.notes, None
        if section.variants:
            notes, rules = section.variants.get(number) or section.variants[0]
        for n, (beat, length, ch, key, vel) in enumerate(notes):
            info = section.channels.get(ch)
            if info is None:
                continue
            if not info.drums:
                rule = rules[n] if rules else info.rule
                if not rule.plays(root, number):
                    continue
                key = rule.move(key, root, number, bass)
                if key is None:
                    continue
            out.append((beat, length, ch, key, vel))
        return out
