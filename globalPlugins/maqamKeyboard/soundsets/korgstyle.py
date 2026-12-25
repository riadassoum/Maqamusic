# -*- coding: UTF-8 -*-
"""Korg Pa styles (STYLE/*.STY in a set). Not documented by Korg; learnt from
sets saved by a Pa1X and a later model.

A style is a tree of chunks: a header, a pool of recorded phrases, then one
element for each variation, intro, fill and ending. An element says which phrase
of the pool starts when, on which of the eight parts, for which kinds of chord.
Every phrase carries the chord it was recorded on. 384 ticks make a quarter."""

import os
import struct

from . import style as st
from .korgpa import _name, body, chunks
from .model import Item, SoundSetError, damaged

PPQ = 384.0
# element number -> kind and letter
_ELEMENTS = [("main", "A", "Variation 1"), ("main", "B", "Variation 2"),
             ("main", "C", "Variation 3"), ("main", "D", "Variation 4"),
             ("intro", "A", "Intro 1"), ("intro", "B", "Intro 2"),
             ("fill", "A", "Fill 1"), ("fill", "B", "Fill 2"),
             ("ending", "A", "Ending 1"), ("ending", "B", "Ending 2")]
_PARTS = [("drums", "Drums"), ("drums", "Percussion"), ("bass", "Bass"),
          ("chord1", "Accompaniment 1"), ("chord2", "Accompaniment 2"),
          ("pad", "Accompaniment 3"), ("phrase1", "Accompaniment 4"),
          ("phrase2", "Accompaniment 5")]
# Korg's order of chords, in the numbers style.py uses
_CHORDS = (0, 1, 2, 3, 32, 33, 32, 8, 9, 10, 11, 15, 19, 21, 20, 17, 18, 7, 29, 28, 31, 30, 0, 0)
_KORG = {}
for _n, _c in enumerate(_CHORDS):
    _KORG.setdefault(_c, _n)
_KORG.update({4: 0, 5: 2, 6: 1, 12: 7, 13: 9, 14: 9, 16: 11, 22: 12, 23: 12, 24: 12,
              25: 12, 26: 12, 27: 12})


def _tree(b):
    pos = 0
    while pos + 8 <= len(b):
        kind, n = b[pos], int.from_bytes(b[pos + 4:pos + 8], "big")
        if pos + 8 + n > len(b):
            raise damaged()
        yield kind, b[pos + 3], b[pos + 8:pos + 8 + n]
        pos += 8 + n


def _events(z):
    """[(tick, type, bytes)], total ticks, and what follows the end mark."""
    out, tick, p = [], 0, 8
    while p < len(z):
        t = z[p]
        if t & 0x80:                        # time passes
            n = 0
            while z[p] & 0x80:
                n = n << 7 | z[p] & 0x7F
                p += 1
            tick += n
            continue
        kind = t & 0x3F
        p += 2 if t & 0x40 else 1           # an extra byte of fine timing
        if kind == 9:
            n = z[p + 1] << 8 | z[p + 2]
            if z[p] == 0x2F:
                return out, tick, z[p + 3 + n:]
            out.append((tick, 9, z[p + 3:p + 3 + n]))
            p += 3 + n
        else:
            n = 1 if kind in (4, 5) else 2
            out.append((tick, kind, z[p:p + n]))
            p += n
    raise damaged()


def _phrase(kind, z):
    """(notes as (beat, length, key, velocity), beats, chord, root)"""
    events, end, tail = _events(z)
    notes, ringing = [], {}
    for tick, what, b in events:
        if what == 1:
            note = [tick / PPQ, None, b[0] & 127, max(1, b[1] & 127)]
            ringing.setdefault(b[0], []).append(note)
            notes.append(note)
        elif what == 0 and ringing.get(b[0]):
            note = ringing[b[0]].pop(0)
            note[1] = tick / PPQ - note[0]
    beats = end / PPQ
    for note in notes:
        if note[1] is None:
            note[1] = beats - note[0]
    chord, root = (tail[0], tail[1] % 12) if kind != 2 and len(tail) >= 2 else (0, 0)
    return notes, beats, _CHORDS[chord] if chord < len(_CHORDS) else 0, root


def parse(data, name, tempo, own=None):
    """own: {(is it a kit, bank, number): id} of the programs saved in the same set."""
    top = [x for kind, _f, x in _tree(data) if kind == 1]
    if not top:
        raise damaged(name)
    present, refs, pool, elements = 0xFFFF, (), [], []
    for kind, _f, x in _tree(top[0]):
        if kind == 1:
            if len(x) >= 6 + x[0]:
                present = int.from_bytes(x[x[0] + 4:x[0] + 6], "big")
        elif kind == 2:
            for sub, _f, z in _tree(x):
                if sub == 1:
                    n, m = struct.unpack(">HH", z[:4])
                    refs = struct.unpack(">%dH" % m, z[4:4 + 2 * m])
                else:
                    pool.append((sub, z))
        elif kind == 3:
            elements.append(list(_tree(x)))
    numbers = [n for n in range(16) if present >> n & 1]
    phrases, sections, everything, used = {}, [], {}, 0
    meter = None
    for n, parts in enumerate(elements):
        head = next((z for k, _f, z in parts if k == 1), b"")
        sounds = next((z for k, _f, z in parts if k == 2), b"")
        plans = [z for k, _f, z in parts if k == 3]
        # two layouts of the header, told apart by how many chords their table has
        if len(head) >= 27 and head[2] == 24:
            mask, beat, table = head[0], head[1], head[3:27]
        elif len(head) >= 26 and head[3] == 22:
            mask, beat, table = head[0], head[2], head[4:26]
        else:
            raise damaged(name)
        channels = {}
        for c, (part, label) in enumerate(_PARTS):
            s = sounds[c * 6:c * 6 + 6]
            if len(s) == 6:
                channels[c] = st.ChannelInfo(c, label, part, s[3] & 127, s[1] & 127, s[2] & 127,
                                             s[1] == 120, s[0] & 127)
                channels[c].item = (own or {}).get((s[1] == 120, s[2], s[3]), "")
        length, played = 0.0, []
        for plan in plans:
            events, end, tail = _events(plan)
            length = max(length, end / PPQ)
            count = tail[0] if tail else 0
            starts, stops = {}, {}
            for tick, what, b in events:
                if what == 9 and len(b) == 4 and b[0] == 3:
                    starts.setdefault(b[1], tick / PPQ)
                elif what == 9 and len(b) == 2 and b[0] == 4:
                    stops.setdefault(b[1], tick / PPQ)
            notes, rules = [], []
            for i in range(count):
                slot = tail[2 + 2 * i] & 7
                ref = used + i
                if i not in starts or slot not in channels or ref >= len(refs):
                    continue
                number = refs[ref] - 1
                if not 0 <= number < len(pool):
                    continue
                if number not in phrases:
                    phrases[number] = _phrase(*pool[number])
                recorded, _beats, chord, root = phrases[number]
                info = channels[slot]
                if info.drums:
                    rule = st.FOLLOW_NOT
                else:
                    rule = st.Rule(info.part != "bass", st.BASS if info.part == "bass" else st.MELODY,
                                   root, chord, high=(root + 6) % 12 if root < 6 else 11)
                at, until = starts[i], stops.get(i, end / PPQ)
                for when, long, key, vel in recorded:
                    if at + when < until:
                        notes.append((at + when, max(0.01, min(long, until - at - when)), slot, key, vel))
                        rules.append(rule)
            order = sorted(range(len(notes)), key=lambda k: notes[k][0])
            played.append(([notes[k] for k in order], [rules[k] for k in order]))
            used += count
        if not played or length <= 0:
            continue
        # which plan serves which chord
        bits = [b for b in range(8) if mask >> b & 1]
        plan_of = {b: k for k, b in enumerate(bits[:len(played)])}
        variants = {c: played[plan_of.get(table[k] if k < len(table) else 0, 0)]
                    for c, k in _KORG.items()}
        kind, letter, label = _ELEMENTS[numbers[n]] if n < len(numbers) and \
            numbers[n] < len(_ELEMENTS) else ("other", "", "Element %d" % (n + 1))
        sections.append(st.Section(label, kind, letter, length, variants[0][0], channels, variants))
        for c, info in channels.items():
            everything.setdefault(c, info)
        if meter is None:
            meter = (10, 8) if length % 5 == 0 else {1: (2, 4), 3: (6, 8)}.get(beat >> 4, (4, 4))
    if not sections:
        raise damaged(name)
    return st.Style(name, tempo, meter or (4, 4), everything, sections)


def items(ctx, path, own):
    """One item for each style of a bank."""
    base, names, tempos, found = os.path.basename(path), [], {}, []
    n = 0
    for kind, _v, flags, pos, size in chunks(path):
        if kind == 5:
            t = body(path, pos, size, flags)
            names = [t[i:i + 24] for i in range(0, len(t) - 23, 24)]
        elif kind in (6, 9):
            row = names[n] if n < len(names) else bytes(24)
            n += 1
            if kind == 6:
                found.append((row, pos, size, flags))
            elif row[18] == 7 or row[18] == 2:
                try:                        # the settings saved with a style: its tempo
                    b = body(path, pos, size, flags)
                    if len(b) > 25 and 20 <= b[25]:
                        tempos[row[19:21]] = float(b[25])
                except (SoundSetError, IndexError):
                    pass
    out = []
    for k, (row, pos, size, flags) in enumerate(found):
        name = _name(row[:18]) or "%s %d" % (base, k + 1)

        def load(name=name, pos=pos, size=size, flags=flags, tempo=tempos.get(row[19:21], 100.0)):
            b = body(path, pos, size, flags)
            return parse(b, name, tempo, own)
        out.append(Item("style", name, "sty:%s/%d" % (ctx.rel(path), k + 1), load))
    return out
