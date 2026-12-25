# -*- coding: utf-8 -*-
import random
import struct
import zipfile

import pytest

import soundsets
from soundsets import korgpa
from test_soundsets_core import F, SR, cents, mutate, pcm, pitch, play, survive


def pack(data):
    """The format's own compression, simply: runs of bytes and long repeats."""
    out, i, plain = bytearray(b"OC31" + struct.pack("<I", len(data))), 0, bytearray()

    def flush():
        n = len(plain)
        if not n:
            return
        if n <= 3:
            out.extend(b"\x01" + struct.pack(">H", n))
        elif 4 <= n <= 17:
            out.append(n - 2)
        elif n <= 273:
            out.extend((0, n - 18))
        else:
            out.extend(b"\x01" + struct.pack(">H", n))
        out.extend(plain)
        plain.clear()
    while i < len(data):
        n = 0
        while i and i + n < len(data) and data[i + n] == data[i - 1] and n < 60000:
            n += 1
        if n >= 4:
            flush()
            if n <= 8:
                out.extend((n - 1 << 5, 0))             # one back, nothing after
            elif n <= 33:
                out.extend((0x20 | n - 2, 0, 0))
            elif n < 290:
                out.extend((0x20, n - 34, 0, 0))
            else:
                out.extend(b"\x21" + struct.pack(">HH", n, 0))
            i += n
            continue
        plain.append(data[i])
        i += 1
    flush()
    sums = 0
    out += b"\x01\0\0"
    for c in data:
        sums ^= c
    return bytes(out) + bytes((sums,))


def chunk(kind, ver, sub, body, packed=False):
    if packed:
        body = pack(body)
    return struct.pack(">4BI", kind, ver, sub, 0x38 if packed else 0x18, len(body)) + body


def korf(*chunks):
    b = chunk(2, 0, 0, b"\x0b" + bytes(6) + b"KORF\0") + b"".join(chunks)
    return b"\x01\0\x01\x14" + struct.pack(">I", len(b)) + b


IDS = [bytes((1, 0xD8, n, 0, 0, 0, 0, 9)) for n in range(4)]
MULTI = bytes((1, 0x5F, 7, 7, 7, 7, 7, 7))


def kmp():
    """Three recordings; one multisample: keys 0-70 the first, 71-127 the second."""
    waves = b"".join(bytes(44) + IDS[n] + bytes(7) for n in range(3))
    objects = b"".join(struct.pack(">HHBB", n, 0xFFFF, 0x81, 255) + b"wave".ljust(16, b" ") + IDS[n]
                       for n in range(3))
    rows = struct.pack(">HBBBbbB", 0, 1, 70, 69, 0, 0, 0) + struct.pack(">HBBBbbB", 1, 1, 127, 81, -50, 0, 0)
    multi = b"\x80\x01" + b"Oud\0left over  ".ljust(16) + bytes(2) + bytes(71) + b"\1" * 50 + b"\xff" * 7 + MULTI
    return struct.pack(">5H", 3, 3, 3, 2, 1) + waves + objects + rows + multi


def wave(n, f):
    return IDS[n] + struct.pack(">BBII5I", 1, 16, SR, 5000, 0, 0, 5000, 4999, 0) + pcm(5000, f)


def oscillator(where=1, low=1, high=127, octave=0, tune=0, pan=64, number=0, id=MULTI):
    o = bytearray(172)
    o[:12] = id + struct.pack(">HBB", number, where, 127)
    o[24:28] = 0, 1, low, high
    o[50:54] = struct.pack(">bbh", octave, 0, tune)
    o[-38] = 127
    o[-26:-18] = 0, 0, 99, 0, 99, 0, 99, 10
    o[-3] = pan
    return bytes(o)


def program(name, *osc):
    return name.encode().ljust(16) + bytes(60) + b"".join(osc)


def kit():
    keys = bytearray()
    for k in range(128):
        two = k == 36
        keys += struct.pack(">HBB", 1 if k > 36 else 0, 2 if two else 1, 64) + bytes((0, 0, 0, 1 if k == 42 else 0, 5))
        keys += bytes((60 if two else 127,)) + b"\x7f" * 7 + b"\0"
    rows = [(0, 0, 0), (1, 2, 30), (0, 2, 0)]
    return program("Takht kit", oscillator()) + bytes(keys) + struct.pack(">H", 0x8000 | len(rows)) + b"".join(
        struct.pack(">BBHbbbbbbbb", where, 0, n, 0, 0, tune, 0, 0, 0, 0, 0) + IDS[n] for where, n, tune in rows)


def make_set(folder, packed=True):
    for d in ("MULTISMP", "PCM", "SOUND"):
        (folder / d).mkdir(parents=True)
    (folder / "MULTISMP" / "RAM.KMP").write_bytes(korf(chunk(7, 0, 3, kmp(), packed)))
    (folder / "PCM" / "RAM01.PCM").write_bytes(korf(chunk(7, 0, 2, wave(0, F)), chunk(7, 0, 2, wave(1, 2 * F))))
    (folder / "PCM" / "RAM02.PCM").write_bytes(korf(chunk(7, 0, 2, wave(2, 3 * F))))
    (folder / "SOUND" / "USER01.PCG").write_bytes(korf(
        chunk(7, 0, 2, program("Oud Riad", oscillator(high=100, tune=-7), oscillator(low=101, octave=1, pan=127)), packed),
        chunk(7, 0, 2, program("Factory", oscillator(where=0, id=bytes(8)))),
        chunk(9, 9, 9, bytes(300))))
    (folder / "SOUND" / "USERDK.PCG").write_bytes(korf(chunk(7, 0, 2, kit(), packed)))
    return folder


@pytest.mark.parametrize("packed", (False, True))
def test_a_set_becomes_playable_sounds(tmp_path, packed):
    s = soundsets.open(str(make_set(tmp_path / "Riad.SET", packed)))
    assert (s.name, s.format) == ("Riad", "korg_pa")
    oud, rom, drums = s.items
    assert (oud.name, oud.kind, oud.problem) == ("Oud Riad", "program", "")
    assert "built into" in rom.problem and rom.name == "Factory"
    zones = list(s.program(oud).zones())
    assert [(z.lokey, z.hikey, z.root, z.lovel, z.hivel) for z in zones] == [
        (0, 70, 69, 1, 100), (71, 120, 81, 1, 100), (0, 70, 69, 101, 127), (71, 120, 81, 101, 127)]
    assert [z.tune for z in zones] == [-7, -57, 1200, 1150] and zones[2].pan == 1.0
    left = play(s.export_sfz(oud), 69.5)[0]
    assert abs(cents(pitch(left), 441 * 2 ** ((50 - 7) / 1200))) < 1


def test_a_drum_kit(tmp_path):
    s = soundsets.open(str(make_set(tmp_path / "Riad.SET")))
    z = {(z.lokey, z.hivel): z for z in s.program(s.items[2]).zones()}
    assert s.items[2].kind == "kit"
    # key 36 has two samples by velocity, the first from the keyboard's memory
    assert (36, 60) not in z and z[36, 127].lovel == 61 and z[36, 127].tune == 30
    assert z[42, 127].group == 1 and z[42, 127].keytrack == 0
    assert (35, 127) not in z


def test_a_zipped_set(tmp_path):
    make_set(tmp_path / "Riad.SET")
    with zipfile.ZipFile(tmp_path / "Riad.zip", "w") as f:
        for p in (tmp_path / "Riad.SET").rglob("*.*"):
            if p.is_file():
                f.write(p, p.relative_to(tmp_path))
    assert soundsets.detect(str(tmp_path / "Riad.zip")) == ("korg_pa", "")
    with soundsets.open(str(tmp_path / "Riad.zip")) as s:
        assert s.export_sf2(s.items[0])


def test_unpacking_every_kind_of_run():
    rng = random.Random(3)
    for n in (1, 2, 3, 4, 17, 18, 272, 274, 9000):
        data = bytes(rng.randrange(256) for _i in range(n)) + b"\7" * n + b"end"
        assert korgpa.unpack(pack(data)) == data
    # a far copy: 0x11 0x0005, 16384 + 1 back
    data = bytes(rng.randrange(256) for _i in range(16385))
    raw = pack(data)[:-4] + b"\x11\0\x05\0\0" + b"\x01\0\0\0"
    raw = raw[:4] + struct.pack("<I", 16390) + raw[8:]
    assert korgpa.unpack(raw) == data + data[:5]


def test_a_newer_model_is_named_not_guessed(tmp_path):
    d = make_set(tmp_path / "New.SET")
    (d / "MULTISMP" / "RAM.KMP").write_bytes(korf(chunk(7, 0, 9, kmp() + b"more")))
    s = soundsets.open(str(d))
    assert any("does not know yet" in w for w in s.warnings)


def test_damaged_sets_never_crash(tmp_path):
    d, rng = make_set(tmp_path / "Riad.SET"), random.Random(11)
    files = [p for p in d.rglob("*.*") if p.is_file()]
    good = {p: p.read_bytes() for p in files}
    for _i in range(150):
        p = rng.choice(files)
        p.write_bytes(mutate(good[p], rng))
        survive(d)
        p.write_bytes(good[p])


def test_damaged_packing_never_crashes():
    rng = random.Random(12)
    good = pack(kmp())
    for _i in range(2000):
        try:
            korgpa.unpack(mutate(good, rng))
        except (soundsets.SoundSetError, IndexError):
            pass


# ---- styles ----

def ticks(n):
    out = [n & 127 | 128]
    while n > 127:
        n >>= 7
        out.insert(0, n & 127 | 128)
    return bytes(out)


def phrase(notes, end, tail=b""):
    """notes: (tick, length, key); every one at velocity 100."""
    ev = sorted([(t, 1, k) for t, _n, k in notes] + [(t + n, 0, k) for t, n, k in notes])
    b, now = b"", 0
    for t, on, k in ev:
        if t > now:
            b += ticks(t - now)
        now = t
        b += bytes((on, k, (100 if on else 64) | 128))
    b += (ticks(end - now) if end > now else b"") + b"\x09\x2f\0\0"
    return struct.pack(">II", end, len(b)) + b + tail


def plan(starts, end, parts):
    b = b"".join(bytes((9, 0x7E, 0, 4, 3, i, 0, 0)) for i in starts) + ticks(end) + b"\x09\x2f\0\0"
    return struct.pack(">II", end, len(b)) + b + bytes((len(parts),)) + b"".join(
        bytes((0 if p < 2 else 1 if p == 2 else 2, p)) for p in parts)


def style_bank(packed=True):
    """Variation 1 with a phrase of its own for minor chords, then a fill."""
    pool = [chunk(2, 0, 0, phrase([(0, 96, 36)], 1536)),
            chunk(3, 0, 0, phrase([(0, 384, 45)], 1536, bytes((7, 9)))),            # in A minor
            chunk(4, 0, 0, phrase([(384, 96, k) for k in (57, 60, 64)], 1536, bytes((7, 9)))),
            chunk(4, 0, 0, phrase([(768, 96, 61), (768, 96, 65)], 1536, bytes((0, 1))))]    # in D flat
    pool = [bytes(p[:3]) + b"\x08" + p[4:] for p in pool]

    def leaf(kind, b):
        return bytes((kind, 0, 0, 8)) + struct.pack(">I", len(b)) + b

    def branch(kind, *kids):
        return bytes((kind, 0, 0, 0)) + struct.pack(">I", len(b"".join(kids))) + b"".join(kids)
    refs = [1, 2, 3, 1, 4, 1]
    table = bytes((0,) * 7 + (1,) * 5 + (0,) * 12)
    sounds = b"".join(bytes(x) + b"\x15\x6c" for x in (
        (127, 120, 64, 0), (100, 120, 0, 0), (100, 121, 0, 33), (90, 121, 64, 0),
        (90, 121, 0, 0), (90, 121, 0, 0), (90, 121, 0, 0), (90, 121, 0, 0)))
    tree = branch(1, leaf(1, b"\x06Maqsum\xaa\xa0\xf8" + bytes((0, 0b1000001, 1))),
                  branch(2, leaf(1, struct.pack(">HH6H", 4, 6, *refs)), *pool),
                  branch(3, leaf(1, bytes((3, 0x22, 24)) + table + b"\2"), leaf(2, sounds),
                         leaf(3, plan((0, 1, 2), 1536, (0, 2, 3))), leaf(3, plan((0, 1), 1536, (0, 3)))),
                  branch(3, leaf(1, bytes((1, 0x22, 24)) + bytes(25)), leaf(2, sounds),
                         leaf(3, plan((0,), 1536, (0,)))))
    tree = tree.replace(b"\xaa\xa0\xf8" + bytes((0, 0b1000001, 1)), b"\xaa\xa0\xf8\0" + bytes((0b1000001, 1)))
    names = b"Maqsum Riad".ljust(18, b"\0") + bytes((2, 0x12, 0, 0, 0, 0)) + \
        b"Maqsum Riad".ljust(18, b"\0") + bytes((7, 0x12, 0, 0, 3, 0))
    return korf(chunk(5, 0, 0, names), chunk(6, 0, 0, tree, packed),
                chunk(9, 0, 3, bytes(25) + bytes((96,)) + bytes(50), packed))


def with_style(folder):
    d = make_set(folder)
    (d / "STYLE").mkdir()
    (d / "STYLE" / "USER01.STY").write_bytes(style_bank())
    b = korf(chunk(5, 0, 0, b"Oud Riad".ljust(18, b"\0") + bytes((4, 9, 0, 0, 2, 0))),
             chunk(7, 0, 2, program("Oud Riad", oscillator())))
    (d / "SOUND" / "USER01.PCG").write_bytes(b)
    return d


def test_a_style_follows_chords_from_the_chord_it_was_recorded_on(tmp_path):
    s = soundsets.open(str(with_style(tmp_path / "Riad.SET")))
    item = next(i for i in s.items if i.kind == "style")
    y = s.style(item)
    assert (y.name, y.tempo, y.meter) == ("Maqsum Riad", 96.0, (4, 4))
    assert [(x.name, x.kind, x.letter, x.length) for x in y.sections] == [
        ("Variation 1", "main", "A", 4.0), ("Fill 1", "fill", "A", 4.0)]
    main = y.sections[0]
    assert main.channels[0].drums and main.channels[2].part == "bass"
    assert main.channels[3].item == s.items[0].id           # the oud saved in the same set

    def keys(ch, **kw):
        return sorted(n[3] for n in y.render(main, **kw) if n[2] == ch)
    # recorded on A minor, played on C major: C E G
    assert [k % 12 for k in keys(2)] == [0] and {k % 12 for k in keys(3)} == {0, 4, 7}
    # a minor chord has the other phrase, recorded on D flat: its root and third
    assert keys(2, root=9, chord="min") == []
    assert {k % 12 for k in keys(3, root=9, chord="min")} == {9, 0}
    assert keys(0, root=9, chord="min") == [36]


def test_damaged_style_banks_never_crash(tmp_path):
    d, rng = with_style(tmp_path / "Riad.SET"), random.Random(21)
    for packed in (False, True):
        good = style_bank(packed)
        for _i in range(150):
            (d / "STYLE" / "USER01.STY").write_bytes(mutate(good, rng))
            survive(d)
