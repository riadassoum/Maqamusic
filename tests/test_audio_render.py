# -*- coding: utf-8 -*-
"""Rendering to a file, the score players, and the effects."""
import array
import ctypes.util
import glob
import math
import os
import time
import wave

import pytest

import audiodsp
import fx
import midiplayer
import player
import renderaudio
import score
import sfengine
from audio_util import SR, cents, db, make_engine, make_sf2, rms, sine, write_wav

HERE = os.path.dirname(sfengine.__file__)
BUNDLED = os.path.join(HERE, "soundfonts", "maqam_gm.sf2")


def piece(*notes, **kw):
    s = score.Score()
    t = s.new_track(program=kw.get("program", 19), channel=kw.get("channel", 0))
    t.is_percussion = t.channel == 9
    for n in notes:
        t.add(score.Note(*n))
    return s


def render(s, tmp_path, **kw):
    out = str(tmp_path / "o.wav")
    _p, info = renderaudio.render_score(s, out, **kw)
    with wave.open(out) as w:
        a = array.array("h", w.readframes(w.getnframes()))
    return [v / 32767.0 for v in a[0::2]], [v / 32767.0 for v in a[1::2]], info


def test_render_follows_the_tempo_map(tmp_path):
    s = piece((69, 0, 480), (69, 480, 480))
    s.set_tempo(60)
    s.set_tempo(240, 480)
    _l, _r, info = render(s, tmp_path, tail_seconds=0.5)
    assert abs(info["duration_seconds"] - 1.75) < 0.01


def test_note_length_is_exact(tmp_path):
    """Notes used to end on a 46 ms grid in the file."""
    s = piece((69, 0, 240))
    e = make_engine(make_sf2([(sine(441.0, 5000), SR, 69, 1000, 5000, 1, 0)],
                             [{54: 1, 53: 0}]))
    left, _r, _i = render(s, tmp_path, backend="soundfont", sf_engine=e)
    end = int(0.25 * SR)
    before = rms(left[end - 600:end - 100])
    after = rms(left[end + 400:end + 800])
    assert after < before * 0.8


def test_drums_are_rendered_when_the_font_has_none(tmp_path):
    e = make_engine(BUNDLED)
    left, _r, _i = render(piece((38, 0, 100), channel=9), tmp_path,
                          backend="soundfont", sf_engine=e)
    assert max(left) > 0.02


def test_render_matches_the_live_mixer(tmp_path):
    import mixer
    import synth
    sy = synth.Synth()
    mx = mixer.Mixer()
    mx.available = True
    mx.set_stereo_width(False)
    mx.set_master(1.0)
    sy._mixer = mx
    try:
        for ch, key, prog in ((0, 60, 48), (9, 38, 0)):
            ad = player.EngineAdapter(sy)
            mx._voices = []
            if ch == 9:
                ad.play_drum(key, 100)
            else:
                ad.note_on(440 * 2 ** ((key - 69) / 12.0), 100, program=prog)
            live = array.array("h")
            for _ in range(8):
                live.frombytes(mx._mix_block())
            live = [v / 32767.0 for v in live[0::2]]
            left, _r, _i = render(piece((key, 0, 480), channel=ch, program=prog),
                                  tmp_path, stereo_width=False)
            assert max(abs(a - b) for a, b in zip(live, left)) < 0.001
    finally:
        sy.cleanup()


def test_rendered_file_ends_in_silence(tmp_path):
    left, right, _i = render(piece((40, 0, 480), program=14), tmp_path,
                             tail_seconds=0.0)
    assert abs(left[-1]) < 0.001 and abs(right[-1]) < 0.001


def test_cancelling(tmp_path):
    s = piece(*[(60, i * 10, 10) for i in range(64)])
    with pytest.raises(renderaudio.Cancelled):
        render(s, tmp_path, should_cancel=lambda: True)


# ---- FluidSynth (the real library, where this machine has it) ------------

def fluid():
    found = glob.glob("/usr/lib/*/libfluidsynth.so.3")
    if not found:
        pytest.skip("libfluidsynth is not installed here")
    import fluidsynth

    class Module(object):
        class FluidSynth(fluidsynth.FluidSynth):
            """The real synth, with no device: `driver` is only a mark."""

            def load_library(self, extra_dirs=None):
                self.lib = ctypes.CDLL(found[0])
                self._declare()
                return True

            def start(self, **kw):
                live = kw.pop("live", True)
                ok = fluidsynth.FluidSynth.start(self, live=False, **kw)
                self.marked = live
                return ok

            driver = property(lambda self: getattr(self, "marked", None) or None,
                              lambda self, v: None)

            def stop(self):
                self.marked = None
                fluidsynth.FluidSynth.stop(self)
    return Module


@pytest.fixture
def fe():
    import fluidengine
    e = fluidengine.FluidEngine(fluid(), BUNDLED)
    assert e.available, e.last_error
    # the mark must not be handed to the real library as a pointer
    yield e
    e._fs.marked = None
    e.close()


def pull(e, n):
    a = e._fs.render_floats(n)
    return list(a[0::2]), list(a[1::2])


def test_fluid_quarter_tones_survive_the_wheel(fe):
    f = 440 * 2 ** (0.5 / 12)
    h = fe.note_on(f, program=19)
    drone = fe.note_on(f / 4, program=19)
    fe.set_handle_no_bend(drone)
    left, _ = pull(fe, 12000)
    assert abs(cents(left[4000:], f)) < 1
    fe.set_pitch_bend(8.5)          # clear of the drone's overtones
    left, _ = pull(fe, 12000)
    assert abs(cents(left[4000:], f * 2 ** (8.5 / 12.0))) < 1
    fe.set_pitch_bend(0.0)
    left, _ = pull(fe, 12000)
    assert abs(cents(left[4000:], f)) < 1
    fe.note_off(h)
    fe.set_pitch_bend(8.5)
    left, _ = pull(fe, 24000)
    assert abs(cents(left[14000:], f / 4)) < 1


def test_fluid_never_shares_a_sounding_channel(fe):
    drone = fe.note_on(110.0)
    fe.set_handle_no_bend(drone)
    for i in range(200):
        h = fe.note_on(300.0 + i)
        assert h.channel != drone.channel and h.channel % 16 != 9
        if i % 3:
            fe.note_off(h)
    assert drone in fe._live
    used = [h.channel for h in fe._live]
    assert len(used) == len(set(used)) and not set(used) & set(fe._idle)
    fe.stop_all()
    assert len(fe._idle) == 60


def test_fluid_pan_returns_to_the_centre(fe):
    for _ in range(60):
        fe.note_off(fe.note_on(440.0, program=19, pan=-1.0))
    pull(fe, 44100)
    fe.note_on(440.0, program=19, pan=0.0)
    left, right = pull(fe, 12000)
    assert abs(db(rms(left[4000:]) / rms(right[4000:]))) < 0.5


def test_fluid_volume_moves_held_notes(fe):
    fe.set_master(1.0)
    fe.note_on(440.0, program=19)
    a = rms(pull(fe, 12000)[0][4000:])
    fe.set_master(0.5)
    b = rms(pull(fe, 12000)[0][4000:])
    assert abs(b / a - 0.5) < 0.02


def test_fluid_says_there_is_no_drum_kit(fe):
    assert not fe.has_drum_kit()
    assert fe.play_drum(38) is None         # so that the caller plays its own
    assert fe.play_perc(500.0, 115) is not None
    assert fe.set_master_rack(None) is False


def test_fluid_reverb_can_be_switched_off(fe):
    sent = []
    fe._fs.cc = lambda ch, cc, v: sent.append((cc, v))
    fe.set_reverb(False, 0.25)
    assert set(sent) == {(91, 0)}


def test_fluid_refuses_to_start_silent():
    import fluidengine
    e = fluidengine.FluidEngine(fluid(), "/nonexistent.sf2")
    assert not e.available


def test_fluid_render_is_fluidsynth(fe, tmp_path):
    s = piece((69, 0, 480, 100, 50.0))
    s.tracks[0].pan = -1.0
    d = s.new_track(channel=9)
    d.add(score.Note(38, 960, 100))
    left, right, info = render(s, tmp_path, backend="soundfont", sf_engine=fe)
    assert info["backend"] == "soundfont"
    f = 440 * 2 ** (0.5 / 12)
    assert abs(cents(left[4000:20000], f)) < 1
    assert db(rms(right[4000:20000]) / rms(left[4000:20000])) < -20
    assert max(left[44100:46000]) > 0.02            # our drum, the font has none


# ---- players -------------------------------------------------------------

class Recorder(object):
    def __init__(self):
        self.log = []
        self.sounding = set()
        self.programs = []

    def set_program(self, p, bank=0):
        self.programs.append(p)

    def note_on(self, freq, velocity=None, program=None, bank=None, pan=None):
        h = object()
        self.log.append((time.perf_counter(), freq, program, bank))
        self.sounding.add(h)
        return h

    def note_off(self, h):
        self.sounding.discard(h)


@pytest.mark.parametrize("cls", [player.ScorePlayer, midiplayer.MultiTimbralPlayer])
def test_player_leaves_nothing_ringing_and_no_program_changed(cls):
    e = Recorder()
    p = cls(e)
    p.play(piece((60, 0, 48000), (64, 0, 48000), program=7))
    assert p.is_playing
    time.sleep(0.15)
    assert len(e.sounding) == 2 and e.log[0][2] == 7
    p.stop()
    assert not e.sounding and not p.is_playing
    assert e.programs == []


@pytest.mark.parametrize("cls", [player.ScorePlayer, midiplayer.MultiTimbralPlayer])
def test_an_old_run_cannot_come_back(cls):
    e = Recorder()
    p = cls(e)
    p.play(piece((60, 0, 48000)))
    old = p._stop
    p.play(piece((62, 0, 48000)))
    time.sleep(0.1)
    assert old.is_set() and p.is_playing and len(e.sounding) == 1
    p.stop()


def test_notes_keep_time_through_tempo_changes():
    s = piece(*[(60, i * 120, 60) for i in range(10)])
    s.set_tempo(200)
    s.set_tempo(300, 480)
    e = Recorder()
    p = midiplayer.MultiTimbralPlayer(e)
    p.play(s)
    p._thread.join(5)
    want = [s.ticks_to_seconds(i * 120) for i in range(10)]
    got = [t - p.audio_start_time for t, *_ in e.log]
    assert len(got) == 10
    assert all(-0.001 < g - w < 0.03 for g, w in zip(got, want))


def test_tick_clock_agrees_with_the_score():
    s = piece((60, 0, 10))
    s.set_tempo(97)
    for i in range(1, 40):
        s.set_tempo(60 + 7 * i % 90, i * 333)
    clock = player.tick_clock(s)
    for t in range(0, 15000, 101):
        assert abs(clock(t) - s.ticks_to_seconds(t)) < 1e-9


# ---- effects -------------------------------------------------------------

def test_changed_settings_reach_both_ears():
    r = fx.Rack()
    eq = r.add("eq").configure(low_db=6.0)
    a, b = [0.1] * 500, [0.1] * 500
    r.process_stereo(a, b)
    eq.configure(low_db=-6.0, high_db=3.0)
    r.reset()
    a, b = [0.1] * 500, [0.1] * 500
    r.process_stereo(a, b)
    assert a == b and a[-1] < 0.1


def test_limiter_holds_its_ceiling_in_both_ears():
    r = fx.Rack()
    r.add("limiter").configure(ceiling_db=-6.0)
    a, b = [0.9, -0.9] * 200, [0.9, -0.9] * 200
    r.process_stereo(a, b)
    assert max(b) <= 10 ** (-0.3) + 1e-9 and a == b


def test_reset_forgets_echoes_in_both_ears():
    r = fx.Rack()
    r.add("delay").configure(time_ms=5)
    r.process_stereo([1.0] * 600, [1.0] * 600)
    r.reset()
    a, b = [0.0] * 600, [0.0] * 600
    r.process_stereo(a, b)
    assert not any(a) and not any(b)


# ---- WAV reading ---------------------------------------------------------

@pytest.mark.parametrize("kw,err", [(dict(width=1), 0.01), (dict(width=2), 1e-4),
                                    (dict(width=3), 1e-6), (dict(width=4), 1e-6),
                                    (dict(width=4, fmt=3), 1e-6)])
def test_read_wav_formats(tmp_path, kw, err):
    x = [0.0, 0.5, -0.5, 0.25, 0.9, -0.9]
    write_wav(tmp_path / "a.wav", x, **kw)
    got, rate = audiodsp.read_wav(str(tmp_path / "a.wav"))
    assert rate == SR and all(abs(a - b) < err for a, b in zip(got, x))
    write_wav(tmp_path / "s.wav", x, nch=2, **kw)
    got, _ = audiodsp.read_wav(str(tmp_path / "s.wav"))
    assert len(got) == 3 and abs(got[0] - 0.25) < err


def test_broken_wavs_are_refused(tmp_path):
    p = tmp_path / "a.wav"
    for body in (b"", b"RIFF", b"RIFF\0\0\0\0WAVEfmt \x10\0\0\0"):
        p.write_bytes(body)
        with pytest.raises(ValueError):
            audiodsp.read_wav(str(p))
