# -*- coding: UTF-8 -*-
"""Korg Pa .SET folders: MULTISMP/RAM.KMP says which recording sounds on which
key, PCM/*.PCM holds the recordings, SOUND/*.PCG the programs and drum kits.

Korg does not document these files. What follows was learnt by looking at sets
saved by a Pa1X and by a later model, and every table is checked against the
size of its file before it is believed. All of it is big-endian.

A file is a row of chunks: type, version, sub-version, flags (one byte each),
then a 32-bit length. Flag 0x20 marks a packed chunk; that is plain compression,
like a zip, not protection."""

import math
import os
import struct

from .korgksf import level_db
from .model import Item, Layer, Program, Sample, SoundSetError, Zone, _, damaged

PARTS = ("multismp", "pcm", "sound", "style", "perform", "global", "songbook", "pad")
_HEAD = b"KORF"
_TOP = 64 << 20


def unpack(d):
    """Undo Korg's compression (OC31, OC32): literal runs and copies of earlier bytes."""
    if d[:4] not in (b"OC31", b"OC32") or len(d) < 11:
        raise damaged()
    size = int.from_bytes(d[4:8], "little")
    if size > _TOP:
        raise damaged()
    out, p = bytearray(), 8
    while len(out) <= size:
        t = d[p]
        p += 1
        if t >= 0x40:                           # short copy
            n, back = (t >> 5) + 1, ((t & 31) << 6 | d[p] >> 2) + 1
            lit = d[p] & 3
            p += 1
        elif t >= 0x10:                         # long copy, near or far
            top = 31 if t >= 0x20 else 7
            n = t & top
            if n == 0:
                n = top + 3 + d[p]
                p += 1
            elif n == 1:
                n = d[p] << 8 | d[p + 1]
                p += 2
            else:
                n += 2
            w = d[p] << 8 | d[p + 1]
            p += 2
            back, lit = (w >> 2) + 1, w & 3
            if t < 0x20:
                back += 0x4000 + ((t & 8) << 11)
        else:                                   # bytes as they are
            n = 0
            if t == 1:
                lit = d[p] << 8 | d[p + 1]
                p += 2
                if lit == 0:
                    break
            elif t == 0:
                lit = 18 + d[p]
                p += 1
            else:
                lit = t + 2
        if n:
            if back > len(out) or len(out) + n > size:
                raise damaged()
            at = len(out) - back
            if back >= n:
                out += out[at:at + n]
            else:
                out += (out[at:] * (n // back + 1))[:n]
        out += d[p:p + lit]
        p += lit
    if len(out) != size:
        raise damaged()
    return bytes(out)


def is_korf(head):
    return head[8:12] == b"\x02\x00\x00\x18" and head[23:27] == _HEAD


def chunks(path, want=None):
    """(type, version << 8 | sub-version, flags, offset, length) of each chunk."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if not is_korf(f.read(32)):
            raise damaged(os.path.basename(path))
        pos = 8
        while pos + 8 <= size:
            f.seek(pos)
            kind, ver, sub, flags, n = struct.unpack(">4BI", f.read(8))
            if pos + 8 + n > size:
                break
            if want is None or kind in want:
                yield kind, ver << 8 | sub, flags, pos + 8, n
            pos += 8 + n


def body(path, pos, n, flags):
    if n > _TOP:
        raise damaged(os.path.basename(path))
    with open(path, "rb") as f:
        f.seek(pos)
        d = f.read(n)
    try:
        return unpack(d) if flags & 0x20 else d
    except (IndexError, SoundSetError):
        raise damaged(os.path.basename(path))


def _name(raw):
    """Up to the first zero: what follows is left over from an older name."""
    s = raw.split(b"\0")[0].decode("cp1252", "replace")
    return " ".join("".join(c if c.isprintable() else " " for c in s).split())


def _s8(x):
    return x - 256 if x > 127 else x


class Bank(object):
    """The multisamples of a set and where their recordings lie."""

    # sizes of the four tables' rows, and of the name in the last one
    _SHAPES = ((59, 30, 8, 156, 16), (94, 40, 20, 166, 24))

    def __init__(self, ctx, kmp, pcms):
        found = [c for c in chunks(kmp, (0x07, 0x11))] if kmp else []
        self.multis, self.by_id, self.waves = [], {}, {}
        self._count, self._samples = (0, 0, 0, 0), {}
        self._b = b = body(kmp, found[0][3], found[0][4], found[0][2]) if found else b""
        if b:
            count = struct.unpack(">5H", b[:10])[1:]
            for shape in self._SHAPES:
                if 10 + sum(n * size for n, size in zip(count, shape)) == len(b):
                    break
            else:
                # Translators: a Korg sound set comes from a model whose files are laid out differently
                raise SoundSetError(_("This set was saved by a Korg model whose files Maqamusic "
                                      "does not know yet."), "unsupported")
            self._size, self._count, self._at = shape, count, [10]
            for n, size in zip(count, shape):
                self._at.append(self._at[-1] + n * size)
            for i in range(count[3]):
                r = self._row(3, i)
                self.multis.append(_name(r[2:2 + shape[4]]))
                if any(r[-8:]):
                    self.by_id.setdefault(r[-8:], i)
        for n, p in enumerate(pcms):
            ctx.step(n, len(pcms), os.path.basename(p))
            try:
                for _k, _v, flags, pos, size in chunks(p, (0x07, 0x12)):
                    if size >= 38:
                        with open(p, "rb") as f:
                            f.seek(pos)
                            self.waves.setdefault(f.read(8), (p, pos, size, flags))
            except SoundSetError as e:
                ctx.warn(str(e))

    def _row(self, table, i):
        if not 0 <= i < self._count[table]:
            raise damaged("RAM.KMP")
        a = self._at[table] + i * self._size[table]
        return self._b[a:a + self._size[table]]

    def wave(self, i):
        """(Sample, its partner's number or None) of recording i; None if absent."""
        if i >= self._count[1]:
            return None, None           # pointed at by a kit, but not saved with the set
        r = self._row(1, i)
        number, partner = struct.unpack(">HH", r[:4])
        if number == 0xFFFF or number >= self._count[0]:
            return None, None
        if number not in self._samples:
            id = self._row(0, number)[-15:-7]
            skip = 6 + (2 if self._size[1] == 40 else 0)
            self._samples[number] = self._read(id, _name(r[skip:skip + 16]))
        return self._samples[number], partner if partner != 0xFFFF else None

    def _read(self, id, name):
        if id not in self.waves:
            return None
        path, pos, size, flags = self.waves[id]
        with open(path, "rb") as f:
            f.seek(pos)
            h = f.read(min(size, 96))
        chans, bits, rate, frames = struct.unpack(">BBII", h[8:18])
        if flags & 0x20 or chans != 1 or bits not in (8, 16):
            # Translators: a recording in a keyboard sound set is packed in a way that is not known
            raise SoundSetError(_("The recordings in this set are compressed in a way only the "
                                  "Korg keyboard reads."), "unsupported")
        width = bits // 8
        head = 38 if size - 38 == frames * width else 70 if size - 70 == frames * width else \
            size - frames * width
        if not 38 <= head <= 96:
            head = 38
            frames = min(frames, (size - head) // width)
        ls, le = struct.unpack(">II", h[22:30] if head == 38 else h[head - 16:head - 8])
        # A recording without a loop still has one, a few frames long, at its end.
        loop = (ls, le) if ls < le <= frames and le - ls > 8 else None
        return Sample(path, pos + head, frames, rate, "s16be" if bits == 16 else "s8", 1, name, loop)

    def zones(self, multi, **kw):
        """Zones of a multisample, from the map that gives each key its row."""
        r = self._row(3, multi)
        n = self._size[4]
        first = int.from_bytes(r[2 + n:4 + n], "big")
        keys, out, k = r[4 + n:132 + n], [], 0
        while k < 128:
            end = k
            while end < 127 and keys[end + 1] == keys[k]:
                end += 1
            if keys[k] != 0xFF:
                wave, _on, _top, root, tune, level = struct.unpack(
                    ">HBBBbb", self._row(2, first + keys[k])[:7])
                s = self.wave(wave)[0] if wave != 0xFFFF else None
                if s is not None:
                    z = Zone(s, k, end, root & 127, **kw)
                    z.tune += tune
                    z.volume += level_db(level)
                    out.append(z)
            k = end + 1
        return out


def _seconds(t):
    """Korg counts envelope times from 0 to 99 and does not say how long they are;
    this curve (a third of a second at 45, a second at 55) is an estimate."""
    return 0.0 if t <= 0 else 10 ** ((min(t, 99) - 55) / 24.0)


def _db(level):
    return 20 * math.log10(max(1, level) / 127.0)


# version of a program chunk -> size of its header, size of an oscillator, where
# octave and tuning lie in it, and whether multisamples are named by their id
_PROGRAMS = {0x070000: (74, 152, 32, False), 0x070002: (76, 172, 50, True),
             0x070003: (77, 180, 58, True), 0x100000: (183, 177, 55, True),
             0x100100: (186, 179, 57, True)}
# drum kits: size of a sample's row
_KITS = {0x070002: 20, 0x070003: 20, 0x100000: 12, 0x100100: 20}


def _oscillator(bank, o, at, ids):
    """(zones, has it a part from the keyboard's own memory?)"""
    if ids:
        parts = [(o[a:a + 8],) + struct.unpack(">HBB", o[a + 8:a + 12]) for a in (0, 12)]
        delay, switch, low, high = o[24:28]
    else:
        parts = [(b"",) + struct.unpack(">HBB", o[a:a + 4]) for a in (0, 4)]
        delay, switch, low, high = o[8:12]
    octave, transpose, tune = struct.unpack(">bbh", o[at:at + 4])
    amp = o[-38]
    env = o[-26:-18]            # start level, attack time and level, decay, break, slope, sustain, release
    hold = min(env[4], env[6]) / 99.0
    zones, rom = [], False
    for n, (id, number, where, level) in enumerate(parts):
        lo, hi = (max(low, switch), high) if n == 0 else (low, min(high, switch - 1))
        if lo > hi or level == 0 or amp == 0:
            continue
        if where != 1:
            rom = True
            continue
        multi = bank.by_id.get(id, number & 0x7FFF)
        if multi >= len(bank.multis):
            continue
        for z in bank.zones(multi, lovel=lo, hivel=hi, tune=octave * 1200.0 + transpose * 100 + tune,
                            volume=_db(level) + _db(amp), pan=max(-1.0, min(1.0, (o[-3] - 64) / 63.0)),
                            attack=0.0 if env[0] >= 90 else _seconds(env[1]),
                            decay=_seconds(env[3]) + _seconds(env[5]) if hold < 1 else 0.0,
                            sustain=min(1.0, hold), release=min(6.0, max(0.05, _seconds(env[7])))):
            if delay >= 0x61:
                continue            # sounds when the key is let go
            if number & 0x8000:
                s = z.sample
                z.sample = Sample(s.path, s.pos, s.frames, s.rate, s.enc, 1, s.name, None, reverse=True)
            zones.append(z)
    return zones, rom


def _kit(bank, b, at, row):
    """Zones of a drum kit: a row for each key, then the samples they share."""
    zones, rom = [], False
    names = at + 128 * 18
    total = int.from_bytes(b[names:names + 2], "big") & 0x7FFF
    if names + 2 + total * row != len(b):
        raise damaged()
    for key in range(128):
        k = b[at + key * 18:at + key * 18 + 18]
        first, layers = struct.unpack(">HB", k[:3])
        low = 1
        for n in range(min(layers, 8)):
            high = k[9 + n] if n < layers - 1 else 127
            if first + n >= total:
                break
            e = b[names + 2 + (first + n) * row:][:row]
            where, _x, number, level, transpose, tune, _attack, decay = struct.unpack(">BBHbbbbb", e[:9])
            if high >= low:
                if where != 1:
                    rom = True
                elif level > -99:
                    s, partner = bank.wave(number)
                    pan = (k[3] - 64) / 63.0
                    sides = [(s, pan)]
                    if partner is not None and partner != number:
                        other = bank.wave(partner)[0]
                        side = -1.0 if number < partner else 1.0
                        sides = [(s, side), (other, -side)]
                    for s, p in sides:
                        if s is not None:
                            zones.append(Zone(
                                s, key, key, key, lovel=low, hivel=high, keytrack=0,
                                tune=transpose * 100.0 + tune, volume=level_db(level) - 6,
                                pan=max(-1.0, min(1.0, p)), group=k[7], release=0.3 + max(0, decay) / 20.0,
                                loop="sample" if k[8] & 8 else "one_shot"))
            low = high + 1
    return zones, rom


def _program(bank, kind, b, version):
    """(zones, is part of it missing?)"""
    head, size, at, ids = _PROGRAMS[version]
    if kind == "kit":
        if version not in _KITS:
            return _old_kit(bank, b, head + size)
        return _kit(bank, b, head + size, _KITS[version])
    if (len(b) - head) % size or not 1 <= (len(b) - head) // size <= 32:
        raise damaged()
    zones, rom = [], False
    for p in range(head, len(b), size):
        more, missing = _oscillator(bank, b[p:p + size], at, ids)
        zones.append(more)
        rom = rom or missing
    return zones, rom


def _old_kit(bank, b, at):
    """The first layout: two samples in the row of each key."""
    if len(b) != at + 128 * 32:
        raise damaged()
    zones, rom = [], False
    for key in range(128):
        k = b[at + key * 32:at + key * 32 + 32]
        split = k[30]
        for n, (lo, hi) in enumerate(((max(1, split), 127), (1, split - 1))):
            where, _x, number, level, transpose, tune = struct.unpack(">BBHbbb", k[n * 12:n * 12 + 7])
            if lo > hi:
                continue
            if where != 1:
                rom = True
                continue
            s = bank.wave(number)[0]
            if s is not None:
                zones.append(Zone(s, key, key, key, lovel=lo, hivel=hi, keytrack=0,
                                  tune=transpose * 100.0 + tune, volume=level_db(level) - 6,
                                  pan=max(-1.0, min(1.0, (k[24] - 64) / 63.0)), group=k[28],
                                  loop="one_shot"))
    return zones, rom


def _rom():
    return _("This sound only uses recordings built into the Korg keyboard, so there is "
             "nothing here to play.")


def items(ctx, path, files):
    """Programs and kits of a .SET; what only the keyboard has says so."""
    from . import korgstyle         # which reads its chunks with the functions above
    here = {}
    for f in files:
        here.setdefault(os.path.splitext(f)[1].lower(), []).append(f)
    kmps = [f for f in here.get(".kmp", ()) if _is(f)]
    pcms = [f for f in here.get(".pcm", ()) if _is(f)]
    unreadable = None
    try:
        bank = Bank(ctx, kmps[0] if kmps else None, pcms)
    except SoundSetError as e:
        unreadable = e
        ctx.warn(str(e))
        bank = Bank(ctx, None, ())
    out, used, own = [], set(), {}
    pcgs = [f for f in here.get(".pcg", ()) if _is(f)]
    for f in pcgs:
        kit = "dk" in os.path.basename(f).lower()
        n, rows = 0, b""
        for typ, version, flags, pos, size in chunks(f, (0x05, 0x07, 0x10)):
            if typ == 0x05:                     # the names, and each sound's place in the keyboard
                rows = body(f, pos, size, flags)
                continue
            row = rows[n * 24 + 18:n * 24 + 21]
            n += 1
            ctx.step(n, n + 1, os.path.basename(f))
            kind, problem, details = "kit" if kit else "program", "", ""
            name = os.path.basename(f)
            key = typ << 16 | version
            try:
                b = body(f, pos, size, flags)
                skip = 2 if typ == 0x10 else 0
                name = _name(b[skip:skip + 16]) or name
                if key not in _PROGRAMS:
                    raise SoundSetError(_("This set was saved by a Korg model whose files "
                                          "Maqamusic does not know yet."), "unsupported")
                zones, rom = _program(bank, kind, b, key)
                flat = zones if kind == "kit" else [z for layer in zones for z in layer]
                if not flat:
                    raise unreadable or SoundSetError(_rom(), "rom_only")
                used.update(z.sample.key for z in flat)
                if len(row) == 3 and row[1] in (9, 10, 11):
                    own[kit, 64 if row[1] == 11 else 55 + row[1], row[2]] = "pcg:%s/%d" % (
                        os.path.basename(f), n)
                details = _("{n} samples").format(n=len({z.sample.key for z in flat}))
            except SoundSetError as e:
                problem = str(e)
            except (struct.error, IndexError):
                problem = str(damaged(name))
            out.append(Item(kind, name, "pcg:%s/%d" % (os.path.basename(f), n),
                            _loader(bank, f, pos, size, flags, kind, key, name), problem, details))
    for f in here.get(".sty", ()):
        if _is(f):
            try:
                out += korgstyle.items(ctx, f, own)
            except (SoundSetError, struct.error, IndexError) as e:
                ctx.warn(str(e) if isinstance(e, SoundSetError) else str(damaged(os.path.basename(f))))
    # Recordings no program of the set uses can still be played as they are.
    for i, name in enumerate(bank.multis):
        try:
            zones = bank.zones(i)
        except SoundSetError as e:
            ctx.warn(str(e))
            continue
        if zones and not all(z.sample.key in used for z in zones):
            def load(i=i, name=name):
                return Program(name, [Layer(bank.zones(i))])
            out.append(Item("program", name or "RAM %d" % (i + 1), "multi:%d" % i, load,
                            details=_("{n} samples").format(n=len({z.sample.key for z in zones}))))
    return out


def _is(path):
    try:
        with open(path, "rb") as f:
            return is_korf(f.read(32))
    except OSError:
        return False


def _loader(bank, path, pos, size, flags, kind, key, name):
    def load():
        zones, rom = _program(bank, kind, body(path, pos, size, flags), key)
        notes = [_("Part of this sound uses recordings built into the Korg keyboard, "
                   "which are not in the file.")] if rom else []
        layers = [Layer(zones)] if kind == "kit" else [Layer(z) for z in zones if z]
        return Program(name, layers, kind == "kit", notes)
    return load
