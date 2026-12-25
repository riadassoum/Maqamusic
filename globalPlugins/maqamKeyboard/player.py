# -*- coding: utf-8 -*-
"""
player.py — plays a Score through the add-on's engines (FOUNDATION for v3.0).

A ScorePlayer walks a Score (from a MIDI file, the editor, or imported sheet
music) and sounds it in real time through either the built-in synth or the
SoundFont engine. It runs on its own thread, supports stop and (later)
pause/seek, and reports progress so an accessible UI can follow along.

This is the bridge between the music model (score.py / midifile.py) and the
audio engines that already exist. It's a foundation: the core scheduling loop
works; richer transport (looping, seeking, per-track mute/solo, count-in) can be
layered on without changing the interface.

The player is engine-agnostic: it is handed something with `note_on(freq,
velocity)` and `note_off(handle)` (both the SoundFont engine and a small adapter
over the built-in synth satisfy this), so it never needs to know which engine is
in use.
"""

import bisect
import inspect
import threading
import time


# Map a General MIDI program (0..127) to the nearest-sounding built-in synth
# instrument (indices into synth.INSTRUMENTS), so a multi-instrument MIDI file
# played on the built-in engine voices each part with a fitting timbre. This is
# by GM family; unmapped programs fall back to a sensible default. Built-in set:
# 0 Qanun 1 Oud 2 Buzuq 3 Santur 4 Ney 5 Accordion 6 Strings 7 Organ 8 Rabab
# 9 Kawala 10 Saz 11 Mizmar 12 Harmonium 13 Cello 14 Marimba 15 Pad 16 Bell
# 17 E-Piano 18 Bass 19 Choir 20 Tanbur 21 Joza 22 Mandolin 23 Sitar 24 Clarinet
# 25 Trumpet 26 Sine Flute 27 Glass 28 Zurna 29 Bowed Pad 30 Music Box 31 Drone.
def _gm_to_synth_instrument(program):
    p = max(0, min(127, int(program)))
    # Pianos 0-7 -> E-Piano / Music Box; Chromatic perc 8-15 -> Marimba/Bell
    if p <= 5:
        return 17           # E-Piano
    if p <= 7:
        return 30           # Music Box (harpsichord/clav-ish)
    if p == 8 or p == 9:
        return 30           # celesta/glockenspiel -> Music Box
    if p <= 13:
        return 14           # music box / vibraphone / marimba -> Marimba
    if p <= 15:
        return 16           # bells / tubular -> Bell
    if p <= 23:
        return 7            # organs/accordion -> Organ
    if p <= 31:
        return 1            # guitars -> Oud
    if p <= 39:
        return 18           # basses -> Bass
    if p == 40 or p == 41:
        return 21           # violin / viola -> Joza (bowed)
    if p == 42 or p == 43:
        return 13           # cello / contrabass -> Cello
    if p <= 47:
        return 6            # tremolo/pizz/harp/timpani -> Strings
    if p <= 51:
        return 6            # string/synth ensembles -> Strings
    if p <= 54:
        return 19           # choir / voice -> Choir
    if p <= 55:
        return 6            # orchestra hit -> Strings
    if p <= 63:
        return 25           # brass -> Trumpet
    if p <= 67:
        return 24           # saxes -> Clarinet
    if p <= 71:
        return 24           # oboe/EH/bassoon/clarinet -> Clarinet
    if p == 72 or p == 73:
        return 4            # piccolo/flute -> Ney
    if p <= 79:
        return 26           # recorder/whistle/ocarina -> Sine Flute
    if p <= 87:
        return 2            # synth leads -> Buzuq
    if p <= 95:
        return 15           # synth pads -> Pad
    if p <= 103:
        return 27           # synth FX -> Glass
    if p == 104:
        return 23           # sitar
    if p == 105:
        return 0            # banjo -> Qanun
    if p == 106 or p == 107:
        # Shamisen / Koto: Arabic MIDI authors routinely pick these GM plucked
        # zithers as a stand-in for the qanun (the corpus uses Koto heavily this
        # way), so map them to the add-on's Qanun rather than the generic Saz.
        return 0            # -> Qanun
    if p <= 111:
        return 10           # kalimba/bagpipe/etc -> Saz
    if p <= 119:
        return 14           # tuned percussion -> Marimba
    return 31               # sound effects / unknown -> Deep Drone


# Synthesised drum voices for the built-in engine, by GM percussion key.
# Each entry is (frequency, partials, decay_seconds, noise_amount, amp). Kicks
# are low with a fast body and little noise; snares and claps are mid with heavy
# noise; hi-hats are high with very fast noise; cymbals are high with a longer
# noise wash; toms/congas/bongos are tuned bodies. All are SHORT and one-shot.
# The synthesised-drum recipes live in synth.py (the lowest-level audio module) so
# the live Percussion Kit and this MIDI-player drum path always use the very same
# sounds. We import them here; if that ever fails we keep a local copy identical to
# synth's, so drums still sound right either way (and never collapse to one sound).
try:
    import synth as _synthmod
    _DRUM_SYNTH = _synthmod.DRUM_SYNTH
    _DRUM_SYNTH_DEFAULT = _synthmod.DRUM_SYNTH_DEFAULT
except Exception:
    _DRUM_SYNTH = {
        27: (9000.0, [1], 0.04, 1.0, 0.4), 28: (5000.0, [1], 0.05, 1.0, 0.4),
        29: (3000.0, [1], 0.08, 0.9, 0.4), 30: (2500.0, [1], 0.08, 0.9, 0.4),
        31: (1500.0, [1, 0.5], 0.05, 0.3, 0.5), 32: (1400.0, [1, 0.5], 0.05, 0.3, 0.5),
        33: (1200.0, [1, 0.5], 0.05, 0.3, 0.5), 34: (1000.0, [1, 0.5], 0.06, 0.3, 0.5),
        35: (60.0, [1, 0.5], 0.18, 0.15, 0.95), 36: (70.0, [1, 0.5], 0.16, 0.12, 0.95),
        37: (400.0, [1, 0.7], 0.05, 0.4, 0.6),
        38: (190.0, [1, 0.6], 0.13, 0.85, 0.8), 40: (210.0, [1, 0.6], 0.12, 0.9, 0.8),
        39: (1000.0, [1], 0.10, 0.95, 0.7),
        41: (90.0, [1, 0.4], 0.22, 0.2, 0.85), 43: (110.0, [1, 0.4], 0.22, 0.2, 0.85),
        45: (140.0, [1, 0.4], 0.20, 0.2, 0.85), 47: (170.0, [1, 0.4], 0.20, 0.2, 0.85),
        48: (200.0, [1, 0.4], 0.18, 0.2, 0.85), 50: (240.0, [1, 0.4], 0.18, 0.2, 0.85),
        42: (8000.0, [1], 0.045, 1.0, 0.5), 44: (8000.0, [1], 0.07, 1.0, 0.5),
        46: (9000.0, [1], 0.28, 1.0, 0.45),
        49: (6000.0, [1], 0.7, 1.0, 0.55), 57: (6500.0, [1], 0.7, 1.0, 0.55),
        51: (7000.0, [1], 0.5, 1.0, 0.4), 59: (7000.0, [1], 0.5, 1.0, 0.4),
        52: (5500.0, [1], 0.8, 1.0, 0.5), 55: (6000.0, [1], 0.6, 1.0, 0.5),
        53: (1800.0, [1, 0.6, 0.4], 0.4, 0.5, 0.5),
        56: (820.0, [1, 0.5], 0.10, 0.3, 0.6),
        54: (1200.0, [1, 0.5], 0.15, 0.8, 0.5),
        58: (300.0, [1], 0.25, 0.7, 0.5),
        60: (520.0, [1, 0.5], 0.14, 0.25, 0.7), 61: (380.0, [1, 0.5], 0.16, 0.25, 0.7),
        62: (430.0, [1, 0.5], 0.13, 0.3, 0.7), 63: (330.0, [1, 0.5], 0.15, 0.3, 0.7),
        64: (260.0, [1, 0.5], 0.17, 0.3, 0.7),
        65: (380.0, [1, 0.5], 0.13, 0.3, 0.65), 66: (300.0, [1, 0.5], 0.15, 0.3, 0.65),
        67: (900.0, [1, 0.6], 0.10, 0.2, 0.6), 68: (760.0, [1, 0.6], 0.10, 0.2, 0.6),
        69: (6000.0, [1], 0.10, 1.0, 0.4), 70: (7000.0, [1], 0.08, 1.0, 0.4),
        71: (2200.0, [1], 0.12, 0.9, 0.45), 72: (2000.0, [1], 0.22, 0.9, 0.45),
        73: (1100.0, [1], 0.10, 0.7, 0.5), 74: (900.0, [1], 0.14, 0.7, 0.5),
        75: (1500.0, [1, 0.5], 0.06, 0.2, 0.6),
        76: (820.0, [1, 0.5], 0.08, 0.2, 0.6), 77: (700.0, [1, 0.5], 0.08, 0.2, 0.6),
        78: (1300.0, [1], 0.12, 0.8, 0.45), 79: (1100.0, [1], 0.14, 0.8, 0.45),
        80: (2600.0, [1, 0.4], 0.30, 0.3, 0.4), 81: (2600.0, [1, 0.4], 0.5, 0.3, 0.4),
        82: (7000.0, [1], 0.10, 1.0, 0.4),
        83: (2400.0, [1, 0.5], 0.3, 0.5, 0.45),
        84: (3000.0, [1, 0.5], 0.6, 0.4, 0.4),
        85: (1200.0, [1], 0.05, 0.3, 0.55),
        86: (80.0, [1, 0.4], 0.20, 0.2, 0.85), 87: (100.0, [1, 0.4], 0.20, 0.2, 0.85),
        26: (8000.0, [1], 0.045, 1.0, 0.4),
        88: (3200.0, [1, 0.5], 0.3, 0.5, 0.4), 89: (2800.0, [1, 0.5], 0.3, 0.5, 0.4),
        90: (7500.0, [1], 0.09, 1.0, 0.4), 91: (7000.0, [1], 0.10, 1.0, 0.4),
        92: (900.0, [1, 0.4], 0.35, 0.85, 0.4), 93: (820.0, [1, 0.4], 0.35, 0.85, 0.4),
    }
    _DRUM_SYNTH_DEFAULT = (250.0, [1], 0.12, 0.6, 0.6)


def tick_clock(score):
    """A fast tick -> seconds function for one pass over a score. The tempo map is
    walked once here; Score.ticks_to_seconds walks it for every note, which takes
    many seconds on a file with a tempo change on each beat."""
    tpq = float(score.ticks_per_quarter or 480)
    ticks, secs, rates = [0], [0.0], [60.0 / (score.tempos[0].bpm * tpq)]
    for te in sorted(score.tempos, key=lambda e: e.tick):
        t = max(0, te.tick)
        at = secs[-1] + (t - ticks[-1]) * rates[-1]
        rate = 60.0 / (te.bpm * tpq)
        if t == ticks[-1]:
            rates[-1] = rate
        else:
            ticks.append(t)
            secs.append(at)
            rates.append(rate)

    def clock(tick):
        i = max(0, bisect.bisect_right(ticks, tick) - 1)
        return max(0.0, secs[i] + (tick - ticks[i]) * rates[i])
    return clock


class EngineAdapter(object):
    """Wraps the built-in Synth so it presents the same note_on/note_off
    interface the SoundFont engine already has. This lets the player treat both
    engines identically."""

    def __init__(self, synth, instrument_index=0):
        self._synth = synth
        self.instrument_index = instrument_index
        self.pan = 0.0

    def set_program(self, gm_program):
        # Map the GM program to a built-in instrument index. The built-in synth's
        # instrument list has far fewer than 128 entries, so storing the raw GM
        # number here would select the wrong instrument or an out-of-range index
        # (which plays nothing) — this is why, before, only the drum track sounded
        # when playing through the built-in engine. Mapping it here means every
        # layer plays with its proper built-in voice.
        try:
            self.instrument_index = _gm_to_synth_instrument(gm_program)
        except Exception:
            self.instrument_index = 0

    def set_pan(self, pan):
        """Stereo position for subsequent notes (-1 left .. +1 right)."""
        try:
            self.pan = float(pan)
        except Exception:
            self.pan = 0.0

    def note_on(self, freq, velocity=100, program=None, bank=None, pan=None):
        """Start a note. When a program is given it is mapped to a built-in
        instrument for THIS note only, so overlapping notes from different
        instruments are voiced correctly (true multi-timbral polyphony) without
        disturbing any other sounding note. pan places it in the stereo image."""
        inst = self.instrument_index
        if program is not None:
            inst = _gm_to_synth_instrument(program)
        voice_pan = pan if pan is not None else self.pan
        try:
            return self._synth.play(inst, freq, short=False, loop=True,
                                    pan=voice_pan, velocity=velocity)
        except Exception:
            return None

    def note_off(self, handle):
        if handle is None:
            return
        try:
            self._synth.release(handle)
        except Exception:
            pass

    def play_drum(self, midi_key, velocity=100):
        """Play a General MIDI percussion sound on the built-in synth as a real,
        SHORT one-shot — a noise burst for hats/snares/cymbals, a low decaying
        body for kicks and toms — rather than a held pitched tone. This is what
        makes the built-in engine play drums from a MIDI file correctly instead
        of leaving a continuous high note ringing. The sound decays on its own
        and is never looped. Returns a truthy marker so the caller knows the drum
        was handled (the underlying tone is fire-and-forget)."""
        # Use the synth's own drum method so the MIDI-player drum path and the live
        # Percussion Kit sound identical, and so the drum's NOISE is preserved (a
        # snare/hi-hat/cymbal is mostly noise; routing through a plain tone would
        # drop it and make them all sound like pitched blips).
        try:
            self._synth.play_drum(int(midi_key), velocity=velocity,
                                  pan=getattr(self, "pan", 0.0))
            return True
        except Exception:
            pass
        # fallback: a plain tone if play_drum isn't available for any reason
        spec = _DRUM_SYNTH.get(int(midi_key), _DRUM_SYNTH_DEFAULT)
        freq, partials, decay, noise, amp = spec
        vel = max(1, min(127, velocity)) / 127.0
        try:
            self._synth.play_tone(freq, partials=list(partials), decay=decay,
                                  sustain=False, amp=amp * (0.4 + 0.6 * vel),
                                  loop=False, attack=0.001)
        except Exception:
            pass
        # return a non-None marker: the drum was handled even though the tone is
        # fire-and-forget (there is no handle to release).
        return True


class ScorePlayer(object):
    """Plays a Score on a background thread.

    engine: an object with note_on(freq, velocity)->handle and note_off(handle).
    on_progress: optional callback(seconds, total_seconds) for a UI.
    """

    def __init__(self, engine, a4=440.0):
        self.engine = engine
        self.a4 = a4
        self._thread = None
        self._stop = threading.Event()
        self._playing = False
        self.on_progress = None
        self.on_finished = None   # called once when playback reaches the end
        self.on_started = None    # called(start_perf_counter) when playback begins
        self.audio_start_time = None

    @property
    def is_playing(self):
        return self._playing

    def play(self, score):
        """Start playing the score from the beginning. Non-blocking."""
        self.stop()
        # a new flag, not the old one cleared: a previous run that is still on its
        # way out must not come back to life beside this one
        self._stop = stop = threading.Event()
        self._playing = True
        self._thread = threading.Thread(target=self._run, args=(score, stop))
        self._thread.daemon = True
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            try:
                self._thread.join(timeout=0.5)
            except Exception:
                pass
        self._playing = False

    def _run(self, score, stop):
        reached_end = False
        handles = {}
        try:
            # Build a flat, time-ordered list of events. Each carries its track's
            # GM program so the engine can (optionally) switch instrument per
            # note — the basis for each layer keeping its own sound. Percussion
            # tracks (channel 9 / is_percussion) are tagged so their notes are
            # played as one-shot drum hits, never as held melodic notes.
            events = []
            clock = tick_clock(score)
            note_pan = {}   # id(note) -> the note's own track pan (CC10)
            for tr in score.tracks:
                prog = tr.program
                is_perc = bool(getattr(tr, "is_percussion", False) or
                               getattr(tr, "channel", None) == 9)
                tr_pan = float(getattr(tr, "pan", 0.0) or 0.0)
                for n in tr.notes:
                    if abs(tr_pan) > 0.001:
                        note_pan[id(n)] = tr_pan
                    on_s = clock(n.start)
                    off_s = clock(n.end)
                    bank = getattr(tr, "bank", 0) or 0
                    events.append((on_s, 0, n, prog, is_perc, bank))
                    events.append((off_s, 1, n, prog, is_perc, bank))
            # note-offs before note-ons at the same instant keeps voices tidy
            events.sort(key=lambda e: (e[0], -e[1]))
            total = clock(score.length_ticks())

            # does the engine let us choose the instrument per note?
            can_set_program = hasattr(self.engine, "set_program")
            can_drum = hasattr(self.engine, "play_drum")
            can_perc = hasattr(self.engine, "play_perc")
            can_synth_drum = hasattr(self.engine, "synth_drum")
            # An engine that takes the program with each note is never switched
            # globally: that would leave the user's own instrument changed.
            try:
                params = inspect.signature(self.engine.note_on).parameters
                per_note = "program" in params and "pan" in params
            except (TypeError, ValueError):
                per_note = False
            cur_program = None

            handles.clear()  # id(note) -> engine handle
            start_wall = time.perf_counter()
            self.audio_start_time = start_wall
            try:
                if self.on_started:
                    self.on_started(start_wall)
            except Exception:
                pass
            i = 0
            n_events = len(events)
            last_progress = 0.0
            while i < n_events and not stop.is_set():
                ev_time = events[i][0]
                now = time.perf_counter() - start_wall
                if now < ev_time:
                    # sleep until the next event, capped so stop/progress stay
                    # responsive. Sleeping precisely (instead of fixed small naps)
                    # keeps the playback thread from repeatedly waking and
                    # stealing the GIL from the audio thread, which reduces
                    # glitching.
                    delay = ev_time - now
                    if self.on_progress and (now - last_progress) > 0.1:
                        try:
                            self.on_progress(now, total)
                        except Exception:
                            pass
                        last_progress = now
                    stop.wait(min(delay, 0.05))
                    continue
                # fire all events due now in one batch, using a single clock
                # reading so notes sharing a timestamp start together (no drift)
                batch_now = time.perf_counter() - start_wall
                while i < n_events and not stop.is_set():
                    if events[i][0] > batch_now:
                        break
                    ev_time, kind, note, prog, is_perc, bank = events[i]
                    if kind == 0:  # note on
                        if is_perc:
                            done = False
                            if can_drum:
                                try:
                                    if self.engine.play_drum(note.pitch_midi, note.velocity) is not None:
                                        done = True
                                except Exception:
                                    pass
                            if not done and can_synth_drum:
                                try:
                                    done = self.engine.synth_drum(
                                        note.pitch_midi, note.velocity) is not None
                                except Exception:
                                    pass
                            if not done and can_perc:
                                try:
                                    import midiplayer as _mp
                                    gmap, dft = _mp._GM_DRUM_MAP, _mp._DEFAULT_DRUM
                                except Exception:
                                    gmap, dft = {}, (250.0, 119)
                                freq, gm = gmap.get(note.pitch_midi, dft)
                                try:
                                    self.engine.play_perc(freq, gm, note.velocity)
                                    done = True
                                except Exception:
                                    pass
                            i += 1
                            continue
                        if can_set_program and not per_note and prog != cur_program:
                            try:
                                self.engine.set_program(prog)
                                cur_program = prog
                            except Exception:
                                pass
                        freq = note.frequency(self.a4)
                        pan = note_pan.get(id(note), 0.0)
                        try:
                            if per_note:
                                h = self.engine.note_on(freq, note.velocity, prog,
                                                        bank, pan)
                            else:
                                h = self.engine.note_on(freq, note.velocity, pan=pan)
                        except TypeError:
                            # engine's note_on doesn't accept pan
                            h = self.engine.note_on(freq, note.velocity)
                        handles[id(note)] = h
                    else:          # note off
                        h = handles.pop(id(note), None)
                        if h is not None:
                            try:
                                self.engine.note_off(h)
                            except Exception:
                                pass
                    i += 1
                continue
            reached_end = not stop.is_set()
        finally:
            # whatever happened, nothing may be left ringing
            for h in handles.values():
                if h is not None:
                    try:
                        self.engine.note_off(h)
                    except Exception:
                        pass
            if self._stop is stop:      # else a newer run is already playing
                self._playing = False
        if reached_end and self.on_finished:
            try:
                self.on_finished()
            except Exception:
                pass
