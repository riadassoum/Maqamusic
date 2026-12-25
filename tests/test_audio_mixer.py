# -*- coding: utf-8 -*-
import math

import pytest

import mixer
import synth
from audio_util import SR, biggest_step, cents, db, mix, rms


@pytest.fixture
def mx():
    m = mixer.Mixer()
    m.available = True
    m.set_stereo_width(False)
    m._mix = m._mix_block
    return m


PURE = dict(partials=[1], decay=1.0, sustain=True, amp=0.3)


def test_two_reed_instruments_are_not_sharp(mx):
    """Accordion and Harmonium: the average of the two reeds is the note."""
    for name in ("Accordion", "Harmonium"):
        inst = [i for i in synth.INSTRUMENTS if i["n"] == name][0]
        v = mixer.Voice(440.0, [1], 1.0, True, 0.0, 0.2, loop=True, detune=inst["detune"])
        lo, hi = (s * SR / v.tlen for s in (v.tstep, v.tstep2))
        assert abs(1200 * math.log2(math.sqrt(lo * hi) / 440.0)) < 0.01
        assert abs(1200 * math.log2(hi / lo) - inst["detune"]) < 0.01


@pytest.mark.parametrize("key", [36.5, 48, 59.5, 74.5, 88])
def test_quarter_tones(mx, key):
    f = 440 * 2 ** ((key - 69) / 12.0)
    mx.add_voice(f, loop=True, **PURE)
    left, _ = mix(mx, 40)
    assert abs(cents(left[4000:], f)) < 0.05


def test_release_starts_from_the_present_level(mx):
    v = mx.add_voice(200.0, loop=True, attack=0.2, **PURE)
    left, _ = mix(mx, 4)              # still climbing
    mx.release_voice(v)
    tail, _ = mix(mx, 6)
    assert biggest_step(left[-1:] + tail) < 1.3 * biggest_step(left[-600:])
    assert not mx._voices


def test_plucked_note_ends_without_a_cut(mx):
    mx.add_voice(110.0, [1], 0.3, False, amp=0.3)
    left, _ = mix(mx, 40)
    n = int(0.3 * SR)
    # 110 Hz at the level the note has then: anything steeper is a click
    assert biggest_step(left[n - 100:n + 100]) < 0.0004


def test_a_tap_shorter_than_a_block_is_heard(mx):
    v = mx.add_voice(440.0, loop=True, attack=0.1, **PURE)
    mx.release_voice(v)
    left, _ = mix(mx, 8)
    assert max(left) > 0.1 and not mx._voices


def test_the_drone_is_never_dropped(mx):
    drone = mx.add_voice(55.0, loop=True, **PURE)
    drone.no_bend = True
    for i in range(60):
        mx.add_voice(200.0 + i, loop=True, **PURE)
    assert not drone._stolen
    assert sum(1 for v in mx._voices if not v._stolen) <= mixer.MAX_VOICES


def test_making_room_and_stopping_do_not_click(mx):
    mx.add_voice(220.0, loop=True, **PURE)
    left, _ = mix(mx, 8)
    allowed = 1.3 * biggest_step(left[2000:])
    mx.clear_voices()
    tail, _ = mix(mx, 2)
    assert biggest_step(left[-1:] + tail) < allowed
    assert not mx._voices


def test_a_panned_voice_does_not_change_the_others(mx):
    """The widening used to switch off while anything panned was sounding."""
    mx.set_stereo_width(True)
    mx.add_voice(300.0, loop=True, **PURE)
    a, _ = mix(mx, 8)
    mx.add_voice(300.0, [1], 1.0, True, amp=0.0, loop=True, pan=-0.5)
    b, _ = mix(mx, 8)
    assert abs(db(rms(b) / rms(a[2000:]))) < 0.2


def test_pan_has_no_jump_at_the_centre():
    def gains(p):
        v = mixer.Voice(440.0, [1], 1.0, True, 0.0, 0.2, pan=p)
        return v.panl, v.panr
    assert gains(0) == (1.0, 1.0)
    assert all(abs(g - 1) < 0.02 for g in gains(0.01))
    assert gains(-1)[0] == 1.0 and abs(gains(-1)[1]) < 1e-9


def test_wheel_applies_to_played_notes_only(mx):
    mx.set_pitch_bend(1.0)
    assert mx.add_voice(440.0, bend=True, **PURE).bend > 1.05
    assert mx.add_voice(440.0, **PURE).bend == 1.0


def test_a_pile_of_notes_is_turned_down_not_chopped(mx):
    for i in range(12):
        mx.add_voice(200.0 * 1.1 ** i, loop=True, **PURE)
    left, _ = mix(mx, 60)
    tail = left[8000:]
    assert max(left) <= 0.985
    assert sum(1 for v in tail if abs(v) > 0.9799) < len(tail) * 0.002


def test_effects_rack_reaches_the_live_sound(mx):
    import fx
    mx.add_voice(100.0, loop=True, **PURE)
    dry, _ = mix(mx, 20)
    rack = fx.Rack()
    rack.add("eq").configure(highpass=2000.0)
    assert mx.set_master_rack(rack)
    wet, _ = mix(mx, 20)
    assert db(rms(wet[4000:]) / rms(dry[4000:])) < -30
    rack.enabled = False
    back, _ = mix(mx, 20)
    assert abs(db(rms(back[4000:]) / rms(dry[4000:]))) < 0.2
    mx.set_master_rack(None)


def test_file_player_cache_keeps_neighbouring_quarter_tones_apart():
    s = synth.Synth()
    a = s._key(0, 110.0, False)
    assert s._key(0, 110.0 * 2 ** (3 / 1200.0), False) != a     # 3 cents
    s.cleanup()


def test_file_player_note_ends_in_silence():
    pcm = synth._render_pcm(220.0, synth.INSTRUMENTS[1], dur=0.3)
    import array
    a = array.array("h", pcm)
    assert abs(a[-1]) < 20
