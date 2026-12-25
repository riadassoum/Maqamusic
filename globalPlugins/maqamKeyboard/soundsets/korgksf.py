# -*- coding: UTF-8 -*-
"""Korg multisamples: .KSC lists, .KMP multisamples and .KSF samples, as Korg
documents them in the manuals of the Triton, OASYS and Kronos. Big-endian."""

import math
import os

from .model import (Data, Item, Layer, Program, Sample, SoundSetError, Zone, _,
                    damaged, text)

EXT = (".ksc", ".kmp", ".ksf")


def _chunks(d):
    out, pos = {}, 0
    while pos + 8 <= d.size:
        tag, n = d.unpack(">4sI", pos)
        out.setdefault(tag, (pos + 8, min(n, d.size - pos - 8)))
        pos += 8 + n
    return out


def level_db(level):
    """-99..99, where 0 leaves the sample alone and 99 doubles it."""
    return 20 * math.log10(max(0.01, 1 + level / 99.0))


def read_ksf(path, find=None, depth=0):
    """Sample of a .KSF. find(name) locates the file that shares its data."""
    name = os.path.basename(path)
    with Data(path) as d:
        ch = _chunks(d)
        if b"SMP1" not in ch or ch[b"SMP1"][1] < 32:
            raise damaged(name)
        p = ch[b"SMP1"][0]
        label = text(d.read(p, 16))
        _start, _second, ls, le = (x & 0xFFFFFF if x >> 24 else x
                                   for x in d.unpack(">4I", p + 16))
        if b"NAME" in ch and ch[b"NAME"][1] >= 1:
            label = text(d.read(ch[b"NAME"][0], min(24, ch[b"NAME"][1]))) or label
        if b"SMF1" in ch and depth < 2:
            other = text(d.read(ch[b"SMF1"][0], min(12, ch[b"SMF1"][1])))
            target = find(other) if find and other else None
            if target is None:
                # Translators: a file of a keyboard sound set was not copied along
                raise SoundSetError(_("The file {name} is missing.").format(name=other), "missing")
            s = read_ksf(target, find, depth + 1)
            return Sample(s.path, s.pos, s.frames, s.rate, s.enc, name=label,
                          loop=(ls, le + 1) if s.loop else None, gain=s.gain, reverse=s.reverse)
        if b"SMD1" not in ch:
            if b"SPD1" in ch or b"SDD1" in ch:
                # Translators: a Korg sample that was split over several floppy disks
                raise SoundSetError(_("{name} was split over several disks, which cannot "
                                      "be loaded.").format(name=name), "unsupported")
            raise damaged(name)
        p, size = ch[b"SMD1"]
        if size < 12:
            raise damaged(name)
        rate, attr, _tune, chans, bits, frames = d.unpack(">IBbBBI", p)
        if attr & 0x10:
            # Translators: a sample is stored in a compressed form that is not documented
            raise SoundSetError(_("{name} is compressed in a way only the Korg keyboard "
                                  "reads.").format(name=name), "unsupported")
        if chans not in (1, 2) or bits not in (8, 16):
            raise damaged(name)
        frames = min(frames, (size - 12) // (chans * bits // 8))
        # The end of the loop is also where the sample ends.
        loop = None if attr & 0x20 else (ls, min(le + 1, frames))
        return Sample(path, p + 12, frames, rate, "s16be" if bits == 16 else "s8", chans,
                      label, loop, gain=4.0 if attr & 0x0F == 1 else 1.0, reverse=bool(attr & 0x40))


def kmp_name(path):
    with Data(path) as d:
        ch = _chunks(d)
        if b"MSP1" not in ch or ch[b"MSP1"][1] < 17:
            raise damaged(os.path.basename(path))
        p = ch[b"MSP1"][0]
        name, count = text(d.read(p, 16)), d.unpack("B", p + 16)[0]
        if b"NAME" in ch and ch[b"NAME"][1] >= 1:
            name = text(d.read(ch[b"NAME"][0], min(24, ch[b"NAME"][1]))) or name
        return name or os.path.splitext(os.path.basename(path))[0], count


def read_kmp(path, find, pan=0.0):
    """(zones, sentences about samples left out)"""
    zones, notes = [], []
    with Data(path) as d:
        ch = _chunks(d)
        if b"MSP1" not in ch or b"RLP1" not in ch:
            raise damaged(os.path.basename(path))
        p, size = ch[b"RLP1"]
        low, rom = 0, 0
        for i in range(size // 18):
            root, top, tune, level, _pan, _cut = d.unpack(">BBbbBb", p + i * 18)
            name = text(d.read(p + i * 18 + 6, 12))
            top = min(top, 127)
            here, low = low, max(low, top + 1)
            if not name or name.upper().startswith("SKIPPED") or here > top:
                continue
            if name.upper().startswith("INTERNAL"):
                rom += 1
                continue
            target = find(name)
            if target is None:
                notes.append(_("The file {name} is missing.").format(name=name))
                continue
            try:
                s = read_ksf(target, find)
            except SoundSetError as e:
                notes.append(str(e))
                continue
            zones.append(Zone(s, here, top, root & 127, tune=float(tune), pan=pan,
                              volume=level_db(level), keytrack=0 if root & 128 else 100))
        if rom:
            # Translators: part of a keyboard sound uses recordings that never leave the keyboard
            notes.append(_("Part of this sound uses recordings built into the Korg keyboard, "
                           "which are not in the file."))
        if not zones:
            if rom:
                # Translators: a keyboard sound has no recordings of its own
                raise SoundSetError(_("This sound only uses recordings built into the Korg "
                                      "keyboard, so there is nothing here to play."), "rom_only")
            raise SoundSetError(notes[0] if notes else _("This sound has nothing in it to play."),
                                "missing" if notes else "empty")
    return zones, notes


class _Finder(object):
    """Finds the files a list names. Korg keeps them in the same folder or in one
    named after the list, but copies get moved about, so the whole tree counts."""

    def __init__(self, root, files):
        self._by = {}
        for f in files:
            self._by.setdefault(os.path.basename(f).lower(), []).append(f)

    def near(self, base):
        def find(name):
            got = self._by.get(name.lower()) or \
                (self._by.get(name.lower() + ".ksf") if "." not in name else None)
            if not got:
                return None
            stem = os.path.splitext(base)[0].lower()
            for f in got:
                if os.path.dirname(f).lower() == stem:
                    return f
            for f in got:
                if os.path.dirname(f) == os.path.dirname(base):
                    return f
            return got[0]
        return find


def _load(name, parts, finder):
    def load():
        layers, notes = [], []
        for path, pan in parts:
            zones, more = read_kmp(path, finder.near(path), pan)
            layers.append(Layer(zones))
            notes += [m for m in more if m not in notes]
        return Program(name, layers, notes=notes)
    return load


def _stereo(names):
    """Pairs called X-L and X-R are the two sides of one sound."""
    used, out = set(), []
    by = {n: p for n, _c, p in reversed(names)}
    for name, count, path in names:
        if path in used:
            continue
        used.add(path)
        other = by.get(name[:-2] + "-R") if name.endswith("-L") else None
        if other and other not in used:
            used.add(other)
            out.append((name[:-2].strip(), count, ((path, -1.0), (other, 1.0))))
        else:
            out.append((name, count, ((path, 0.0),)))
    return out


def items(ctx, path, files):
    """Items for a .KSC, .KMP or .KSF, or for every one of them among files."""
    root = path if os.path.isdir(path) else os.path.dirname(path)
    finder = _Finder(root, files)
    ext = "" if os.path.isdir(path) else os.path.splitext(path)[1].lower()
    kmps, ksfs = [], []
    if ext == ".ksc":
        find = finder.near(path)
        with open(path, "rb") as f:
            listed = f.read(1 << 20).decode("cp1252", "replace").splitlines()
        for line in listed:
            line = line.strip()
            low = line.lower()
            if line.startswith("#") or not low.endswith((".kmp", ".ksf")):
                continue
            got = find(os.path.basename(line.replace("\\", "/")))
            if got is None:
                ctx.warn(_("The file {name} is missing.").format(name=line))
            else:
                (kmps if low.endswith(".kmp") else ksfs).append(got)
    elif ext == ".kmp":
        kmps = [path]
    elif ext == ".ksf":
        ksfs = [path]
    else:
        kmps = [f for f in files if f.lower().endswith(".kmp")]
        if not kmps:
            ksfs = [f for f in files if f.lower().endswith(".ksf")]
    names = []
    for n, k in enumerate(kmps):
        ctx.step(n, len(kmps), os.path.basename(k))
        try:
            names.append(kmp_name(k) + (k,))
        except SoundSetError as e:
            ctx.warn(str(e))
    out = []
    for name, count, parts in _stereo(names):
        # Translators: how many recordings make up a keyboard sound
        out.append(Item("program", name, "kmp:" + ctx.rel(parts[0][0]),
                        _load(name, parts, finder),
                        details=_("{n} samples").format(n=count * len(parts))))
    for k in ksfs:
        def load(k=k):
            s = read_ksf(k, finder.near(k))
            return Program(s.name, [Layer([Zone(s)])])
        out.append(Item("program", os.path.splitext(os.path.basename(k))[0], "ksf:" + ctx.rel(k), load))
    return out
