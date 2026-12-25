# -*- coding: UTF-8 -*-
"""FluidSynth-backed SoundFont engine — a drop-in for SFEngine.

The pure-Python SFEngine is what makes Maqamusic work with nothing installed,
and it will always be the default. But it carries two long-standing rough edges
that come from re-implementing, in Python, things FluidSynth already does
perfectly:

  * a faint click at SF2 sample loop points, which has been hard to chase down;
  * a master volume that is applied at mix time rather than by the synth, so it
    can feel a touch less immediate.

When the user installs FluidSynth (see nativeprovision.py), Maqamusic should not
merely offer it as a separate toy in a menu — it should quietly become the engine
BEHIND the ordinary SoundFont playback, so every existing feature (play mode, the
mixer, MIDI-file playback) gets FluidSynth's correct looping and instant master
gain for free, with no change in how anything is driven.

This class exposes exactly the surface the rest of the add-on already calls on
SFEngine:

    available, last_error, close()
    note_on(freq, velocity, program, bank, pan) -> handle
    note_off(handle), stop_all()
    set_program(gm_program, bank), program_name(gm_program)
    set_master(level), set_pitch_bend(semitones), set_handle_no_bend(handle)
    set_release_scale(scale), set_reverb(on, amount), set_file_mode(on)
    play_drum(midi_key, velocity), play_perc(freq, gm_program, velocity)

Quarter tones
-------------
Maqam needs exact microtonal pitches. FluidSynth plays equal-tempered MIDI keys,
so each channel is detuned by the exact number of cents its note needs.
To let overlapping notes move independently (a held drone at one pitch, a bent
melody note at another) each sounding note is given its OWN MIDI channel from a
pool of 60. A channel is not reused while its note still sounds, and otherwise
the one released longest ago goes first, because retuning a channel would also
retune whatever is still fading out on it.
"""

import array
import math
import os
import threading
import time

try:
    from . import livesound as _live
except Exception:       # flat import, as the add-on itself does
    import livesound as _live


def _freq_to_key_cents(freq):
    """Split a frequency into the nearest MIDI key and the leftover cents."""
    if freq is None or freq <= 0:
        return 60, 0.0
    midi = 69.0 + 12.0 * math.log(freq / 440.0, 2)
    key = int(round(midi))
    key = max(0, min(127, key))
    cents = (midi - key) * 100.0
    return key, cents


# General MIDI instrument names, so program_name() answers even without the
# pure-Python engine loaded. Kept short; the melodic set is what users hear named.
_GM_NAMES = [
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano",
    "Honky-tonk Piano", "Electric Piano 1", "Electric Piano 2", "Harpsichord",
    "Clavi", "Celesta", "Glockenspiel", "Music Box", "Vibraphone", "Marimba",
    "Xylophone", "Tubular Bells", "Dulcimer", "Drawbar Organ",
    "Percussive Organ", "Rock Organ", "Church Organ", "Reed Organ",
    "Accordion", "Harmonica", "Tango Accordion", "Acoustic Guitar (nylon)",
    "Acoustic Guitar (steel)", "Electric Guitar (jazz)",
    "Electric Guitar (clean)", "Electric Guitar (muted)", "Overdriven Guitar",
    "Distortion Guitar", "Guitar harmonics", "Acoustic Bass",
    "Electric Bass (finger)", "Electric Bass (pick)", "Fretless Bass",
    "Slap Bass 1", "Slap Bass 2", "Synth Bass 1", "Synth Bass 2", "Violin",
    "Viola", "Cello", "Contrabass", "Tremolo Strings", "Pizzicato Strings",
    "Orchestral Harp", "Timpani", "String Ensemble 1", "String Ensemble 2",
    "SynthStrings 1", "SynthStrings 2", "Choir Aahs", "Voice Oohs",
    "Synth Voice", "Orchestra Hit", "Trumpet", "Trombone", "Tuba",
    "Muted Trumpet", "French Horn", "Brass Section", "SynthBrass 1",
    "SynthBrass 2", "Soprano Sax", "Alto Sax", "Tenor Sax", "Baritone Sax",
    "Oboe", "English Horn", "Bassoon", "Clarinet", "Piccolo", "Flute",
    "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle",
    "Ocarina", "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)",
    "Lead 4 (chiff)", "Lead 5 (charang)", "Lead 6 (voice)", "Lead 7 (fifths)",
    "Lead 8 (bass + lead)", "Pad 1 (new age)", "Pad 2 (warm)",
    "Pad 3 (polysynth)", "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)",
    "Pad 7 (halo)", "Pad 8 (sweep)", "FX 1 (rain)", "FX 2 (soundtrack)",
    "FX 3 (crystal)", "FX 4 (atmosphere)", "FX 5 (brightness)",
    "FX 6 (goblins)", "FX 7 (echoes)", "FX 8 (sci-fi)", "Sitar", "Banjo",
    "Shamisen", "Koto", "Kalimba", "Bag pipe", "Fiddle", "Shanai",
    "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock", "Taiko Drum",
    "Melodic Tom", "Synth Drum", "Reverse Cymbal", "Guitar Fret Noise",
    "Breath Noise", "Seashore", "Bird Tweet", "Telephone Ring", "Helicopter",
    "Applause", "Gunshot",
]

# A gentle per-GM-program loudness balance, so a flat SoundFont doesn't play a
# flute as loud as a trumpet. Mirrors the pure-Python engine's table exactly, so
# both engines balance a MIDI file the same way. Applied through CC7 (channel
# volume) per note — the standard way a DAW balances General MIDI instruments.
_GM_BALANCE = [
    1.00, 1.00, 1.00, 1.00, 1.05, 1.05, 1.05, 1.05,   # 0-7 pianos
    1.15, 1.15, 1.10, 1.10, 1.15, 1.15, 1.05, 1.10,   # 8-15 chromatic perc
    0.80, 0.80, 0.80, 0.78, 0.82, 0.85, 0.85, 0.85,   # 16-23 organs
    1.15, 1.12, 1.12, 1.10, 1.10, 0.95, 0.90, 1.05,   # 24-31 guitars
    0.95, 0.92, 0.92, 0.95, 0.90, 0.90, 0.90, 0.90,   # 32-39 basses
    1.10, 1.10, 1.08, 1.05, 1.00, 1.10, 1.10, 0.95,   # 40-47 strings/orch
    0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 0.90,   # 48-55 ensembles/voices
    0.82, 0.82, 0.80, 0.82, 0.82, 0.85, 0.85, 0.85,   # 56-63 brass
    0.85, 0.85, 0.85, 0.85, 0.90, 0.90, 0.90, 0.88,   # 64-71 reeds
    1.12, 1.12, 1.10, 1.10, 1.12, 1.10, 1.10, 1.10,   # 72-79 pipes/flutes
    0.90, 0.90, 0.92, 0.92, 0.90, 0.90, 0.92, 0.92,   # 80-87 synth leads
    1.05, 1.05, 1.05, 1.05, 1.05, 1.08, 1.05, 1.05,   # 88-95 synth pads
    1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00,   # 96-103 synth FX
    1.12, 1.12, 1.10, 1.10, 1.10, 1.05, 1.05, 1.00,   # 104-111 ethnic plucked
    1.10, 1.10, 1.05, 1.05, 1.05, 1.05, 1.00, 1.00,   # 112-119 tuned perc
    1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00,   # 120-127 sound effects
]

# The reference CC7 level a "neutral" (balance 1.0) instrument plays at. Below
# 127 so louder-than-neutral instruments still have headroom to go up.
_BASE_CC7 = 100


def _gm_balance(program):
    try:
        p = int(program)
        if 0 <= p < len(_GM_BALANCE):
            return _GM_BALANCE[p]
    except Exception:
        pass
    return 1.0


# The channels we give out, one per sounding note. Every sixteenth channel starting
# at 9 is reserved for percussion by GM convention, so we skip those.
_CHANNELS = 64
_POLY_CHANNELS = [c for c in range(_CHANNELS) if c % 16 != 9]
_DRUM_CHANNEL = 9

# How long a hit that nobody will release is held before its note-off. A drum let
# go at once can be cut to a click by a font with a short release.
_HIT_SECONDS = 1.0


class _Handle(object):
    """What note_on hands back and note_off takes: the channel and key that are
    sounding, plus whether the pitch wheel is allowed to move them."""
    __slots__ = ("channel", "key", "cents", "no_bend", "velocity")

    def __init__(self, channel, key, cents=0.0, velocity=100):
        self.velocity = velocity
        self.channel = channel
        self.key = key
        self.cents = cents
        self.no_bend = False


class _RemoteFluid(object):
    """The same FluidSynth library running in the audio engine, whose queue is a
    few milliseconds. Has the calls FluidEngine uses, with fluidsynth.FluidSynth's
    names; none of them waits."""
    driver = True
    sfont_id = 0

    def __init__(self, bus, presets):
        self._bus, self._presets = bus, presets
        self.dead = False

    def _call(self, *numbers):
        op = {"o": "f", "c": [numbers]}
        if numbers[0] == 0:
            op["t"] = time.perf_counter_ns()
        return self._bus.send(op) and not self.dead

    def program(self, channel, program, bank=0):
        if (int(bank), int(program)) not in self._presets:
            return False
        return self._call(3, int(channel), int(bank), int(program))

    def note_on(self, channel, key, velocity=100, cents=0.0):
        return self._call(0, int(channel), int(key), int(velocity))

    def note_off(self, channel, key):
        return self._call(1, int(channel), int(key))

    def cc(self, channel, controller, value):
        return self._call(2, int(channel), int(controller), int(value))

    def tune_cents(self, channel, cents):
        # half a cent for the same reason as in fluidsynth.py
        return self._call(4, int(channel), 52, float(cents) + 0.5)

    def set_gain(self, gain):
        return self._call(5, max(0.0, min(10.0, float(gain))))

    def all_sounds_off(self, channel=-1):
        self._call(6, int(channel))

    def stop(self):
        self.dead = True


# A font up to this size stays loaded here too while the engine plays it, so that
# it can take over at once if the engine stops.
_KEEP_BYTES = 80000000


class FluidEngine(object):
    """A SoundFont engine that plays through FluidSynth, matching SFEngine's
    interface so the rest of the add-on can use it without knowing the
    difference."""

    def __init__(self, fluidsynth_module, soundfont_path, gain=0.8,
                 extra_dirs=None):
        self.available = False
        self.last_error = ""
        self._fs = None
        self._program = 0
        self._bank = 0
        self._lock = threading.Lock()
        self._idle = list(_POLY_CHANNELS)    # free channels, longest idle first
        self._wheel = 0.0                # pitch wheel position, semitones
        self._pan = 0.0                  # position for notes that state none
        self._ch_pan = {}                # channel -> last CC10 value we sent
        self._kit = False                # does the font have a drum kit?
        self._path = soundfont_path
        self._module = fluidsynth_module
        self._dirs = extra_dirs
        self._hits = []                  # (when to release, channel, key)
        self._hit_timer = None
        self._pump = None                # output for another engine's voices
        self._reverb = (False, None)
        self._live = []                  # currently sounding handles
        self._master = max(0.05, min(1.0, float(gain)))
        self._ch_vol = {}                # channel -> last CC7 value we sent
        self._ch_prog = {}               # channel -> last (program, bank) we set
        self._balance_on = True          # apply GM loudness balancing
        self._bus = None                 # the way into the audio engine
        self._here = None                # our own synth, silent while it plays
        try:
            fs = fluidsynth_module.FluidSynth()
            ok = fs.start(soundfont_path=soundfont_path,
                          gain=self._fs_gain(self._master),
                          extra_dirs=extra_dirs, channels=_CHANNELS)
            # A synth without its font or without an audio device "starts" too,
            # and then plays silence. Refuse, so the built-in player takes over.
            if ok and (fs.sfont_id < 0 or not fs.driver):
                ok = False
                fs.last_error = fs.last_error or "FluidSynth has no sound output"
            if not ok:
                self.last_error = fs.last_error or "FluidSynth did not start"
                fs.stop()
                return
            self._fs = fs
            self._kit = fs.program(_DRUM_CHANNEL, 0, 128)
            self.available = True
            self._bus = _live.board().bus(self, _live.FLUID)
        except Exception as e:
            self.last_error = "FluidSynth engine: %s" % e
            self._fs = None

    # -- the audio engine plays instead (livesound.py) --------------------
    def live_state(self):
        return {}

    def live_banks(self):
        return ()

    def live_busy(self):
        """May the sound device be closed? Not while a note is held, nor when the
        font is so big that it is loaded only over there."""
        return bool(self._live) or self._here is None

    def live_adopt(self, voices):
        pass                        # live_changed takes the held notes along

    def live_changed(self, on):
        """On the board's thread, or the link's when the engine has stopped."""
        if on:
            here = self._fs
            if here is None or not getattr(here, "path", None):
                return
            presets = self._bus.board.fluid(self._bus, os.path.abspath(here.path),
                                            os.path.abspath(self._path),
                                            self._fs_gain(self._master), _CHANNELS)
            self._move(_RemoteFluid(self._bus, presets))
            if os.path.getsize(self._path) <= _KEEP_BYTES:
                here.close_output()
                self._here = here
            else:
                here.stop()
        else:
            here, self._here = self._here, None
            if here is None or not here.open_output():
                if here is not None:
                    here.stop()
                here = self._module.FluidSynth()
                if not here.start(soundfont_path=self._path, gain=self._fs_gain(self._master),
                                  extra_dirs=self._dirs, channels=_CHANNELS) or not here.driver:
                    self.last_error = here.last_error
                    self.available = False
                    here.stop()
                    return
            here.set_gain(self._fs_gain(self._master))
            self._move(here)

    def _move(self, fs):
        """Go on with another synth, held notes included."""
        with self._lock:
            old, self._fs = self._fs, fs
            if old is None:             # closed meanwhile
                self._fs = None
                return
            fs.all_sounds_off(-1)
            fs.program(_DRUM_CHANNEL, 0, 128)
            progs, self._ch_prog, self._ch_vol, pans = self._ch_prog, {}, {}, self._ch_pan
            self._ch_pan = {}
            self._send_reverb()
            for h in self._live:
                prog, bank = progs.get(h.channel, (self._program, self._bank))
                self._setup_channel(fs, h.channel, prog, bank,
                                    (pans.get(h.channel, 64) - 64) / 63.0,
                                    self._ch_prog, self._ch_vol, self._ch_pan, self._balance_on)
                fs.tune_cents(h.channel, h.cents + (0.0 if h.no_bend else self._wheel * 100.0))
                old.note_off(h.channel, h.key)
                fs.note_on(h.channel, h.key, h.velocity)

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _fs_gain(level01):
        """Map our 0..1 master to FluidSynth's 0..~10 gain, gently."""
        return max(0.0, min(2.5, float(level01) * 2.0))

    def _take_channel(self):
        """A channel with nothing held on it. With all of them in use, the oldest
        held note that isn't the drone is let go."""
        if not self._idle:
            for h in self._live:
                if not h.no_bend:
                    self._drop(h)
                    break
        if not self._idle:
            return None
        return self._idle.pop(0)

    def _drop(self, h):
        """Release a sounding note (lock held). Harmless for one already gone."""
        try:
            self._live.remove(h)
        except ValueError:
            return
        self._fs.note_off(h.channel, h.key)
        self._idle.append(h.channel)

    @staticmethod
    def _setup_channel(fs, ch, prog, bank, pan, progs, vols, pans, balance=True):
        """Give a channel its instrument, level and place, sending only what
        changed since its last note."""
        if progs.get(ch) != (prog, bank):
            # A font without this variation bank still has the instrument itself
            if not fs.program(ch, prog, bank) and bank not in (0, 128):
                fs.program(ch, prog, 0)
            progs[ch] = (prog, bank)
        # Balance this instrument against the others via CC7 (channel volume), the
        # way a DAW's channel fader does. Without this, a flat SoundFont plays a
        # flute exactly as loud as a trumpet. FluidSynth squares CC7, hence the
        # root.
        bal = _gm_balance(prog) if balance and bank != 128 else 1.0
        cc7 = max(0, min(127, int(round(_BASE_CC7 * math.sqrt(bal)))))
        if vols.get(ch) != cc7:
            fs.cc(ch, 7, cc7)
            vols[ch] = cc7
        # Always compared: a reused channel would keep its last note's position
        cc10 = max(0, min(127, int(round(64 + max(-1.0, min(1.0, pan)) * 63))))
        if pans.get(ch) != cc10:
            fs.cc(ch, 10, cc10)
            pans[ch] = cc10

    # -- programs --------------------------------------------------------
    def set_program(self, gm_program, bank=0):
        self._program = max(0, min(127, int(gm_program)))
        self._bank = int(bank)

    def set_pan(self, pan):
        """Stereo position (-1 left .. +1 right) for notes that state none."""
        try:
            self._pan = max(-1.0, min(1.0, float(pan)))
        except Exception:
            self._pan = 0.0

    def program_name(self, gm_program):
        if 0 <= gm_program < len(_GM_NAMES):
            return _GM_NAMES[gm_program]
        return "Program %d" % gm_program

    # -- notes -----------------------------------------------------------
    def note_on(self, freq, velocity=None, program=None, bank=None, pan=None):
        if not self.available or not self._fs:
            return None
        if self._bus is not None and not self._bus.live:
            self._bus.board.want()
        vel = 100 if velocity is None else int(max(1, min(127, velocity)))
        key, cents = _freq_to_key_cents(freq)
        with self._lock:
            ch = self._take_channel()
            if ch is None:
                return None
            try:
                self._setup_channel(
                    self._fs, ch,
                    self._program if program is None else int(program),
                    self._bank if bank is None else int(bank),
                    self._pan if pan is None else pan,
                    self._ch_prog, self._ch_vol, self._ch_pan, self._balance_on)
                # microtone (and wheel) in force before the note starts
                self._fs.tune_cents(ch, cents + self._wheel * 100.0)
                ok = self._fs.note_on(ch, key, vel)
            except Exception:
                ok = False
            if not ok:
                self._idle.append(ch)
                return None
            h = _Handle(ch, key, cents, vel)
            self._live.append(h)
            return h

    def note_off(self, handle):
        if not self._fs or handle is None:
            return
        with self._lock:
            hs = handle if isinstance(handle, (list, tuple)) else (handle,)
            for h in hs:
                if h is not None:
                    self._drop(h)

    def stop_all(self):
        if not self._fs:
            return
        with self._lock:
            self._fs.all_sounds_off(-1)
            self._idle.extend(h.channel for h in self._live)
            self._live = []
            self._hits = []

    # -- pitch wheel -----------------------------------------------------
    def set_pitch_bend(self, semitones):
        """Bend every sounding melodic note by `semitones`. Notes flagged
        no_bend (the drone) are left where they are — matching SFEngine."""
        if not self._fs:
            return
        with self._lock:
            self._wheel = float(semitones)
            for h in self._live:
                if h.no_bend:
                    continue
                try:
                    # on top of the note's own quarter tone, never instead of it
                    self._fs.tune_cents(h.channel, h.cents + semitones * 100.0)
                except Exception:
                    pass

    def set_handle_no_bend(self, handle):
        if not handle:
            return
        hs = handle if isinstance(handle, (list, tuple)) else (handle,)
        with self._lock:
            for h in hs:
                if h is not None:
                    h.no_bend = True
                    if self._wheel and self._fs:    # it began with the wheel held
                        self._fs.tune_cents(h.channel, h.cents)

    # -- master / voicing ------------------------------------------------
    def set_master(self, level):
        try:
            self._master = max(0.05, min(1.0, float(level)))
        except Exception:
            return
        if self._fs:
            # this is the win: FluidSynth applies gain instantly to everything,
            # sounding notes included — no per-block mix scaling needed
            self._fs.set_gain(self._fs_gain(self._master))
        if self._pump is not None:
            self._pump.set_master(self._master)

    def set_master_rack(self, rack):
        """Our effects rack can't reach this sound: FluidSynth sends it to the
        device itself. Returns False so the caller can say so. (Voices played
        through set_external_render do get it.)"""
        if self._pump is not None:
            self._pump.set_master_rack(rack)
        return False

    def set_external_render(self, fn):
        """Play another engine's voices (the SFZ sampler). FluidSynth's output
        can't be shared, so a plain output of our own is opened beside it."""
        if fn is None:
            pump, self._pump = self._pump, None
            if pump is not None:
                pump.close()
            return
        if self._pump is None:
            try:
                from . import sfengine as _sfe
            except Exception:
                import sfengine as _sfe
            pump = _sfe.SFEngine(None)
            if not pump.available:
                raise RuntimeError(pump.last_error or "no sound output")
            pump.set_master(self._master)
            pump.set_reverb(*self._reverb)
            self._pump = pump
        self._pump.set_external_render(fn)

    def set_release_scale(self, scale):
        # FluidSynth uses the SF2's own envelopes; there is no per-note release
        # scaling to fake. Accepted and ignored so callers need no special case.
        pass

    def set_reverb(self, on, amount=None):
        self._reverb = (bool(on), amount)
        if self._pump is not None:
            self._pump.set_reverb(on, amount)
        if self._fs:
            self._send_reverb()

    def _send_reverb(self):
        """SF2 reverb send via CC 91 on every channel."""
        on, amount = self._reverb
        val = 40
        if amount is not None:
            try:
                val = int(max(0, min(127, round(float(amount) * 127))))
            except Exception:
                pass
        if not on:
            val = 0
        for ch in _POLY_CHANNELS + [_DRUM_CHANNEL]:
            self._fs.cc(ch, 91, val)

    def set_file_mode(self, on):
        # FluidSynth manages its own buffering; nothing to switch. Accepted so
        # the MIDI player can call it unconditionally.
        pass

    # -- percussion ------------------------------------------------------
    def has_drum_kit(self):
        """True if the font has a percussion bank. When it does not (the bundled
        one), callers use their own drum sounds instead."""
        return bool(self._kit)

    def play_drum(self, midi_key, velocity=100):
        """One hit from the font's kit. Returns None when there is no kit, which
        tells the caller to use another drum sound."""
        if not self._fs or not self._kit:
            return None
        k = int(max(0, min(127, midi_key)))
        v = int(max(1, min(127, velocity)))
        with self._lock:
            ok = self._fs.note_on(_DRUM_CHANNEL, k, v)
        if ok:
            self._release_later(_DRUM_CHANNEL, k)
        return True if ok else None

    def play_perc(self, freq, gm_program, velocity=100):
        """A pitched one-shot (metronome, rhythm click) on a melodic program."""
        h = self.note_on(freq, velocity=velocity, program=gm_program, bank=0, pan=0.0)
        if h is None:
            return None
        self._release_later(h.channel, h.key, h)
        return h

    def _release_later(self, channel, key, handle=None):
        """Queue the note-off of a hit nobody else will release. One timer serves
        them all, so a busy rhythm doesn't start a thread per drum."""
        with self._lock:
            # a new hit of the same drum postpones the earlier one's release
            self._hits = [x for x in self._hits
                          if handle is not None or x[1:3] != (channel, key)]
            self._hits.append((time.monotonic() + _HIT_SECONDS, channel, key, handle))
            if self._hit_timer is None:
                self._arm(_HIT_SECONDS)

    def _arm(self, delay):
        t = threading.Timer(delay, self._release_hits)
        t.daemon = True
        self._hit_timer = t
        t.start()

    def _release_hits(self):
        with self._lock:
            self._hit_timer = None
            if not self._fs:
                return
            now = time.monotonic()
            due = [x for x in self._hits if x[0] <= now + 0.01]
            self._hits = [x for x in self._hits if x[0] > now + 0.01]
            for _t, ch, key, h in due:
                if h is not None:
                    self._drop(h)
                else:
                    self._fs.note_off(ch, key)
            if self._hits:
                self._arm(max(0.02, self._hits[0][0] - now))

    # -- offline rendering -----------------------------------------------
    def render_notes_offline(self, notes, n_pairs, should_cancel=None, progress=None):
        """Render a whole performance with FluidSynth itself, so an exported file
        is the sound the user heard. Uses a synth of its own: live playing is not
        disturbed.

        notes: (start_sample, length, freq, velocity, pan, program, is_perc,
        midi_key, bank). Returns an interleaved stereo array('d'), or None if it
        can't be done."""
        fs = self._module.FluidSynth()
        try:
            if not fs.start(soundfont_path=self._path, gain=self._fs_gain(0.9),
                            live=False,
                            extra_dirs=self._dirs, channels=_CHANNELS) \
                    or fs.sfont_id < 0:
                return None
            fs.program(_DRUM_CHANNEL, 0, 128)
            events = []
            for i, n in enumerate(notes):
                events.append((n[0], 1, i))
                if n[0] + n[1] < n_pairs:
                    # long enough for a drum to ring, as in live playing
                    length = max(n[1], 44100) if n[6] else n[1]
                    events.append((n[0] + length, 0, i))
            events.sort()
            idle = list(_POLY_CHANNELS)
            held = {}
            progs, vols, pans = {}, {}, {}
            out = array.array("d")
            pos = 0

            def advance(to):
                """Render up to a sample position, in pieces small enough to stay
                cancellable."""
                nonlocal pos
                while pos < to:
                    k = min(to - pos, 16384)
                    pcm = fs.render_floats(k)
                    if len(pcm) != 2 * k:
                        raise RuntimeError("FluidSynth stopped rendering")
                    out.extend(array.array("d", pcm))
                    pos += k
                    if should_cancel is not None and should_cancel():
                        return False
                return True
            for done, (at, on, i) in enumerate(events):
                if at >= n_pairs:
                    break
                # 64 samples is FluidSynth's own timing grid
                if not advance(at):
                    return None
                _s, _l, freq, vel, pan, prog, perc, midi_key, bank = notes[i]
                vel = max(1, min(127, int(vel)))
                if perc:
                    if on:
                        fs.note_on(_DRUM_CHANNEL, int(midi_key), vel)
                    else:
                        fs.note_off(_DRUM_CHANNEL, int(midi_key))
                elif on:
                    if not idle:        # more notes at once than channels
                        old = next(iter(held))
                        ch, key = held.pop(old)
                        fs.note_off(ch, key)
                        idle.append(ch)
                    ch = idle.pop(0)
                    key, cents = _freq_to_key_cents(freq)
                    self._setup_channel(fs, ch, prog, bank, pan, progs, vols, pans)
                    fs.tune_cents(ch, cents)
                    fs.note_on(ch, key, vel)
                    held[i] = (ch, key)
                elif i in held:
                    ch, key = held.pop(i)
                    fs.note_off(ch, key)
                    idle.append(ch)
                if progress is not None and done % 32 == 0:
                    progress(done / float(len(events)))
            if not advance(n_pairs):
                return None
            return out
        finally:
            fs.stop()

    # -- lifecycle -------------------------------------------------------
    def close(self):
        self.available = False
        # under the lock: a release timer must never reach a freed synth
        if self._bus is not None:
            self._bus.close()
        with self._lock:
            fs, self._fs = self._fs, None
            here, self._here = self._here, None
            timer, self._hit_timer = self._hit_timer, None
        if timer is not None:
            timer.cancel()
        if fs:
            try:
                fs.stop()
            except Exception:
                pass
        if here is not None:
            here.stop()
        pump, self._pump = self._pump, None
        if pump is not None:
            pump.close()

    def describe(self):
        if not self.available:
            return "FluidSynth engine unavailable: %s" % (self.last_error or "")
        return "SoundFont playback is running through FluidSynth (stable looping, instant master volume)."
