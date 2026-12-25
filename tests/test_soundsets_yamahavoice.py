# -*- coding: utf-8 -*-
import random
import struct

import pytest

import soundsets
from test_soundsets_core import F, SR, cache, cents, mutate, pcm, pitch, play, survive  # noqa: F401
from test_soundsets_style import make_style


def ch(tag, body):
    return tag + struct.pack(">I", len(body)) + body


def zone(low, high, root, frames, semis=0, part=0, chans=1, loop=None):
    z = bytearray(76)
    z[8:12] = high, low, 127, 1
    z[13] = 64
    z[16:20] = root, semis & 127, part, chans
    z[24:44] = struct.pack(">5I", SR, 0, loop or 0, frames - 1, frames)
    z[45] = 0 if loop is not None else 1
    return bytes(z)


def key_map(number, zones):
    n = len(zones)
    at = 4 + 4 * n
    rows = b"".join(struct.pack(">I", at + 76 * k) for k in range(n)) + b"".join(zones)
    return ch(b"VWIF", struct.pack(">IBBHI", 12, number, n, 0xFFFF, len(rows) + 4) + struct.pack(">I", n - 1) + rows)


def recording(data):
    return ch(b"VWDT", struct.pack(">II8x", 16, len(data)) + data)


def element(bank=b"\x3f\x7e", number=0, level=127, shift=0, vlow=1, vhigh=127, low=0, high=127):
    e = bytearray(129)
    e[:2] = bank
    e[3] = number
    e[8:12] = level, 64, 64 + shift, 64
    e[16:20] = high, low, vhigh, vlow
    return bytes(e)


def head(name):
    return ch(b"XVHD", b"Tyros4".ljust(80, b"\0")) + ch(b"VVST", name.encode().ljust(80, b"\0"))


def voice():
    empty = element(b"\x3f\x3f")
    return (head("Oud Riad") +
            ch(b"VTVC", bytes(10) + element(vhigh=99) + element(number=1, vlow=100, shift=-12) +
               element(b"\x68\x01") + empty * 5) +
            key_map(0, [zone(0, 70, 69, 5000, loop=0), zone(71, 127, 69, 5000, 1, 64, loop=0)]) +
            key_map(1, [zone(0, 127, 69, 5000, chans=2, loop=0)]) +
            recording(pcm(5000, F)) + recording(pcm(5000, F)) + recording(pcm(5000, F) + pcm(5000, 2 * F)))


def kit():
    def row(bank, key, level=127, group=0, pan=64, coarse=64):
        r = bytearray(24)
        r[:2] = bank
        r[3] = key
        r[8:13] = coarse, 64, level, group, pan
        return bytes(r)
    rows = [row(b"\x3f\x3f", 0)] * 79
    rows[36 - 13] = row(b"\x3e\x7e", 36, pan=1)
    rows[42 - 13] = row(b"\x3e\x7e", 42, group=1, coarse=66)
    rows[43 - 13] = row(b"\x7f\x00", 43)
    return (head("Takht kit") + ch(b"VTVD", bytes(8) + b"".join(rows)) +
            key_map(36 - 13, [zone(0, 127, 60, 3000)]) + key_map(42 - 13, [zone(0, 127, 60, 3000, 1, 60)]) +
            recording(pcm(3000)) + recording(pcm(3000)))


def test_a_voice_with_its_own_recordings(tmp_path):
    (tmp_path / "Oud Riad.S428.UVN").write_bytes(voice())
    s = soundsets.open(str(tmp_path / "Oud Riad.S428.UVN"))
    assert (s.format, s.items[0].name, s.items[0].kind) == ("yamaha_voice", "Oud Riad", "program")
    p = s.program(s.items[0])
    assert len(p.notes) == 1                    # one element is the keyboard's own
    assert [(z.lokey, z.hikey, z.lovel, z.hivel, z.tune, z.pan) for z in p.zones()] == [
        (0, 70, 1, 99, 0, 0), (71, 127, 1, 99, 150, 0),
        (0, 127, 100, 127, -1200, -1), (0, 127, 100, 127, -1200, 1)]
    left, right = play(s.export_sfz(s.items[0]), 69)
    assert abs(cents(pitch(left), 220.5)) < 1 and abs(cents(pitch(right), 441)) < 1


def test_a_drum_kit(tmp_path):
    (tmp_path / "Takht.UVD").write_bytes(kit())
    s = soundsets.open(str(tmp_path / "Takht.UVD"))
    assert s.items[0].kind == "kit"
    kick, hat = s.program(s.items[0]).zones()
    assert (kick.lokey, kick.pan, kick.loop) == (36, -1.0, "one_shot")
    assert (hat.lokey, hat.group, round(hat.tune, 1)) == (42, 1, 346.9)


def test_a_folder_a_library_and_a_voice_without_sound(tmp_path):
    (tmp_path / "Oud.UVN").write_bytes(voice())
    (tmp_path / "Rom.UVN").write_bytes(head("Qanun") + ch(b"VTVC", bytes(10) + element(b"\x68\x01") * 8))
    (tmp_path / "Maqsum.sty").write_bytes(
        make_style().replace(bytes((0xCA, 33)), bytes((0xCA, 0))).replace(
            bytes((0xBA, 7, 90)), bytes((0xBA, 0, 63))))
    (tmp_path / "All.UVI").write_bytes(b"[Voice]\nName=Oud\nLinkRel=OUD.uvn\n")
    s = soundsets.open(str(tmp_path))
    assert [(i.name, i.kind, bool(i.problem)) for i in s.items] == [
        ("Oud Riad", "program", False), ("Qanun", "program", True), ("Maqsum", "style", False)]
    # the bass of the style was made for the voice in slot 0
    assert s.style(s.items[2]).channels[10].item == s.items[0].id
    assert [i.name for i in soundsets.open(str(tmp_path / "All.UVI")).items] == ["Oud Riad"]


@pytest.mark.parametrize("name, code", (("Pack.cpf", "protected"), ("Pack.cpi", "protected"),
                                        ("Oud.vce", "rom_only"), ("Pack.yep", "unsupported")))
def test_what_cannot_be_read_says_why(tmp_path, name, code):
    (tmp_path / name).write_bytes(b"something inside")
    assert soundsets.detect(str(tmp_path / name))[0] == ""
    with pytest.raises(soundsets.SoundSetError) as e:
        soundsets.open(str(tmp_path / name))
    assert e.value.code == code and name in str(e.value)


def test_damaged_voices_never_crash(tmp_path):
    rng = random.Random(31)
    for good in (voice(), kit()):
        for _i in range(200):
            (tmp_path / "x.uvn").write_bytes(mutate(good, rng))
            survive(tmp_path / "x.uvn")
