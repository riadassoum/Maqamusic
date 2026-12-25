# -*- coding: UTF-8 -*-
"""Yamaha styles (.sty, .prs, .sst, .pcs, .bcs, .fps): a MIDI file whose markers
name the sections, then a CASM part saying how each channel follows the chords."""

import os
import re
import struct

from .model import Item, _, damaged
from . import style as st

EXT = (".sty", ".prs", ".sst", ".pcs", ".bcs", ".fps")
_PARTS = {8: ("drums", "Rhythm 1"), 9: ("drums", "Rhythm 2"), 10: ("bass", "Bass"),
          11: ("chord1", "Chord 1"), 12: ("chord2", "Chord 2"), 13: ("pad", "Pad"),
          14: ("phrase1", "Phrase 1"), 15: ("phrase2", "Phrase 2")}
_SECTION = re.compile(r"(Intro|Main|Fill In|Ending) ([A-D])([A-D])?$")
# The older Ctab counts its tables differently from Cntt and Ctb2.
_OLD = {0: (st.BYPASS, 0), 1: (st.MELODY, 0), 2: (st.CHORD, 0), 3: (st.BASS, 0),
        4: (st.MELODIC, 0), 5: (st.HARMONIC, 0)}
_NEW = {0: (st.BYPASS, 0), 1: (st.MELODY, 0), 2: (st.CHORD, 0), 3: (st.MELODIC, 0),
        4: (st.MELODIC, 1), 5: (st.HARMONIC, 0), 6: (st.HARMONIC, 1), 7: (st.NATURAL, 0),
        8: (st.NATURAL, 1), 9: (st.DORIAN, 0), 10: (st.DORIAN, 1)}


def is_style(head):
    """The start of the file; the first marker names the format."""
    return head[:4] == b"MThd" and re.search(rb"\xff\x06.SFF[12]", head) is not None


def _events(data, pos, end):
    """(tick, status, bytes) of one track; meta events as (tick, 0xFF, type + body)."""
    def var(p):
        n = 0
        for _i in range(4):
            b = data[p]
            p += 1
            n = n << 7 | b & 127
            if b < 128:
                break
        return n, p
    tick, status = 0, 0
    try:
        while pos < end:
            d, pos = var(pos)
            tick += d
            b = data[pos]
            if b == 0xFF:
                n, p = var(pos + 2)
                yield tick, 0xFF, data[pos + 1:pos + 2] + data[p:p + n]
                pos = p + n
            elif b in (0xF0, 0xF7):
                n, p = var(pos + 1)
                pos = p + n
            else:
                if b & 128:
                    status = b
                    pos += 1
                if status < 0x80 or status >= 0xF0:
                    return
                n = 1 if status & 0xE0 == 0xC0 else 2
                if pos + n > end:
                    return
                yield tick, status, data[pos:pos + n]
                pos += n
    except IndexError:
        return              # cut off: what was read still plays


def _chunks(data, pos=0):
    while pos + 8 <= len(data):
        tag, n = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "big")
        yield tag, data[pos + 8:pos + 8 + n]
        pos += 8 + n


def _rule(source, b, newer):
    """(source channel, destination, name, Rule) of a Ctab or Ctb2."""
    chords = int.from_bytes(b[13:18], "big") & st.ALL
    if newer:                   # the middle range carries nearly every note
        sub = b[28:34]
        old, bass = _NEW, bool(sub[1] & 0x80)
        table = old.get(sub[1] & 0x7F, (st.MELODY, 0))
        if sub[0] == 2:         # guitar: its strings are the notes of the chord
            table = (st.CHORD, 0)
    else:
        sub = b[20:26]
        table, bass = _OLD.get(sub[1], (st.MELODY, 0)), False
    rule = st.Rule(sub[0] != 0, table[0], b[18] % 12, b[19], sub[2] % 12, sub[3], sub[4],
                   chords, int.from_bytes(b[11:13], "big") & 0xFFF, bool(table[1]), bass)
    return source, b[9] & 15, bytes(b[1:9]).decode("cp1252", "replace").strip(" \0"), rule


def _casm(body):
    """{section name: {source channel: (destination, name, Rule)}}"""
    out = {}
    for tag, seg in _chunks(body):
        if tag != b"CSEG":
            continue
        names, rules = [], {}
        for t, b in _chunks(seg):
            if t == b"Sdec":
                names = [n.strip() for n in b.decode("ascii", "replace").split(",")]
            elif (t == b"Ctab" and len(b) >= 26) or (t == b"Ctb2" and len(b) >= 40):
                src, dst, name, rule = _rule(b[0] & 15, b, t == b"Ctb2")
                rules.setdefault(src, (dst, name, rule))
            elif t == b"Cntt" and len(b) >= 2 and b[0] & 15 in rules:
                rule = rules[b[0] & 15][2]
                table = _NEW.get(b[1] & 0x7F)
                if table:
                    rule.table, rule.fifth, rule.bass = table[0], bool(table[1]), bool(b[1] & 0x80)
        for n in names:
            for src, r in rules.items():
                out.setdefault(n, {}).setdefault(src, r)
    return out


def _default(ch):
    """What Yamaha assumes when a style brings no CASM: recorded on CMaj7."""
    if ch in (8, 9):
        return ch, "", st.Rule(True, st.BYPASS)
    if ch == 10:
        return ch, "", st.Rule(False, st.BASS, high=6, low_note=28, high_note=60)
    if ch in (11, 12, 13):
        return ch, "", st.Rule(True, st.CHORD)
    return ch, "", st.Rule(False, st.MELODY, high=6)


def _kind(name):
    m = _SECTION.match(name)
    if not m:
        return "other", ""
    word, a, b = m.groups()
    if word == "Fill In":
        return ("break", "A") if (a, b) == ("B", "A") else ("fill", b or a)
    return {"Intro": "intro", "Main": "main", "Ending": "ending"}[word], a


def parse(path, voices=None):
    """voices: {(is it a kit, number): id} of the voices saved with the style."""
    size = os.path.getsize(path)
    if size > 64 << 20:
        raise damaged(os.path.basename(path))
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"MThd" or len(data) < 22:
        raise damaged(os.path.basename(path))
    _fmt, _n, div = struct.unpack(">HHH", data[8:14])
    if not 0 < div < 0x8000:
        raise damaged(os.path.basename(path))
    pos = 8 + int.from_bytes(data[4:8], "big")
    if data[pos:pos + 4] != b"MTrk":
        raise damaged(os.path.basename(path))
    n = int.from_bytes(data[pos + 4:pos + 8], "big")
    end = min(len(data), pos + 8 + n)
    casm = {}
    for tag, body in _chunks(data, end):
        if tag == b"CASM":
            casm = _casm(body)

    name, tempo, meter = os.path.splitext(os.path.basename(path))[0], 120.0, (4, 4)
    marks, notes, last = [], [], 0          # marks: [tick, name, channel set-up]
    setup = {}                              # channel -> [program, msb, lsb, volume, pan]
    for tick, status, b in _events(data, pos + 8, end):
        last = tick
        ch = status & 15
        now = marks[-1][2] if marks and marks[-1][1] != "SInt" else setup
        if status == 0xFF:
            if b[0] == 6:
                mark = b[1:].decode("ascii", "replace").strip()
                if mark == "SInt" or _SECTION.match(mark):
                    marks.append([tick, mark, {}])
            elif b[0] == 0x51 and len(b) == 4 and int.from_bytes(b[1:], "big"):
                if not notes:
                    tempo = round(60e6 / int.from_bytes(b[1:], "big"), 2)
            elif b[0] == 0x58 and len(b) >= 3 and 0 < b[1] < 65 and b[2] < 7 and not notes:
                meter = (b[1], 1 << b[2])
        elif status >> 4 == 0x9 and b[1] and not b[0] & 128:
            notes.append([tick, None, ch, b[0], b[1] & 127])
        elif status >> 4 in (8, 9):
            for e in reversed(notes[-400:]):
                if e[2] == ch and e[3] == b[0] and e[1] is None:
                    e[1] = tick
                    break
        elif status >> 4 in (0xB, 0xC):
            field = 0 if status >> 4 == 0xC else {0: 1, 32: 2, 7: 3, 10: 4}.get(b[0])
            if field is not None:
                if ch not in now:
                    now[ch] = list(setup.get(ch, (0, 0, 0, 100, 64)))
                now[ch][field] = b[-1] & 127
    if not any(m[1] != "SInt" for m in marks):
        raise damaged(os.path.basename(path))

    bar = meter[0] * 4.0 / meter[1]
    sections, everything = [], {}
    for i, (at, label, own) in enumerate(marks):
        if label == "SInt":
            continue
        until = marks[i + 1][0] if i + 1 < len(marks) else last
        beats = (until - at) / div
        # The end of a file often falls a few ticks short of the bar line.
        whole = max(1, round(beats / bar)) * bar
        length = whole if abs(whole - beats) < 0.26 else beats
        rules, channels, out = casm.get(label), {}, []
        for on, off, ch, key, vel in notes:
            if not at <= on < until:
                continue
            if ch not in channels:
                r = (rules.get(ch) if rules else None) or \
                    (_default(ch) if ch >= 8 and not casm else None)
                if r is None:
                    continue                # no rule: the keyboard stays silent too
                p = own.get(ch) or setup.get(ch) or (0, 0, 0, 100, 64)
                part, usual = _PARTS.get(r[0], ("phrase1", ""))
                channels[ch] = st.ChannelInfo(
                    ch, r[1] or usual, part, p[0], p[1], p[2],
                    part == "drums" or p[1] in (62, 126, 127), p[3], p[4], r[2])
                if p[1] in (62, 63):            # voices the user loaded into the keyboard
                    channels[ch].item = (voices or {}).get((p[1] == 62, p[0]), "")
            if channels[ch].bank_msb == 8:
                # Mega Voices pick a way of playing by velocity and put string
                # noises in the top octaves. Other sounds would take both literally.
                if key >= 96:
                    continue
                vel = 90
            length_ = ((off if off is not None else until) - on) / div
            out.append(((on - at) / div, max(0.01, min(length_, (until - on) / div)), ch, key, vel))
        for ch, info in channels.items():
            everything.setdefault(ch, info)
        kind, letter = _kind(label)
        sections.append(st.Section(label, kind, letter, length, out, channels))
    return st.Style(name, tempo, meter, everything, sections)


def item(ctx, path, own=None):
    name = os.path.splitext(os.path.basename(path))[0]
    return Item("style", name, "sty:" + ctx.rel(path), lambda: parse(path, own))
