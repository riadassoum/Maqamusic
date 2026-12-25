# -*- coding: utf-8 -*-
import math
import os

import pytest

import sfengine
from audio_util import (SR, biggest_step, cents, db, make_engine, make_sf2, mix, rms,
                        sine)

BUNDLED = os.path.join(os.path.dirname(sfengine.__file__), "soundfonts", "maqam_gm.sf2")
PERIOD = 100                    # samples: a 441 Hz tone loops perfectly on it
F = SR / float(PERIOD)
ROOT_F = 440.0                  # key 69


def looped(end_extra=0, gens=None, amp=0.5, n=50):
    """A steady tone whose loop ends `end_extra` samples before the sample does."""
    data = sine(F, PERIOD * n + end_extra, amp)
    g = {54: 1, 53: 0}
    g.update(gens or {})
    return make_sf2([(data, SR, 69, PERIOD * 10, PERIOD * n, 1, 0)], [g])


def play(engine, blocks, freq=ROOT_F, vel=127, **kw):
    h = engine.note_on(freq, velocity=vel, **kw)
    return h, mix(engine, blocks)


# ---- looping -------------------------------------------------------------

@pytest.mark.parametrize("end_extra", [0, 1, 8])
@pytest.mark.parametrize("ratio", [1.0, 0.7, 1.4983, 3.3])
def test_loop_has_no_click_and_stays_in_tune(end_extra, ratio):
    e = make_engine(looped(end_extra))
    _h, (left, _r) = play(e, 20, ROOT_F * ratio)
    left = left[2000:]
    peak = max(left)
    smooth = 2 * math.pi * F * ratio / SR * peak
    assert biggest_step(left) < smooth * 1.05
    assert abs(cents(left, F * ratio)) < 0.1


def test_loop_shorter_than_one_step():
    data = sine(F, 400)
    e = make_engine(make_sf2([(data, SR, 30, 100, 103, 1, 0)], [{54: 1, 53: 0}]))
    h, _ = play(e, 4, 12000.0)
    assert not h[0].done and h[0].pos < 400


def test_loop_until_release_plays_the_rest_after_release():
    e = make_engine(looped(PERIOD * 20, {54: 3, 38: 3000}))
    h, _ = play(e, 10)
    assert h[0].pos < PERIOD * 50
    e.note_off(h)
    mix(e, 1)
    assert not h[0].looping
    mix(e, 4)
    assert h[0].done


# ---- envelope ------------------------------------------------------------

def tc(sec):
    return int(round(1200 * math.log2(sec)))


def test_envelope_generators_follow_the_specification():
    """36 is decay, 37 sustain, 38 release (section 8.1.2)."""
    e = make_engine(looped(gens={36: tc(1.0), 37: 200, 38: tc(1.0)}))
    h, (left, _r) = play(e, 30)
    # the first window is centred 10 ms in, where 1 dB of decay has gone already
    head, later = rms(left[200:700]) * 10 ** 0.05, rms(left[20000:24000])
    assert abs(db(later / head) + 20) < 0.7            # 200 cB below the peak
    # 100 dB per second: 20 dB down after a fifth of a second, not a whole one
    mid = rms(left[int(.1 * SR) - 250:int(.1 * SR) + 250])
    assert abs(db(mid / head) + 10) < 0.7
    e.note_off(h)
    tail, _ = mix(e, 30)
    assert rms(tail[int(.3 * SR):int(.35 * SR)]) > 1e-4     # a one-second release


def test_a_note_that_decays_to_silence_ends():
    e = make_engine(looped(gens={36: tc(0.2), 37: 1000}))
    h, _ = play(e, 20)
    assert h[0].done and not e._voices


def test_preset_level_generators_add():
    plain = make_engine(looped())
    softer = make_engine(make_sf2(
        [(sine(F, 5000), SR, 69, 1000, 5000, 1, 0)], [{54: 1, 53: 0}], [{48: 200}]))
    a = play(plain, 4)[1][0]
    b = play(softer, 4)[1][0]
    assert abs(db(rms(b[500:]) / rms(a[500:])) + 8) < 0.3   # 20 dB counted at 0.4


# ---- zones ---------------------------------------------------------------

def test_both_sides_of_a_stereo_instrument_sound():
    """Two mono samples panned apart: a very common way to store stereo."""
    data = sine(F, 5000)
    font = make_sf2([(data, SR, 69, 1000, 5000, 1, 0)] * 2,
                    [{54: 1, 17: -500, 53: 0}, {54: 1, 17: 500, 53: 1}])
    _h, (left, right) = play(make_engine(font), 4)
    assert rms(left[500:]) > 0.1
    assert abs(db(rms(left[500:]) / rms(right[500:]))) < 0.1


def test_linked_stereo_pair_is_not_doubled():
    data = sine(F, 5000)
    s = [(data, SR, 69, 1000, 5000, 4, 1), (data, SR, 69, 1000, 5000, 2, 0)]
    both = make_engine(make_sf2(s, [{54: 1, 53: 0}, {54: 1, 53: 1}]))
    one = make_engine(make_sf2(s, [{54: 1, 53: 0}]))
    for e in (both, one):
        h, (left, right) = play(e, 4)
        assert len(h) == 2
        assert abs(db(rms(left[500:]) / rms(right[500:]))) < 0.1


def test_velocity_is_not_quantised():
    e = make_engine(looped())
    levels = []
    for vel in (50, 60, 70, 80, 90):
        h, (left, _r) = play(e, 3, vel=vel)
        levels.append(rms(left[500:]))
        e.stop_all()
        mix(e, 2)
    for a, b in zip(levels, levels[1:]):
        assert b > a * 1.1
    # loudness follows velocity squared
    assert abs(db(levels[4] / levels[0]) - 40 * math.log10(90 / 50.0)) < 0.5


def test_a_font_can_switch_off_the_velocity_filter():
    """Restating the default with amount 0, as real fonts do."""
    data = sine(F, 5000)
    s = [(data, SR, 69, 1000, 5000, 1, 0)]
    font = make_sf2(s, [({8: 9000, 53: 0}, [(0x0102, 8, 0, 0, 0)])])
    z = sfengine.SoundFont(font).select_zones(0, 0, 69, 20)[0]
    assert abs(z["filter_hz"] - 8.176 * 2 ** (9000 / 1200.0)) < 0.1


# ---- pitch ---------------------------------------------------------------

@pytest.mark.parametrize("key", [40.5, 52.5, 60.0, 63.5, 76.5])
@pytest.mark.parametrize("program", [19, 40, 48, 73])
def test_bundled_font_quarter_tones(key, program):
    e = make_engine(BUNDLED)
    f = 440 * 2 ** ((key - 69) / 12.0)
    h = e.note_on(f, velocity=100, program=program)
    left, _r = mix(e, 16)
    assert abs(cents(left[6000:], f)) < 1.0


def test_wheel_applies_to_new_notes_but_not_the_drone():
    e = make_engine(looped())
    e.set_pitch_bend(2.0)
    note = e.note_on(ROOT_F)
    drone = e.note_on(ROOT_F)
    e.set_handle_no_bend(drone)
    assert abs(12 * math.log2(note[0].ratio / note[0].ratio_base) - 2) < 1e-9
    assert drone[0].ratio == drone[0].ratio_base


# ---- polyphony -----------------------------------------------------------

def test_drone_survives_drums_and_a_run_of_notes():
    e = make_engine(looped())
    drone = e.note_on(110.0, velocity=20)
    e.set_handle_no_bend(drone)
    mix(e, 2)
    for i in range(60):
        e.note_on(300.0 + i * 7)
        e.synth_drum(38 + i % 9)
        mix(e, 1)
    assert not drone[0]._stolen and not drone[0].done
    assert len([v for v in e._voices if not v._stolen]) <= sfengine.MAX_VOICES


def test_the_newest_notes_are_not_the_ones_stolen():
    e = make_engine(looped())
    old = [e.note_on(200.0 + i, velocity=60) for i in range(sfengine.MAX_VOICES)]
    mix(e, 2)
    new = [e.note_on(500.0 + i, velocity=100) for i in range(6)]
    assert not any(h[0]._stolen for h in new)
    assert sum(h[0]._stolen for h in old) == 6


def test_stealing_and_stopping_do_not_click():
    e = make_engine(looped(amp=0.3))
    e.set_master(1.0)
    e.note_on(ROOT_F)
    left, _ = mix(e, 3)
    allowed = 1.2 * biggest_step(left[500:])
    e.stop_all()
    tail, _ = mix(e, 2)
    assert biggest_step(left[-1:] + tail) < allowed
    assert max(tail[1024:]) < 0.001 and not e._voices


def test_a_tap_shorter_than_a_block_is_heard():
    e = make_engine(looped())
    e.note_off(e.note_on(ROOT_F))
    left, _ = mix(e, 12)
    assert max(left) > 0.1
    assert not e._voices


def test_click_program_with_a_loop_does_not_ring_for_ever():
    e = make_engine(looped())
    e.play_perc(990.0, 0, 100)
    mix(e, 40)
    assert not e._voices


# ---- output --------------------------------------------------------------

def test_a_big_chord_is_turned_down_not_chopped():
    e = make_engine(looped(amp=0.9))
    for i in range(10):
        e.note_on(ROOT_F * 2 ** (i / 12.0))
    left, _ = mix(e, 20)
    assert max(left) <= 0.985
    tail = left[4096:]
    assert sum(1 for v in tail if abs(v) > 0.9799) < len(tail) * 0.002


def test_volume_reaches_a_sounding_note_without_a_step():
    e = make_engine(looped(amp=0.3))
    e.set_master(1.0)
    e.note_on(ROOT_F)
    a, _ = mix(e, 3)
    e.set_master(0.5)
    b, _ = mix(e, 3)
    assert abs(rms(b[1024:]) / rms(a[1024:]) - 0.5) < 0.01
    assert biggest_step(a[-1:] + b) <= biggest_step(a[500:]) * 1.05


def test_file_mode_starts_notes_inside_the_block(monkeypatch):
    e = make_engine(looped())
    now = [100.0]
    monkeypatch.setattr(sfengine, "_now", lambda: now[0])
    e.set_file_mode(True)
    mix(e, 1)
    now[0] += 0.010
    e.note_on(ROOT_F)
    left, _ = mix(e, 1)
    first = next(i for i, v in enumerate(left) if v)
    assert 441 <= first <= 443


def test_an_engine_without_a_font_plays_another_engines_voices():
    e = sfengine.SFEngine(None)
    e.available = True

    def fn(L, R, n):
        for i in range(n):
            L[i] += 0.25
    e.set_external_render(fn)
    left, right = mix(e, 1)
    assert abs(left[-1] - 0.25 * 0.9) < 0.01 and right[-1] == 0
    assert e.note_on(440.0) is None and not e.has_drum_kit()


def test_bundled_font_has_every_program():
    e = make_engine(BUNDLED)
    for p in range(128):
        assert e.note_on(261.6, program=p)
        e.stop_all()
