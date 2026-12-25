# -*- coding: utf-8 -*-
import math

import pytest

import sfzengine
from audio_util import SR, biggest_step, cents, db, rms, smpl_chunk, write_wav

F = SR / 100.0          # the samples: 441 Hz, looping exactly every 100 frames


def tone(n=5000, amp=0.5, f=F):
    return [amp * math.sin(2 * math.pi * f * i / SR) for i in range(n)]


@pytest.fixture
def make(tmp_path):
    def build(text, wavs=("a.wav",), **kw):
        for w in wavs:
            (tmp_path / w).parent.mkdir(exist_ok=True, parents=True)
            if not (tmp_path / w).exists():
                write_wav(tmp_path / w, tone(), **kw)
        p = tmp_path / "x.sfz"
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        e = sfzengine.SFZEngine()
        e.load(str(p))
        return e
    build.dir = tmp_path
    return build


def play(e, key=69, n=9000, vel=100, hold=True):
    h = e.note_on(440.0 * 2 ** ((key - 69) / 12.0), velocity=vel, key=int(key))
    if not hold:
        e.note_off(h)
    L, R = [0.0] * n, [0.0] * n
    e.render(L, R, n)
    return h, L, R


def test_whole_file_loop_is_seamless_and_in_tune(make):
    e = make("<region> sample=a.wav pitch_keycenter=69 loop_mode=loop_continuous")
    _h, L, _ = play(e, 69.5, 30000)
    f = F * 2 ** (0.5 / 12)
    L = L[1000:]
    assert biggest_step(L) < 1.05 * 2 * math.pi * f / SR * max(L)
    assert abs(cents(L, f)) < 0.1


def test_loop_stored_in_the_wav_is_used(make):
    write_wav(make.dir / "a.wav", tone(), extra=smpl_chunk(69, 1000, 1999))
    e = make("<region> sample=a.wav pitch_keycenter=sample")
    h, L, _ = play(e, 69, 20000)
    assert h[0].looping and (h[0].loop_start, h[0].loop_end) == (1000, 2000)
    assert rms(L[15000:]) > 0.1


def test_loop_crossfade_hides_a_bad_seam(make):
    write_wav(make.dir / "a.wav", tone(5000, 0.5, 433.0))
    t = "<region> sample=a.wav pitch_keycenter=69 loop_mode=loop_continuous " \
        "loop_start=2000 loop_end=4088 loop_crossfade=%s"
    rough = biggest_step(play(make(t % 0), 69, 20000)[1])
    smooth = biggest_step(play(make(t % 0.02), 69, 20000)[1])
    assert smooth < rough * 0.6


@pytest.mark.parametrize("kw", [dict(width=1), dict(width=2), dict(width=3),
                                dict(width=4), dict(width=4, fmt=3)])
def test_sample_formats(make, kw):
    e = make("<region> sample=a.wav pitch_keycenter=69 loop_mode=loop_continuous", **kw)
    _h, L, R = play(e)
    assert abs(db(rms(L[2000:]) / (0.5 / 2 ** .5 * .75 * .9 / 2 ** .5))) < 0.2


def test_stereo_samples_stay_stereo(make):
    frames = []
    for a, b in zip(tone(), tone(f=2 * F)):
        frames += [a, b]
    write_wav(make.dir / "a.wav", frames, nch=2, width=3)
    e = make("<region> sample=a.wav pitch_keycenter=69 loop_mode=loop_continuous")
    h, L, R = play(e)
    assert len(h) == 2
    assert abs(cents(L[1000:], F)) < 0.1 and abs(cents(R[1000:], 2 * F)) < 0.1
    e.note_off(h)
    play_on = [0.0] * SR
    e.render(play_on, list(play_on), SR)
    assert not e._voices


def test_control_default_path_survives_global(make):
    e = make("<control> default_path=wavs/Oud_\n<global> volume=0\n<region> sample=a.wav",
             ("wavs/Oud_a.wav",))
    assert e.available and len(e.inst.regions) == 1


def test_key_and_keycenter_inheritance():
    r = sfzengine.parse_sfz("<group> key=60 <region> sample=a.wav lokey=58 hikey=62\n"
                            "<region> sample=a.wav key=64 pitch_keycenter=70")
    assert (r[0]["lokey"], r[0]["hikey"], r[0]["pitch_keycenter"]) == ("58", "62", "60")
    assert (r[1]["lokey"], r[1]["pitch_keycenter"]) == ("64", "70")


def test_define_include_and_byte_order_mark(make):
    (make.dir / "more.txt").write_text("<region> sample=$S key=$KEY1", "utf-8")
    e = make(b"\xef\xbb\xbf#define $KEY 40\r\n#define $KEY1 69\r\n#define $S a.wav\r\n"
             b'#include "more.txt"\r\n')
    assert e.inst.regions[0].lokey == 69


def test_velocity_changes_loudness(make):
    e = make("<region> sample=a.wav pitch_keycenter=69 loop_mode=loop_continuous")
    loud, soft = (rms(play(e, vel=v)[1][500:4000]) for v in (100, 50))
    e2 = make("<region> sample=a.wav pitch_keycenter=69 amp_veltrack=0")
    assert loud > 0.1
    e.stop_all()
    one = make("<region> sample=a.wav pitch_keycenter=69")
    a = rms(play(one, vel=100)[1][500:4000])
    one = make("<region> sample=a.wav pitch_keycenter=69")
    b = rms(play(one, vel=50)[1][500:4000])
    assert abs(db(b / a) + 12.04) < 0.1
    assert abs(db(rms(play(e2, vel=20)[1][500:4000]) / a)) < 0.1


def test_round_robin_takes_turns(make):
    e = make("<group> seq_length=2 <region> sample=a.wav seq_position=1 pan=-100\n"
             "<region> sample=a.wav seq_position=2 pan=100")
    sides = []
    for _ in range(4):
        h = e.note_on(440.0, key=69)
        assert len(h) == 1
        sides.append(h[0].gainL > h[0].gainR)
    assert sides == [True, False, True, False]


def test_off_by_cuts_the_other_group(make):
    e = make("<region> sample=a.wav key=60 group=1 off_by=2 loop_mode=loop_continuous\n"
             "<region> sample=a.wav key=62 group=2 loop_mode=loop_continuous")
    h, _l, _r = play(e, 60)
    play(e, 62, 1500)
    assert h[0].done and len(e._voices) == 1


def test_release_samples_wait_for_the_release(make):
    e = make("<region> sample=a.wav key=69 pan=-100 ampeg_release=0.12\n"
             "<region> sample=a.wav key=69 pan=100 trigger=release rt_decay=6")
    h, _L, R = play(e, 69, 2000)
    assert len(h) == 1 and max(R) < 1e-6
    e.note_off(h)
    L, R = [0.0] * 2000, [0.0] * 2000
    e.render(L, R, 2000)
    assert max(R) > 0.1


def test_key_switches_and_controller_layers(make):
    e = make("<global> sw_lokey=20 sw_hikey=21 sw_default=20\n"
             "<region> sample=a.wav sw_last=20 lokey=60 pan=-100\n"
             "<region> sample=a.wav sw_last=21 lokey=60 pan=100\n"
             "<region> sample=a.wav lokey=60 locc64=64 hicc64=127\n")
    h = e.note_on(440.0, key=69)
    assert len(h) == 1 and h[0].gainL > h[0].gainR
    assert e.note_on(30.0, key=21) is None
    h = e.note_on(440.0, key=69)
    assert len(h) == 1 and h[0].gainR > h[0].gainL


def test_offset_end_and_one_shot(make):
    e = make("<region> sample=a.wav pitch_keycenter=69 offset=1000 end=1999 loop_mode=one_shot")
    h, L, _ = play(e, 69, 4000, hold=False)
    nonzero = [i for i, v in enumerate(L) if v]
    assert abs(nonzero[-1] - 1000 * 441 / 440.0) < 8


def test_polyphony_is_bounded(make):
    e = make("<region> sample=a.wav pitch_keycenter=69 loop_mode=loop_continuous")
    for i in range(80):
        e.note_on(440.0 + i)
    assert sum(1 for v in e._voices if not v._stolen) <= 24


def test_unpitched_region(make):
    e = make("<region> sample=a.wav pitch_keycenter=69 pitch_keytrack=0")
    assert abs(e.note_on(220.0, key=57)[0].ratio - 1) < 1e-6


def test_dspreset_inherits_from_its_groups(make):
    write_wav(make.dir / "a.wav", tone())
    p = make.dir / "x.dspreset"
    p.write_text('<DecentSampler><groups attack="0.5" volume="-6dB"><group tuning="1" '
                 'loopEnabled="true"><sample path="a.wav" rootNote="69" loNote="0" '
                 'hiNote="127"/></group></groups></DecentSampler>', "utf-8")
    e = sfzengine.SFZEngine()
    assert e.load(str(p))
    r = e.inst.regions[0]
    assert r.tune_cents == 100 and r.params_template["attack"] == 0.5
    assert r.params_template["loop_mode"] == 1
    assert abs(r.params_template["atten"] - 0.501) < 0.001


def test_missing_samples_are_counted(make):
    e = make("<region> sample=a.wav <region> sample=nope.wav")
    assert e.available and e.inst.skipped == 1
