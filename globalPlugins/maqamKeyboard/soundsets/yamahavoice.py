# -*- coding: UTF-8 -*-
"""Yamaha custom voices (.uvn) and drum kits (.uvd) of the Tyros 3 to 5, which
carry their own recordings. Yamaha does not document them; this was learnt from
files of a Tyros set and checked by measuring the pitch of their recordings.

A file is a row of chunks (four letters, 32-bit big-endian length): XVHD the
keyboard, VVST the name, VTVC eight elements or VTVD a row for each drum, then a
VWIF key map for each wave used and a VWDT for each recording. A voice without
VWDT only points at recordings inside the keyboard."""

import math
import os
import struct

from .model import Item, Layer, Program, Sample, SoundSetError, Zone, _, damaged

EXT = (".uvn", ".uvd", ".tvn", ".tvd")
LIBRARY = ".uvi"
_USER = (b"\x3f\x7e", b"\x3e\x7e")          # wave bank of an element, of a drum


def is_voice(head):
    return head[:8] == b"XVHD\0\0\0\x50"


def _chunks(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        pos = 0
        while pos + 8 <= size:
            f.seek(pos)
            tag, n = struct.unpack(">4sI", f.read(8))
            if pos + 8 + n > size:
                break                       # cut off: the recordings before it still play
            yield tag, pos + 8, n, f.read(n if tag != b"VWDT" else 16)
            pos += 8 + n


def _name(raw):
    s = raw[:16].split(b"\0")[0].decode("cp1252", "replace")
    return " ".join("".join(c if c.isprintable() else " " for c in s).split())


def _s7(x):
    return x - 128 if x > 63 else x


def _db(level):
    return 20 * math.log10(max(1, level) / 127.0)


def _waves(path, chunks):
    """{number: [(zone row, position, bytes)]}: the recordings follow the key maps
    in the same order."""
    data = [(pos + 16, n - 16) for tag, pos, n, _b in chunks if tag == b"VWDT" and n > 16]
    out, at = {}, 0
    for tag, _pos, n, b in chunks:
        if tag != b"VWIF" or n < 16:
            continue
        rows = []
        for k in range(b[5]):
            p = 12 + int.from_bytes(b[16 + 4 * k:20 + 4 * k], "big")
            z = b[p:p + 76]
            if len(z) == 76 and at < len(data):
                rows.append((z,) + data[at])
            at += 1
        out[b[4]] = rows
    return out


def _sides(path, z, pos, size, name):
    """[(Sample, pan)]: one, or the left and right halves of a stereo recording."""
    chans = 2 if z[19] == 2 else 1
    rate, _start, ls, le, frames = struct.unpack(">5I", z[24:44])
    each = size // 2 // chans
    frames = min(frames, each)
    loop = (ls, min(le + 1, frames)) if z[45] == 0 else None
    if chans == 1:
        return [(Sample(path, pos, frames, rate, "s16be", 1, name, loop), 0.0)]
    return [(Sample(path, pos + c * each * 2, frames, rate, "s16be", 1, "%s %s" % (name, "LR"[c]), loop),
             (-1.0, 1.0)[c]) for c in (0, 1)]


def _tune(z):
    return _s7(z[17] & 127) * 100.0 + z[18] / 1.28


def _pan(v):
    return max(-1.0, min(1.0, (v - 64) / 63.0))


def read(path):
    """(name, is it a kit, layers of zones, does part of it use the keyboard's own waves?)"""
    chunks = list(_chunks(path))
    if not chunks or chunks[0][0] != b"XVHD":
        raise damaged(os.path.basename(path))
    parts = {tag: b for tag, _p, _n, b in reversed(chunks)}
    name = _name(parts.get(b"VVST", b"")) or os.path.basename(path).split(".")[0]
    waves, layers, rom = _waves(path, chunks), [], False
    if b"VTVD" in parts:
        b, zones = parts[b"VTVD"], []
        for n in range((len(b) - 8) // 24):
            e, key = b[8 + n * 24:32 + n * 24], 13 + n
            if e[:2] == b"\x3f\x3f" or key > 127 or e[10] == 0:
                continue
            if e[:2] != _USER[1]:
                rom = True
                continue
            for z, pos, size in waves.get(e[3] - 13, ()):
                for s, side in _sides(path, z, pos, size, "%s %d" % (name, key)):
                    zones.append(Zone(s, key, key, key, keytrack=0, volume=_db(e[10]),
                                      tune=(e[8] - 64) * 100.0 + (e[9] - 64) + _tune(z),
                                      pan=side or _pan(e[12]), group=e[11], release=0.3,
                                      loop="sample" if s.loop else "one_shot"))
        layers = [zones]
    else:
        b = parts.get(b"VTVC", b"")
        for n in range(min(8, (len(b) - 10) // 129)):
            e = b[10 + n * 129:139 + n * 129]
            if e[:2] == b"\x3f\x3f" or e[8] == 0:
                continue
            if e[:2] != _USER[0]:
                rom = True
                continue
            zones = []
            for z, pos, size in waves.get(e[3], ()):
                low, high = max(z[9], e[17]), min(z[8], e[16])
                vlow, vhigh = max(1, z[11], e[19]), min(z[10], e[18])
                if low > high or vlow > vhigh:
                    continue
                for s, side in _sides(path, z, pos, size, "%s %d" % (name, z[16])):
                    zones.append(Zone(s, low, high, z[16] & 127, lovel=vlow, hivel=vhigh,
                                      volume=_db(e[8]), pan=side or _pan(e[9]), release=0.25,
                                      tune=(e[10] - 64) * 100.0 + _tune(z)))
            layers.append(zones)
    return name, b"VTVD" in parts, layers, rom


def slot(path):
    """(is it a kit, number): the place in the keyboard this voice was saved from,
    which is how styles call it; None if it has no recordings of its own."""
    for tag, _p, _n, b in _chunks(path):
        if tag == b"VTVC" and b[10:12] == _USER[0]:
            return False, b[12]
        if tag == b"VTVD":
            for at in range(8, len(b) - 23, 24):
                if b[at:at + 2] == _USER[1]:
                    return True, b[at + 2]
    return None


def listed(path):
    """The voices a .uvi library names, beside it."""
    with open(path, "rb") as f:
        lines = f.read(1 << 20).decode("cp1252", "replace").splitlines()
    here = {n.lower(): n for n in os.listdir(os.path.dirname(os.path.abspath(path)))}
    out = []
    for line in lines:
        if line.lower().startswith("linkrel="):
            n = here.get(os.path.basename(line[8:].strip().replace("\\", "/")).lower())
            if n:
                out.append(os.path.join(os.path.dirname(os.path.abspath(path)), n))
    return out


def item(ctx, path):
    label = os.path.basename(path).split(".S")[0]
    try:
        name, kit, layers, rom = read(path)
    except (SoundSetError, struct.error, IndexError):
        return Item("program", label, "uv:" + ctx.rel(path), None, str(damaged(os.path.basename(path))))
    count = len({z.sample.key for zones in layers for z in zones})
    problem = ""
    if not count:
        # Translators: a voice file holds only settings, no recordings
        problem = _("This voice only uses recordings built into the Yamaha keyboard, so "
                    "there is nothing here to play.")

    def load():
        _n, kit, layers, rom = read(path)
        # Translators: part of a keyboard sound uses recordings that never leave the keyboard
        notes = [_("Part of this sound uses recordings built into the Yamaha keyboard, "
                   "which are not in the file.")] if rom else []
        return Program(name, [Layer(z) for z in layers if z], kit, notes)
    return Item("kit" if kit else "program", name, "uv:" + ctx.rel(path), load, problem,
                _("{n} samples").format(n=count) if count else "")
