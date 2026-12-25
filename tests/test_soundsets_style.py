# -*- coding: utf-8 -*-
import random
import struct

import pytest

import soundsets
from soundsets import style as st
from test_soundsets_core import mutate, survive

ALL = (0x03FFFFFFFF | 1 << 34).to_bytes(5, "big")


def ch(tag, body):
    return tag + struct.pack(">I", len(body)) + body


def var(n):
    out = [n & 127]
    while n > 127:
        n >>= 7
        out.insert(0, n & 127 | 128)
    return bytes(out)


def ctab(src, dst, ntr, ntt, chords=ALL, high=6, low=0, top=127, roots=0xFFF, source=(0, 2)):
    return ch(b"Ctab", bytes((src,)) + b"Part    " + bytes((dst, 0)) + roots.to_bytes(2, "big") + chords +
              bytes((*source, ntr, ntt, high, low, top, 0, 0)))


def make_style(casm=True, tables=None):
    """Two sections of one 4/4 bar: kick, bass C, a CMaj7 chord, a phrase."""
    div, ev = 480, []

    def meta(t, kind, body):
        ev.append((t, 0, b"\xff" + bytes((kind,)) + var(len(body)) + body))

    def note(t, n, c, key, vel=100):
        ev.append((t, 2, bytes((0x90 | c, key, vel))))
        ev.append((t + n, 1, bytes((0x80 | c, key, 0))))
    meta(0, 0x51, (500000).to_bytes(3, "big"))
    meta(0, 0x58, bytes((4, 2, 24, 8)))
    meta(0, 6, b"SFF1")
    meta(0, 6, b"SInt")
    ev.append((10, 1, bytes((0xB9, 0, 127))))
    ev.append((10, 1, bytes((0xBA, 7, 90))))
    ev.append((10, 1, bytes((0xCA, 33))))
    for n, name in enumerate((b"Main A", b"Fill In AA", b"Ending A")):
        at = 1920 * (n + 1)
        meta(at, 6, name)
        note(at, 240, 9, 36)
        note(at, 480, 10, 36)
        for k in (60, 64, 67, 71):
            note(at + 960, 480, 11, k)
        note(at + 480, 240, 14, 74)
    meta(1920 * 4 - 5, 0x2F, b"")
    ev.sort(key=lambda e: e[:2])
    body, last = b"", 0
    for t, _o, b in ev:
        body += var(t - last) + b
        last = t
    data = ch(b"MThd", struct.pack(">HHH", 0, 1, div)) + ch(b"MTrk", body)
    if casm:
        tables = tables or (ctab(9, 9, 1, 0) + ctab(10, 10, 0, 3) + ctab(11, 11, 1, 2) +
                            ctab(14, 14, 0, 1))
        data += ch(b"CASM", ch(b"CSEG", ch(b"Sdec", b"Main A,Fill In AA,Ending A") + tables))
    return data


@pytest.fixture
def load(tmp_path):
    def go(data, name="Maqsum.sty"):
        (tmp_path / name).write_bytes(data)
        s = soundsets.open(str(tmp_path / name))
        assert s.format == "yamaha_style"
        return s.style(s.items[0])
    return go


def keys(style, section, ch, **kw):
    return sorted(k for _b, _l, c, k, _v in style.render(section, **kw) if c == ch)


@pytest.mark.parametrize("casm", (True, False))
def test_sections_channels_and_chords(load, casm):
    s = load(make_style(casm))
    assert (s.name, s.tempo, s.meter) == ("Maqsum", 120.0, (4, 4))
    assert [(x.name, x.kind, x.letter, x.length) for x in s.sections] == [
        ("Main A", "main", "A", 4.0), ("Fill In AA", "fill", "A", 4.0), ("Ending A", "ending", "A", 4.0)]
    m = s.sections[0]
    assert m.channels[9].drums and m.channels[10].part == "bass"
    assert (m.channels[10].program, m.channels[10].volume) == (33, 90)
    assert keys(s, m, 9, root=2, chord="min") == [36]           # drums never move
    assert keys(s, m, 10, root=2, chord="min") == [38]
    assert keys(s, m, 10, root=9, chord="min") == [33]          # above the high key: an octave down
    # C E G B over D minor 7: the nearest D F A C
    assert keys(s, m, 11, root=2, chord="m7") == [62, 65, 69, 72]
    assert keys(s, m, 11, root=0, chord="7") == [60, 64, 67, 70]
    assert set(k % 12 for k in keys(s, m, 11, root=7, chord="maj")) == {7, 11, 2}
    assert keys(s, m, 14, root=2, chord="min") == [76]          # the second degree


def test_mutes_limits_and_the_bass_note(load):
    minor_only = (1 << 8).to_bytes(5, "big")
    s = load(make_style(tables=ctab(9, 9, 1, 0) + ctab(10, 10, 0, 3, low=40, top=60) +
                        ctab(11, 11, 1, 2, chords=minor_only) + ctab(14, 14, 0, 1, roots=1 << 2)))
    m = s.sections[0]
    assert keys(s, m, 11, root=0, chord="maj") == [] and keys(s, m, 11, root=0, chord="min")
    assert keys(s, m, 14, root=2) and not keys(s, m, 14, root=4)
    assert keys(s, m, 10, root=0) == [48]
    assert keys(s, m, 10, root=0, chord="maj", bass=7) == [43]


def test_the_newer_table_and_the_minor_tables(load):
    sub = bytes((0, 5, 11, 0, 127, 0))
    b = bytes((14,)) + b"Part    " + bytes((14, 0)) + b"\x0f\xff" + ALL + bytes((0, 2, 0, 127)) + sub * 3 + bytes(7)
    s = load(make_style(tables=ch(b"Ctb2", b)))
    r = s.sections[0].channels[14].rule
    assert r.table == st.HARMONIC
    assert [r.move(k, 0, st.CHORDS.index("min")) for k in (60, 62, 64, 69, 71)] == [60, 62, 63, 68, 71]


def test_every_chord_and_root_stays_on_the_keyboard():
    for table in range(8):
        for fixed in (False, True):
            r = st.Rule(fixed, table, low_note=30, high_note=90)
            for chord in range(len(st.CHORDS)):
                for root in range(12):
                    assert all(30 <= r.move(k, root, chord, 3) <= 90
                               for k in range(36, 84)) or (table == st.BYPASS and fixed)


def test_a_style_and_an_instrument_are_not_confused(tmp_path):
    (tmp_path / "a.sty").write_bytes(make_style())
    s = soundsets.open(str(tmp_path / "a.sty"))
    with pytest.raises(soundsets.SoundSetError):
        s.export_sfz(s.items[0])


def test_damaged_styles_never_crash(tmp_path):
    rng, good = random.Random(9), make_style()
    for _i in range(500):
        (tmp_path / "a.sty").write_bytes(mutate(good, rng))
        survive(tmp_path / "a.sty")
