# -*- coding: utf-8 -*-
"""A live note must sound the same whether Python renders it or the audio engine.
Both render the same playing here, and the results are subtracted."""
import array
import glob
import json
import os
import subprocess

import pytest

import fx
import livesound
import mixer
import sfengine
import sfzengine
import synth

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOLS = [p for p in glob.glob(os.path.join(ROOT, "engine", "build*", "latencytool"))
         if os.access(p, os.X_OK)]
TOOL = max(TOOLS, key=os.path.getmtime) if TOOLS else None
FONT = os.path.join(ROOT, "globalPlugins", "maqamKeyboard", "soundfonts", "maqam_gm.sf2")

needs_tool = pytest.mark.skipif(TOOL is None, reason="engine/latencytool is not built")


class Tape(object):
    """A board whose engine is a list."""

    def __init__(self, monkeypatch):
        self.board = livesound.Board()
        self.ops = []
        monkeypatch.setattr(livesound, "board", lambda: self.board)
        self.board._up = True
        self.board.link = self
        self.on = False

    def notify(self, method, op):
        assert method == "live.board"
        self.ops.append(json.loads(json.dumps(op)))
        return True

    def attach(self, *buses):
        for b in buses:
            b._attach(lambda op: self.ops.append(json.loads(json.dumps(op))))

    def render(self, rate=44100, block=256):
        text = "\n".join(json.dumps(op) for op in self.ops)
        raw = subprocess.run([TOOL, "board", str(rate), str(block)], input=text.encode(),
                             stdout=subprocess.PIPE, check=True, timeout=100).stdout
        out = array.array("f")
        out.frombytes(raw)
        return out


@pytest.fixture
def tape(monkeypatch):
    return Tape(monkeypatch)


def there_and_here(tape, make, perform, monkeypatch):
    """Run perform(engine, wait) once played by Python and once by the engine;
    returns the two recordings as interleaved floats."""
    here = array.array("h")
    e = make()

    def wait(blocks):
        for _ in range(blocks):
            here.frombytes(e._mix_block() if hasattr(e, "_mix_block") else e._mix())
    perform(e, wait)
    e = make()
    if e._bus is None:
        e._bus = tape.board.bus(e, livesound.MIXER if isinstance(e, mixer.Mixer) else livesound.FONT)
    temp = []
    # the sample files are deleted once loaded, but this engine loads them later
    monkeypatch.setattr(livesound.os, "unlink", temp.append)
    tape.attach(e._bus)
    tape.on = True
    size = mixer.BLOCK if isinstance(e, mixer.Mixer) else sfengine.BLOCK
    perform(e, lambda blocks: tape.ops.append({"run": blocks * size}))
    there = tape.render()
    monkeypatch.undo()
    for t in temp:
        os.unlink(t)
    return [v / 32767.0 for v in here], there


def same(pair, tolerance=2.5e-4):
    here, there = pair
    assert len(here) == len(there) > 0
    assert max(abs(v) for v in here) > 0.02
    worst = max(abs(a - b) for a, b in zip(here, there))
    assert worst < tolerance, worst


def new_mixer():
    m = mixer.Mixer()
    m.available = True
    return m


def new_font():
    e = sfengine.SFEngine(FONT)
    e.available = True
    return e


def play(m, name, freq, **kw):
    """What Synth.play does, on a given mixer."""
    s = synth.Synth.__new__(synth.Synth)
    s._mixer = m
    n = [i for i, x in enumerate(synth.INSTRUMENTS) if x["n"] == name][0]
    return s.play(n, freq, **kw)


@needs_tool
@pytest.mark.parametrize("name", [i["n"] for i in synth.INSTRUMENTS if i.get("partials")][::3]
                         + ["Oud", "Accordion", "Ney"])
def test_built_in_instruments(tape, monkeypatch, name):
    if name not in [i["n"] for i in synth.INSTRUMENTS]:
        pytest.skip("no such instrument")
    sustain = [i for i in synth.INSTRUMENTS if i["n"] == name][0].get("sustain")

    def perform(m, wait):
        a = play(m, name, 293.66, loop=bool(sustain), velocity=100)
        wait(40)
        m.set_pitch_bend(0.5)
        play(m, name, 302.27, velocity=80, pan=0.4)
        wait(40)
        m.release_voice(a)
        wait(30)
        m.set_master(0.5)
        play(m, name, 440.0, short=True)
        wait(60)
    same(there_and_here(tape, new_mixer, perform, monkeypatch))


@needs_tool
@pytest.mark.parametrize("space", ["reverb", "echo", "narrow"])
def test_reverb_echo_and_width(tape, monkeypatch, space):
    def perform(m, wait):
        if space == "reverb":
            m.set_reverb(True, 0.4)
        elif space == "echo":
            m.set_echo(True, mix=0.4, feedback=0.5, time_ms=120)
        else:
            m.set_stereo_width(False)
        play(m, "Oud", 220.0)
        play(m, "Oud", 330.0, pan=-0.7)
        wait(200)
    same(there_and_here(tape, new_mixer, perform, monkeypatch))


@needs_tool
@pytest.mark.parametrize("preset", fx.preset_names())
def test_the_effects_rack(tape, monkeypatch, preset):
    def perform(m, wait):
        rack = fx.Rack()
        rack.apply_preset(preset)
        m.set_master_rack(rack)
        wait(4)
        play(m, "Oud", 220.0)
        wait(150)
        for u in rack.units.values():       # changed in place, as the menus do
            if hasattr(u, "mix"):
                u.mix = 0.1
        if m._bus is not None:
            m._bus.check_rack()
        wait(100)
    # The phaser's feedback is carried over from block to block over there.
    same(there_and_here(tape, new_mixer, perform, monkeypatch),
         0.05 if preset == "Psychedelic" else 1e-3)


@needs_tool
@pytest.mark.parametrize("program", [0, 21, 24, 40, 56, 73, 104, 107])
def test_the_bundled_soundfont(tape, monkeypatch, program):
    def perform(e, wait):
        e.set_program(program)
        a = e.note_on(311.13 * 2 ** (50 / 1200.0), velocity=96)
        wait(20)
        b = e.note_on(196.0, velocity=50, pan=-0.5)
        e.set_pitch_bend(1.0)
        wait(20)
        e.set_handle_no_bend(b)
        e.note_off(a)
        wait(20)
        e.set_reverb(True, 0.3)
        c = e.note_on(660.0)
        e.note_off(c)
        wait(20)
        e.note_off(b)
        wait(30)
    same(there_and_here(tape, new_font, perform, monkeypatch))


@needs_tool
def test_drums_and_clicks(tape, monkeypatch):
    def perform(e, wait):
        e.set_master(0.2)       # below the limiter, whose steps follow the block length
        for k in (36, 42, 46, 42, 38, 49, 38, 38, 81, 80):
            e.synth_drum(k, 110)
            e.play_perc(1320.0, 115, velocity=90)
            wait(6)
        wait(40)
    same(there_and_here(tape, new_font, perform, monkeypatch), 5e-4)


@needs_tool
def test_a_sampled_instrument(tape, monkeypatch, tmp_path):
    from audio_util import sine, write_wav
    def tone(f):
        return [v / 32767.0 for v in sine(f, 22050)]
    write_wav(str(tmp_path / "a.wav"), tone(440.0))
    st = [x for v in zip(tone(300.0), tone(500.0)) for x in v]
    write_wav(str(tmp_path / "b.wav"), st, nch=2)
    (tmp_path / "i.sfz").write_text(
        "<region> sample=a.wav lokey=0 hikey=60 pitch_keycenter=69 loop_mode=loop_continuous"
        " loop_start=1000 loop_end=9999 ampeg_release=0.1\n"
        "<region> sample=b.wav lokey=61 hikey=127 pitch_keycenter=69 ampeg_attack=0.01\n")

    def make():
        host = sfengine.SFEngine(None)
        host.available = True
        z = sfzengine.SFZEngine()
        assert z.load(str(tmp_path / "i.sfz"))
        host.z = z
        host.set_external_render(z.render)
        return host

    def perform(host, wait):
        if tape.on:
            tape.board.set_host(host._bus)
            tape.attach(host.z._bus)
        a = host.z.note_on(200.0, velocity=100)
        b = host.z.note_on(450.0, velocity=70)
        wait(20)
        host.z.set_pitch_bend(-0.5)
        wait(10)
        host.z.note_off(a)
        host.z.note_off(b)
        wait(30)
    same(there_and_here(tape, make, perform, monkeypatch))


@needs_tool
def test_at_the_card_s_own_rate(tape, monkeypatch):
    """48 kHz: the same tone, exactly in tune, and nothing audible added."""
    from audio_util import cents, rms
    m = new_mixer()
    m._bus = tape.board.bus(m, livesound.MIXER)
    m._stereo_width = False
    tape.attach(m._bus)
    f = 440.0 * 2 ** (50 / 1200.0)
    m.add_voice(f, [1], 1.0, True, amp=0.3, loop=True)
    tape.ops.append({"run": 48000})
    left = tape.render(48000, 128)[0::2]
    assert abs(cents(list(left[4000:]), f, 48000)) < 0.05
    assert abs(rms(left[8000:40000]) - 0.3 * 0.9 / 2 ** 0.5) < 0.002


def test_held_notes_come_back_when_the_engine_goes(tape):
    m = new_mixer()
    m._bus = tape.board.bus(m, livesound.MIXER)
    e = new_font()
    e._bus = tape.board.bus(e, livesound.FONT)
    tape.attach(m._bus, e._bus)
    e.set_program(21)
    drone = m.add_voice(110.0, [1], 1.0, True, loop=True)
    drone.no_bend = True
    gone = m.add_voice(220.0, [1], 1.0, True, loop=True)
    m.release_voice(gone)
    held = e.note_on(330.0)
    assert not m._voices and not e._voices
    m.set_pitch_bend(1.0)
    tape.board._event("engine.down", {})
    assert not m._bus.live
    assert len(m._voices) == 1 and m._voices[0].no_bend and m._voices[0].bend == 1.0
    assert e._voices
    assert max(array.array("h", m._mix_block() + m._mix_block())) > 100
    m.release_voice(drone)
    e.note_off(held)
    assert m._voices[0]._releasing
    assert all(v._releasing or v._rel_pending for v in e._voices)
    assert m.add_voice(110.0, [1], 1.0, True) in m._voices      # and it plays by itself


def test_a_note_costs_the_key_hook_little(tape):
    """Not a benchmark: it catches a change that makes a note expensive."""
    import time
    e = new_font()
    e._bus = tape.board.bus(e, livesound.FONT)
    tape.attach(e._bus)
    e.note_on(300.0)
    t = time.perf_counter()
    for i in range(200):
        e.note_off(e.note_on(300.0 + i % 5))
    assert (time.perf_counter() - t) / 200 < 0.002
