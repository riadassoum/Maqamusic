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
so we get the microtones the same way the rest of the add-on does: by pitch-bend.
To let overlapping notes bend independently (a held drone at one pitch, a bent
melody note at another) each sounding note is given its OWN MIDI channel from a
small rotating pool, with a wide bend range set once per channel. That is the
standard MPE-style trick and it makes every quarter tone land exactly.
"""

import math
import threading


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


# The bend range we give every melodic channel, in semitones. Two is plenty for
# quarter tones and keeps the pitch-wheel resolution fine.
_BEND_SEMIS = 2

# How many channels we rotate through for independent per-note bends. Channel 9
# is reserved for percussion by GM convention, so we skip it.
_POLY_CHANNELS = [c for c in range(16) if c != 9]
_DRUM_CHANNEL = 9


class _Handle(object):
    """What note_on hands back and note_off takes: the channel and key that are
    sounding, plus whether the pitch wheel is allowed to move them."""
    __slots__ = ("channel", "key", "no_bend")

    def __init__(self, channel, key):
        self.channel = channel
        self.key = key
        self.no_bend = False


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
        self._rr = 0                     # round-robin index into the channel pool
        self._live = []                  # currently sounding handles
        self._master = max(0.05, min(1.0, float(gain)))
        self._ch_vol = {}                # channel -> last CC7 value we sent
        self._ch_prog = {}               # channel -> last (program, bank) we set
        self._balance_on = True          # apply GM loudness balancing
        try:
            fs = fluidsynth_module.FluidSynth()
            ok = fs.start(soundfont_path=soundfont_path,
                          gain=self._fs_gain(self._master),
                          extra_dirs=extra_dirs)
            if not ok:
                self.last_error = fs.last_error or "FluidSynth did not start"
                return
            self._fs = fs
            # give every melodic channel a wide, known bend range so our cents
            # maths lands, and select the default program on each
            for ch in _POLY_CHANNELS:
                fs.set_bend_range(ch, _BEND_SEMIS)
                fs.program(ch, self._program, self._bank)
            # percussion: GM bank 128 on the drum channel
            try:
                fs.program(_DRUM_CHANNEL, 0, 128)
            except Exception:
                pass
            self.available = True
        except Exception as e:
            self.last_error = "FluidSynth engine: %s" % e
            self._fs = None

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _fs_gain(level01):
        """Map our 0..1 master to FluidSynth's 0..~10 gain, gently."""
        return max(0.0, min(2.5, float(level01) * 2.0))

    def _next_channel(self):
        ch = _POLY_CHANNELS[self._rr % len(_POLY_CHANNELS)]
        self._rr += 1
        return ch

    # -- programs --------------------------------------------------------
    def set_program(self, gm_program, bank=0):
        self._program = max(0, min(127, int(gm_program)))
        self._bank = int(bank)
        if not self._fs:
            return
        try:
            for ch in _POLY_CHANNELS:
                self._fs.program(ch, self._program, self._bank)
                self._ch_prog[ch] = (self._program, self._bank)
                # refresh the balance for the new instrument on this channel
                if self._balance_on:
                    bal = _gm_balance(self._program) if self._bank != 128 else 1.0
                    cc7 = max(0, min(127, int(round(_BASE_CC7 * bal))))
                    self._fs.cc(ch, 7, cc7)
                    self._ch_vol[ch] = cc7
        except Exception:
            pass

    def program_name(self, gm_program):
        if 0 <= gm_program < len(_GM_NAMES):
            return _GM_NAMES[gm_program]
        return "Program %d" % gm_program

    # -- notes -----------------------------------------------------------
    def note_on(self, freq, velocity=None, program=None, bank=None, pan=None):
        if not self.available or not self._fs:
            return None
        vel = 100 if velocity is None else int(max(1, min(127, velocity)))
        key, cents = _freq_to_key_cents(freq)
        with self._lock:
            ch = self._next_channel()
            try:
                # per-note program/bank if the caller asked for one (multi-timbral).
                # Only re-select when it actually changes on this channel — a
                # redundant program change on every note is wasteful and can glitch.
                p = self._program if program is None else int(program)
                b = self._bank if bank is None else int(bank)
                if self._ch_prog.get(ch) != (p, b):
                    self._fs.program(ch, p, b)
                    self._ch_prog[ch] = (p, b)
                # Balance this instrument against the others via CC7 (channel
                # volume). Without this, a flat SoundFont plays a flute exactly
                # as loud as a trumpet — the "everything the same volume" problem.
                # Velocity still shapes each note; this sets the instrument's
                # overall level in the mix, the way a DAW's channel fader does.
                if self._balance_on:
                    bal = _gm_balance(p) if b != 128 else 1.0
                    cc7 = int(round(_BASE_CC7 * bal))
                    cc7 = max(0, min(127, cc7))
                    if self._ch_vol.get(ch) != cc7:
                        self._fs.cc(ch, 7, cc7)
                        self._ch_vol[ch] = cc7
                # pan, if any, via CC 10 (0..127, 64 = centre)
                if pan:
                    cc = int(round(64 + max(-1.0, min(1.0, pan)) * 63))
                    self._fs.cc(ch, 10, max(0, min(127, cc)))
                # microtone via pitch bend on this note's own channel
                if cents:
                    self._fs.bend_cents(ch, cents, _BEND_SEMIS)
                else:
                    self._fs.bend_cents(ch, 0.0, _BEND_SEMIS)
                self._fs.note_on(ch, key, vel)
            except Exception:
                return None
            h = _Handle(ch, key)
            self._live.append(h)
            return h

    def note_off(self, handle):
        if not self._fs or handle is None:
            return
        with self._lock:
            hs = handle if isinstance(handle, (list, tuple)) else (handle,)
            for h in hs:
                if h is None:
                    continue
                try:
                    self._fs.note_off(h.channel, h.key)
                except Exception:
                    pass
                try:
                    self._live.remove(h)
                except ValueError:
                    pass

    def stop_all(self):
        if not self._fs:
            return
        with self._lock:
            try:
                self._fs.all_notes_off(-1)
            except Exception:
                pass
            self._live = []

    # -- pitch wheel -----------------------------------------------------
    def set_pitch_bend(self, semitones):
        """Bend every sounding melodic note by `semitones`. Notes flagged
        no_bend (the drone) are left where they are — matching SFEngine."""
        if not self._fs:
            return
        with self._lock:
            for h in self._live:
                if h.no_bend:
                    continue
                try:
                    self._fs.bend_cents(h.channel, semitones * 100.0, _BEND_SEMIS)
                except Exception:
                    pass

    def set_handle_no_bend(self, handle):
        if not handle:
            return
        hs = handle if isinstance(handle, (list, tuple)) else (handle,)
        for h in hs:
            if h is not None:
                h.no_bend = True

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

    def set_release_scale(self, scale):
        # FluidSynth uses the SF2's own envelopes; there is no per-note release
        # scaling to fake. Accepted and ignored so callers need no special case.
        pass

    def set_reverb(self, on, amount=None):
        # SF2 reverb send via CC 91 on every channel.
        if not self._fs:
            return
        val = 40 if on else 0
        if amount is not None:
            try:
                val = int(max(0, min(127, round(float(amount) * 127))))
            except Exception:
                pass
        try:
            for ch in _POLY_CHANNELS:
                self._fs.cc(ch, 91, val)
        except Exception:
            pass

    def set_file_mode(self, on):
        # FluidSynth manages its own buffering; nothing to switch. Accepted so
        # the MIDI player can call it unconditionally.
        pass

    # -- percussion ------------------------------------------------------
    def play_drum(self, midi_key, velocity=100):
        if not self._fs:
            return
        try:
            k = int(max(0, min(127, midi_key)))
            v = int(max(1, min(127, velocity)))
            self._fs.note_on(_DRUM_CHANNEL, k, v)
            # drums are one-shots; release promptly so the channel frees up
            self._fs.note_off(_DRUM_CHANNEL, k)
        except Exception:
            pass

    def play_perc(self, freq, gm_program, velocity=100):
        # Route a pitched-percussion hit through an ordinary melodic voice.
        h = self.note_on(freq, velocity=velocity, program=gm_program)
        if h is not None:
            # a short life; the caller doesn't hold perc handles
            try:
                self._fs.note_off(h.channel, h.key)
            except Exception:
                pass

    # -- lifecycle -------------------------------------------------------
    def close(self):
        self.available = False
        if self._fs:
            try:
                self._fs.stop()
            except Exception:
                pass
        self._fs = None

    def describe(self):
        if not self.available:
            return "FluidSynth engine unavailable: %s" % (self.last_error or "")
        return "SoundFont playback is running through FluidSynth (stable looping, instant master volume)."
