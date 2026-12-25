# -*- coding: utf-8 -*-
import array
import ctypes.util
import math
import os
import random
import struct
import zipfile

import pytest

import sfzengine
import soundsets
from audio_util import SR
from soundsets import model

F = SR / 100.0


def cents(a, b):
    return 1200 * math.log2(a / b)


def pcm(n=5000, f=F, amp=0.4, order=">"):
    a = array.array("h", (int(32767 * amp * math.sin(2 * math.pi * f * i / SR)) for i in range(n)))
    if order == ">":
        a.byteswap()
    return a.tobytes()


def ch(tag, body):
    return tag + struct.pack(">I", len(body)) + body


def ksf(name="s", n=5000, loop=(0, 4999), attr=0, f=F):
    return (ch(b"SMP1", name.encode().ljust(16, b"\0") + struct.pack(">4I", 0, 0, *loop)) +
            ch(b"SMD1", struct.pack(">IBbBBI", SR, attr, 0, 1, 16, n) + pcm(n, f)))


def kmp(name, rows):
    """rows: (root, top, tune, level, file)"""
    return (ch(b"MSP1", name.encode().ljust(16, b"\0") + bytes((len(rows), 0))) +
            ch(b"RLP1", b"".join(struct.pack(">BBbbBb", r, t, u, l, 64, 0) + f.encode().ljust(12, b"\0")
                                 for r, t, u, l, f in rows)))


@pytest.fixture(autouse=True)
def cache(tmp_path):
    soundsets.set_cache_folder(str(tmp_path / "cache"))


@pytest.fixture
def korg(tmp_path):
    d = tmp_path / "Oud"
    d.mkdir()
    (d / "A.KSF").write_bytes(ksf("low"))
    (d / "B.KSF").write_bytes(ksf("high", f=2 * F))
    (d / "OUD.KMP").write_bytes(kmp("Oud", [(69, 74, 0, 0, "A.KSF"), (81, 127, -50, 0, "b.ksf")]))
    return d


def play(path, key, n=8192):
    e = sfzengine.SFZEngine()
    e.load(path)
    e.note_on(440.0 * 2 ** ((key - 69) / 12.0), 100)
    left, right = [0.0] * n, [0.0] * n
    e.render(left, right, n)
    return left, right


def pitch(sig):
    """From zero crossings; the tones are pure."""
    sig = sig[1500:]
    z = [i + sig[i] / (sig[i] - sig[i + 1]) for i in range(len(sig) - 1) if sig[i] < 0 <= sig[i + 1]]
    return SR * (len(z) - 1) / (z[-1] - z[0])


def test_kmp_to_sfz_keeps_ranges_tuning_and_quarter_tones(korg):
    s = soundsets.open(str(korg))
    assert s.format == "korg_ksf" and [i.name for i in s.items] == ["Oud"]
    path = s.export_sfz(s.items[0])
    # 441 Hz at key 69, so every pitch is that much above the tempered one
    for key in (69, 70.5, 60):
        want = 441 * 2 ** ((key - 69) / 12)
        assert abs(cents(pitch(play(path, key)[0]), want)) < 1
    want = 882 * 2 ** (-50 / 1200)
    assert abs(cents(pitch(play(path, 81)[0]), want)) < 1


def test_stereo_pair_and_missing_and_internal_samples(tmp_path):
    (tmp_path / "L.KSF").write_bytes(ksf())
    (tmp_path / "R.KSF").write_bytes(ksf(f=2 * F))
    (tmp_path / "L.KMP").write_bytes(kmp("Nay-L", [(69, 127, 0, 0, "L.KSF")]))
    (tmp_path / "R.KMP").write_bytes(kmp("Nay-R", [(69, 127, 0, 0, "R.KSF")]))
    (tmp_path / "X.KMP").write_bytes(kmp("Rom", [(69, 127, 0, 0, "INTERNAL0001")]))
    (tmp_path / "Y.KMP").write_bytes(kmp("Gone", [(69, 127, 0, 0, "GONE.KSF")]))
    s = soundsets.open(str(tmp_path))
    assert [i.name for i in s.items] == ["Nay", "Rom", "Gone"]
    left, right = play(s.export_sfz(s.items[0]), 69)
    assert abs(cents(pitch(left), 441)) < 1 and abs(cents(pitch(right), 882)) < 1
    for item, code in ((s.items[1], "rom_only"), (s.items[2], "missing")):
        with pytest.raises(soundsets.SoundSetError) as e:
            s.export_sfz(item)
        assert e.value.code == code


def test_reverse_loop_off_and_compressed_samples(tmp_path):
    (tmp_path / "A.KSF").write_bytes(ksf(attr=0x60))
    p = soundsets.open(str(tmp_path / "A.KSF"))
    z = next(p.program(p.items[0]).zones())
    assert z.sample.loop is None
    back = array.array("h", b"".join(z.sample.blocks()))
    back.reverse()
    assert back.tobytes() == pcm(order="<")
    (tmp_path / "B.KSF").write_bytes(ksf(attr=0x10))
    p = soundsets.open(str(tmp_path / "B.KSF"))
    with pytest.raises(soundsets.SoundSetError) as e:
        p.program(p.items[0])
    assert e.value.code == "unsupported"


def test_cache_answers_at_once_and_notices_a_change(korg):
    s = soundsets.open(str(korg))
    calls = []
    a = s.export_sfz(s.items[0], progress=lambda *x: calls.append(x))
    assert calls and calls[-1][0] == calls[-1][1]
    del calls[:]
    assert s.export_sfz(s.items[0], progress=lambda *x: calls.append(x)) == a and not calls
    (korg / "A.KSF").write_bytes(ksf("new", n=6000))
    s = soundsets.open(str(korg))
    assert s.export_sfz(s.items[0]) != a
    assert soundsets.cache_size() > 0
    soundsets.clear_cache()
    assert soundsets.cache_size() == 0


def test_cancel_leaves_nothing_behind(korg, tmp_path):
    s = soundsets.open(str(korg))
    with pytest.raises(soundsets.Cancelled):
        s.export_sf2(s.items[0], cancelled=lambda: True)
    assert not [f for _b, _d, fs in os.walk(tmp_path / "cache") for f in fs]
    with pytest.raises(soundsets.Cancelled):
        soundsets.open(str(korg), cancelled=lambda: True)


def test_zip_is_opened_and_cannot_write_outside(korg, tmp_path):
    z = tmp_path / "Oud.zip"
    with zipfile.ZipFile(z, "w") as f:
        for n in os.listdir(korg):
            f.write(korg / n, "../../evil/" + n)
    s = soundsets.open(str(z))
    assert soundsets.detect(str(z)) == ("korg_ksf", "")
    assert s.export_sfz(s.items[0])
    kept = s._unpacked
    assert os.path.isdir(os.path.join(kept, "evil"))
    s.close()
    assert not os.path.exists(kept) and not (tmp_path.parent / "evil").exists()


def test_24_bit_and_stereo_samples_survive(tmp_path):
    raw = b"".join(struct.pack("<i", v << 8)[1:] for v in (1, -1, 8388607, -8388608, 256, -256))
    p = tmp_path / "x"
    p.write_bytes(raw)
    s = model.Sample(str(p), 0, 3, 44100, "s24le", 2)
    assert b"".join(s.blocks()) == raw
    assert array.array("h", b"".join(s.blocks(16))).tolist() == [0, 0, 32767, -32768, 1, -1]
    s.reverse = True
    assert b"".join(s.blocks()) == raw[12:] + raw[6:12] + raw[:6]


def test_sf2_is_read_by_fluidsynth_in_tune(korg):
    lib = ctypes.util.find_library("fluidsynth")
    if not lib:
        pytest.skip("no FluidSynth here")
    import ctypes as c
    fs = c.CDLL(lib)
    for f in ("new_fluid_settings", "new_fluid_synth"):
        getattr(fs, f).restype = c.c_void_p
    st = c.c_void_p(fs.new_fluid_settings())
    fs.fluid_settings_setint(st, b"synth.reverb.active", 0)
    fs.fluid_settings_setint(st, b"synth.chorus.active", 0)
    syn = c.c_void_p(fs.new_fluid_synth(st))
    s = soundsets.open(str(korg))
    assert fs.fluid_synth_sfload(syn, s.export_sf2(s.items[0]).encode(), 1) >= 0
    for key, want in ((60, 441 * 2 ** (-9 / 12)), (81, 882 * 2 ** (-50 / 1200))):
        fs.fluid_synth_noteon(syn, 0, key, 100)
        buf = (c.c_float * 16384)()
        fs.fluid_synth_write_float(syn, 8192, buf, 0, 2, buf, 1, 2)
        assert abs(cents(pitch(list(buf)[0::2]), want)) < 1.5
        fs.fluid_synth_all_sounds_off(syn, 0)
        fs.fluid_synth_write_float(syn, 8192, buf, 0, 2, buf, 1, 2)
    fs.delete_fluid_synth(syn)
    fs.delete_fluid_settings(st)


def test_wav_folder_by_note_names(tmp_path):
    from audio_util import write_wav
    d = tmp_path / "My Nay"
    d.mkdir()
    for name in ("nay A4 v1.wav", "nay A4 v2.wav", "nay A5 v1.wav"):
        write_wav(d / name, [0.3 * math.sin(2 * math.pi * F * i / SR) for i in range(3000)])
    s = soundsets.open(str(d))
    zones = list(s.program(s.items[0]).zones())
    assert (s.format, s.items[0].kind) == ("wav_folder", "program")
    assert [(z.lokey, z.hikey, z.root, z.lovel, z.hivel) for z in zones] == [
        (0, 75, 69, 1, 63), (76, 127, 81, 1, 63), (0, 127, 69, 64, 127)]
    assert abs(cents(pitch(play(s.export_sfz(s.items[0]), 57.5)[0]), 441 * 2 ** (-11.5 / 12))) < 1


def survive(path):
    """Opens and uses everything; only the promised error may come out."""
    try:
        with soundsets.open(str(path)) as s:
            for i in s.items[:20]:
                try:
                    if i.kind == "style":
                        st = s.style(i)
                        for sec in st.sections:
                            st.render(sec, 2, "min")
                    else:
                        p = s.program(i)
                        if sum(z.sample.frames for z in p.zones()) < 200000:
                            s.export_sf2(i)
                except soundsets.SoundSetError:
                    pass
    except soundsets.SoundSetError as e:
        assert str(e) and e.code


def mutate(data, rng):
    """Bytes changed, overwritten with extremes, cut out, or the end missing."""
    b = bytearray(data)
    for _n in range(rng.choice((1, 3, 10))):
        how = rng.random()
        at = rng.randrange(min(len(b), rng.choice((64, 400, len(b)))))
        if how < 0.7:
            b[at] = rng.choice((0, 1, 127, 128, 255, rng.randrange(256)))
        elif how < 0.85:
            b[at:at + 4] = rng.choice((b"\xff\xff\xff\xff", b"\0\0\0\0", b"\x7f\xff\xff\xff"))
        else:
            del b[at:at + rng.randrange(1, 40)]
        if len(b) < 8:
            break
    return bytes(b[:rng.randrange(1, len(b) + 1)] if rng.random() < 0.2 else b)


def test_damaged_korg_files_never_crash(tmp_path):
    rng = random.Random(5)
    a, k = ksf(n=300, loop=(0, 299)), kmp("Oud", [(69, 74, 0, 0, "A.KSF"), (81, 127, -50, 0, "A.KSF")])
    for _i in range(250):
        (tmp_path / "A.KSF").write_bytes(mutate(a, rng))
        (tmp_path / "A.KMP").write_bytes(mutate(k, rng))
        survive(tmp_path / "A.KMP")


def test_unknown_files_are_refused_in_words(tmp_path):
    p = tmp_path / "x.set"
    p.write_bytes(b"hello there, nothing here")
    fid, why = soundsets.detect(str(p))
    assert fid == "" and why
    with pytest.raises(soundsets.SoundSetError):
        soundsets.open(str(p))
