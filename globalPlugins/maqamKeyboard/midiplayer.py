# -*- coding: utf-8 -*-
"""
midiplayer.py — full General-MIDI multi-timbral player (V3 BACKBONE, dormant).

The goal of version 3.0's MIDI player is to play any standard MIDI file the way
it was meant to sound — the right instrument on every track, percussion on the
drum channel, all voices at once — like a media player, but tuned for this
add-on's engines and able to keep quarter tones when they are present. This
module is that player.

It improves on the simple ScorePlayer (player.py) in the ways that matter for
real GM files:
  * Multi-timbral: it tracks the program (instrument) per MIDI channel and tags
    every note with the instrument it should sound with, so a flute line and a
    piano line play with their own voices at the same time.
  * Percussion: notes on channel 9 (General MIDI's drum channel) are routed to
    percussion sounds rather than pitched notes.
  * Smooth scheduling: events are pre-sorted and the loop sleeps in small slices,
    so timing stays tight and stop/seek stay responsive even in dense files.
  * Engine-agnostic: it drives anything exposing note_on/note_off (+ optional
    set_program / play_perc), so either of the add-on's engines can render it.

It is part of the 3.0 backbone and is NOT exposed to the user yet. The aim is to
have it fully correct and bug-free here so that when 3.0 opens, it is ready.

Pure logic + threading; no direct audio or NVDA. Depends on score.py.
"""

import threading
import time

try:
    from . import player as _player
except Exception:       # flat import, as the add-on itself does
    import player as _player

try:
    import inspect as _inspect
except Exception:
    _inspect = None


def _accepts_program(engine):
    return _accepts(engine, "program")


def _accepts(engine, name):
    """True if the engine's note_on accepts this keyword. With 'program' it can
    bind each voice to its own instrument for genuine multi-timbral polyphony."""
    fn = getattr(engine, "note_on", None)
    if fn is None:
        return False
    if _inspect is not None:
        try:
            sig = _inspect.signature(fn)
            return name in sig.parameters
        except (ValueError, TypeError):
            pass
    # fall back to probing the function's argument names
    try:
        code = fn.__func__.__code__ if hasattr(fn, "__func__") else fn.__code__
        return name in code.co_varnames[:code.co_argcount]
    except Exception:
        return False


# General MIDI percussion note -> (representative frequency, GM melodic program
# used to voice it). The bundled soundfont is synthesised and has no dedicated
# drum kit, so each drum is rendered with the closest-sounding melodic program at
# a pitch chosen to read as that drum. Programs: 116 Taiko (deep, for kicks/toms),
# 115 Woodblock (sharp, for snares/clicks), 119 Synth Drum, 127 Gunshot (noisy,
# for cymbals/hats). Velocities are preserved so dynamics come through.
_GM_DRUM_MAP = {
    27: (1500.0, 127), 28: (1400.0, 127), 29: (1300.0, 127), 30: (1200.0, 127),
    31: (700.0, 115), 32: (650.0, 115), 33: (600.0, 115), 34: (550.0, 115),
    35: (70.0, 116), 36: (80.0, 116),     # acoustic / bass drum -> deep Taiko
    37: (260.0, 115),                      # side stick -> Woodblock
    38: (200.0, 119), 40: (220.0, 119),    # snares -> Synth Drum
    39: (300.0, 127),                      # hand clap -> noisy Gunshot
    41: (110.0, 116), 43: (130.0, 116),    # low toms -> Taiko
    45: (160.0, 116), 47: (185.0, 116),    # mid toms
    48: (210.0, 116), 50: (235.0, 116),    # high toms
    42: (1300.0, 127), 44: (1200.0, 127),  # closed hi-hat -> short noisy
    46: (1500.0, 127),                     # open hi-hat
    49: (800.0, 127), 57: (850.0, 127),    # crash cymbals
    51: (1000.0, 127), 59: (1050.0, 127),  # ride cymbals
    52: (900.0, 127), 55: (1100.0, 127),   # china / splash
    53: (1000.0, 119), 56: (800.0, 115),   # ride bell / cowbell -> Woodblock
    54: (600.0, 119),                      # tambourine
    58: (300.0, 127),                      # vibraslap
    60: (400.0, 116), 61: (340.0, 116),    # bongos
    62: (300.0, 116), 63: (260.0, 116), 64: (220.0, 116),  # congas
    65: (280.0, 116), 66: (240.0, 116),    # timbales
    67: (520.0, 115), 68: (480.0, 115),    # agogo -> Woodblock
    69: (1400.0, 127), 70: (1500.0, 127),  # cabasa / maracas -> noisy
    71: (1600.0, 127), 72: (1550.0, 127),  # whistles -> noisy high
    73: (700.0, 115), 74: (620.0, 115),    # guiro
    75: (700.0, 115), 76: (600.0, 115), 77: (520.0, 115),  # claves / woodblocks
    78: (1400.0, 127), 79: (1300.0, 127),  # cuica
    80: (1700.0, 127), 81: (1800.0, 127),  # triangle -> bright
    82: (1500.0, 127),                     # shaker
    83: (1600.0, 127),                     # jingle bell
    84: (1700.0, 127),                     # bell tree
    85: (700.0, 115),                      # castanets
    86: (90.0, 116), 87: (110.0, 116),     # surdo -> deep
    # --- extension keys seen in Arabic MIDI files (GS/XG additions beyond the
    # core GM drum map). Studying a corpus of Arabic MIDIs showed keys 26 and
    # 88-93 in use (key 90 especially often), which previously fell back to the
    # default blip. Mapped here to sensible timbres so those hits sound right. ---
    26: (1450.0, 127),                     # extra hi-hat / finger cymbal -> short noisy high
    88: (1750.0, 127), 89: (1650.0, 127),  # extra bright percussion / bells
    90: (1550.0, 127), 91: (1500.0, 127),  # extra shaker / high metal (common in these files)
    92: (900.0, 127), 93: (820.0, 127),    # extra cymbal-ish
}
_DEFAULT_DRUM = (250.0, 119)


class MultiTimbralPlayer(object):
    """Plays a Score as a full GM performance through a given engine.

    engine must provide note_on(freq, velocity)->handle and note_off(handle).
    Optionally set_program(gm_program) for instrument changes and
    play_perc(freq, gm_program, velocity) for drums; the player adapts to what
    the engine offers.
    """

    def __init__(self, engine, a4=440.0):
        self.engine = engine
        self.a4 = a4
        self._thread = None
        self._stop = threading.Event()
        self._playing = False
        self.on_progress = None
        self.on_finished = None
        self.on_started = None      # called(start_perf_counter) when playback begins
        self.audio_start_time = None
        self.pan_map = {}   # program -> pan (-1..+1), optional per-instrument pan
        self._note_pan = {} # id(note) -> pan, the note's own track pan (CC10)

    def set_pan_map(self, pan_map):
        """Optional mapping of program number to stereo pan, so each instrument
        in a multi-instrument piece can sit in its own place in the stereo
        image. Used by the mixer to make panning audible."""
        self.pan_map = dict(pan_map or {})

    @property
    def is_playing(self):
        return self._playing

    def play(self, score):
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

    def _build_events(self, score):
        """Flatten the score into a time-ordered event list. Each note-on event
        knows its instrument (program) and whether it's percussion, so the player
        sounds every track with the right voice."""
        events = []
        clock = _player.tick_clock(score)
        # remember each note's own stereo pan, taken from its TRACK (CC10). This
        # is per-note, not per-program, so two tracks that share an instrument but
        # sit on opposite sides of the stereo image both keep their position — a
        # program->pan map alone would collapse them to one side.
        self._note_pan = {}
        for tr in score.tracks:
            prog = tr.program
            is_perc = getattr(tr, "is_percussion", False) or tr.channel == 9
            tr_pan = float(getattr(tr, "pan", 0.0) or 0.0)
            for n in tr.notes:
                # a note can also mark itself percussion via channel 9
                note_perc = is_perc or n.channel == 9
                if abs(tr_pan) > 0.001:
                    self._note_pan[id(n)] = tr_pan
                on_s = clock(n.start)
                off_s = clock(n.end)
                bank = getattr(tr, "bank", 0) or 0
                events.append((on_s, 0, n, prog, note_perc, bank))
                if not note_perc:
                    events.append((off_s, 1, n, prog, note_perc, bank))
        events.sort(key=lambda e: (e[0], -e[1]))
        return events

    def _run(self, score, stop):
        reached_end = False
        handles = {}
        try:
            events = self._build_events(score)
            total = _player.tick_clock(score)(score.length_ticks())
            # Detect what the engine can do. A genuinely multi-timbral engine
            # accepts the program per note_on (so overlapping instruments never
            # corrupt each other); older engines only have a global set_program.
            note_on_takes_program = _accepts_program(self.engine)
            takes_bank = _accepts(self.engine, "bank")
            can_set_program = hasattr(self.engine, "set_program")
            can_perc = hasattr(self.engine, "play_perc")
            can_drum = hasattr(self.engine, "play_drum")
            can_synth_drum = hasattr(self.engine, "synth_drum")
            # If the engine has a real drum kit (a soundfont with bank 128), use
            # it: each drum key plays its own recorded sound. We probe once on the
            # first drum hit; if the kit is missing we fall back to the
            # synthesised drum map so rhythm is still heard with distinct sounds.
            # Does the sound engine actually have a real drum kit (bank 128)? Ask
            # it once. If yes, we use the real kit per-key (with synth only for any
            # keys it happens to lack); if no, we use synthesised drums throughout.
            drum_kit_present = False
            if can_drum:
                probe = getattr(self.engine, "has_drum_kit", None)
                if probe is not None:
                    try:
                        drum_kit_present = bool(probe())
                    except Exception:
                        drum_kit_present = False
                else:
                    drum_kit_present = True  # assume present if it can't tell us
            cur_program = None

            handles.clear()
            # Pre-warm the engine so the very first notes of every instrument are
            # instant and perfectly in sync. Without this, the first note of each
            # program pays a one-time cost to look up its soundfont zone, which can
            # stagger the opening chord on a large soundfont. We warm each program
            # that appears in the file (using a representative key) before the
            # clock starts, so no channel lags at the downbeat.
            try:
                warm = getattr(self.engine, "prewarm_program", None)
                if warm is not None:
                    seen = set()
                    for ev in events:
                        if ev[1] == 0 and not ev[4]:   # note-on, not percussion
                            prog = ev[3]
                            if prog not in seen:
                                seen.add(prog)
                                try:
                                    warm(prog, ev[2].pitch_midi)
                                except Exception:
                                    pass
                    # warm the drum kit too if the file has percussion
                    if any(ev[1] == 0 and ev[4] for ev in events):
                        pw = getattr(self.engine, "prewarm_drums", None)
                        if pw is not None:
                            try:
                                pw()
                            except Exception:
                                pass
            except Exception:
                pass
            start_wall = time.perf_counter()
            # publish the exact moment playback begins so an overdub layer can
            # align its capture clock to it (sample-accurate layering)
            self.audio_start_time = start_wall
            try:
                if self.on_started:
                    self.on_started(start_wall)
            except Exception:
                pass
            i = 0
            n = len(events)
            last_progress = 0.0
            while i < n and not stop.is_set():
                ev_time = events[i][0]
                now = time.perf_counter() - start_wall
                if now < ev_time:
                    # sleep until the next event is due (not a fixed poll). This
                    # both fires events on time and stops the playback thread from
                    # waking needlessly, which would steal the GIL from the audio
                    # render thread and cause the very glitching we want to avoid.
                    # We cap the sleep so progress reporting and stop stay
                    # responsive, and leave a tiny slice for the OS to wake us a
                    # hair early rather than late.
                    delay = ev_time - now
                    if self.on_progress and (now - last_progress) > 0.1:
                        try:
                            self.on_progress(now, total)
                        except Exception:
                            pass
                        last_progress = now
                    stop.wait(min(delay, 0.05))
                    continue
                # Fire every event that is due, as one batch. To keep channels
                # perfectly in sync we take a single clock reading for the whole
                # batch: any event whose time is at or before "now" fires now, and
                # all events sharing a timestamp therefore start together — no
                # per-note or per-channel drift even if an individual note_on is
                # momentarily slow (e.g. the first note of an instrument whose
                # soundfont zone hasn't been cached yet).
                batch_now = time.perf_counter() - start_wall
                while i < n and not stop.is_set():
                    if events[i][0] > batch_now:
                        break
                    ev_time, kind, note, prog, is_perc, bank = events[i]
                    if kind == 0:  # note on
                        if is_perc:
                            played = False
                            if drum_kit_present:
                                # This font HAS a real drum kit. Use it for every
                                # drum hit (a kit missing one odd key must not
                                # disable the whole kit). If a particular key isn't
                                # in the kit, we simply SKIP it — we do NOT fill the
                                # gap with a synthesised drum, because a synth hit
                                # mixed into a real-kit song sounds out of place and,
                                # on a repeated missing key, would pile up. A real
                                # kit is authoritative: what it doesn't have, stays
                                # silent.
                                try:
                                    v = self.engine.play_drum(note.pitch_midi, note.velocity)
                                    if v is not None:
                                        played = True
                                except Exception:
                                    pass
                                # mark as handled either way so the blip fallback
                                # below doesn't fire for a real-kit song
                                if not played:
                                    played = True
                            else:
                                # No real drum kit in this font. Synthesise proper
                                # percussion (real drum timbres) so rhythm sounds
                                # like drums instead of a pitched instrument.
                                if can_synth_drum:
                                    try:
                                        if self.engine.synth_drum(note.pitch_midi, note.velocity) is not None:
                                            played = True
                                    except Exception:
                                        pass
                                # built-in engine's synthesised drum map
                                if not played and can_perc:
                                    freq, gm = _GM_DRUM_MAP.get(note.pitch_midi, _DEFAULT_DRUM)
                                    try:
                                        self.engine.play_perc(freq, gm, note.velocity)
                                        played = True
                                    except Exception:
                                        pass
                                # last resort: a short pitched blip
                                if not played:
                                    freq, gm = _GM_DRUM_MAP.get(note.pitch_midi, _DEFAULT_DRUM)
                                    try:
                                        h = self._note_on(note, freq, 9, is_perc=True,
                                                          takes_program=note_on_takes_program,
                                                          can_set_program=can_set_program,
                                                          cur_program=cur_program)
                                        if h is not None:
                                            handles[id(note)] = h
                                    except Exception:
                                        pass
                        else:
                            # the note's own track pan (per-note) wins; fall back
                            # to a program-level pan map if one was supplied.
                            pan = self._note_pan.get(id(note))
                            if pan is None:
                                pan = self.pan_map.get(prog, 0.0) if self.pan_map else 0.0
                            freq = note.frequency(self.a4)
                            if note_on_takes_program:
                                try:
                                    extra = {"bank": bank} if takes_bank else {}
                                    h = self.engine.note_on(freq, note.velocity,
                                                            program=prog, pan=pan,
                                                            **extra)
                                    handles[id(note)] = h
                                except TypeError:
                                    note_on_takes_program = False
                                    h = self._legacy_note_on(freq, note, prog, pan,
                                                             can_set_program, cur_program)
                                    cur_program = prog
                                    handles[id(note)] = h
                                except Exception:
                                    pass
                            else:
                                try:
                                    h = self._legacy_note_on(freq, note, prog, pan,
                                                             can_set_program, cur_program)
                                    cur_program = prog
                                    handles[id(note)] = h
                                except Exception:
                                    pass
                    else:  # note off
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

    def _note_on(self, note, freq, prog, is_perc, takes_program,
                 can_set_program, cur_program):
        """Unified note-on used for the fallback drum-blip path."""
        pan = self.pan_map.get(prog, 0.0) if self.pan_map else 0.0
        if takes_program:
            try:
                return self.engine.note_on(freq, note.velocity, program=prog, pan=pan)
            except TypeError:
                pass
        return self._legacy_note_on(freq, note, prog, pan, can_set_program, cur_program)

    def _legacy_note_on(self, freq, note, prog, pan, can_set_program, cur_program):
        """Note-on for engines that only have a global set_program: switch the
        program (and pan) just before sounding the note. Not as robust under
        dense overlap as the per-voice path, but kept for compatibility."""
        if can_set_program and prog != cur_program:
            try:
                self.engine.set_program(prog)
            except Exception:
                pass
            if self.pan_map and hasattr(self.engine, "set_pan"):
                try:
                    self.engine.set_pan(pan)
                except Exception:
                    pass
        return self.engine.note_on(freq, note.velocity)


def describe_midi(score, arabic=False):
    """A short, speakable summary of a loaded MIDI file: how many tracks, their
    instruments, the tempo, and the length — what a player would announce when a
    file is opened. Uses General MIDI instrument names."""
    from_gm = _GM_NAMES
    n_tracks = len(score.tracks)
    total = score.ticks_to_seconds(score.length_ticks())
    bpm = int(round(score.tempo_at(0)))
    parts = []
    for tr in score.tracks:
        is_perc = getattr(tr, "is_percussion", False) or tr.channel == 9
        if is_perc:
            parts.append("percussion")
        else:
            name = from_gm[tr.program] if 0 <= tr.program < 128 else "instrument"
            parts.append(name)
    minutes = int(total // 60)
    seconds = int(total % 60)
    if arabic:
        try:
            from . import saynames
        except ImportError:
            import saynames
        return u"المسارات %d: %s. السرعة %d. المدّة %d:%02d." % (
            n_tracks, u"، ".join(saynames.say(p) for p in parts), bpm, minutes, seconds)
    summary = "%d track%s: %s. Tempo %d. Length %d:%02d." % (
        n_tracks, "" if n_tracks == 1 else "s",
        ", ".join(parts), bpm, minutes, seconds)
    return summary


# General MIDI instrument names (program 0..127), for announcing files.
_GM_NAMES = [
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano",
    "Honky-tonk Piano", "Electric Piano 1", "Electric Piano 2", "Harpsichord",
    "Clavinet", "Celesta", "Glockenspiel", "Music Box", "Vibraphone",
    "Marimba", "Xylophone", "Tubular Bells", "Dulcimer", "Drawbar Organ",
    "Percussive Organ", "Rock Organ", "Church Organ", "Reed Organ",
    "Accordion", "Harmonica", "Tango Accordion", "Acoustic Guitar (nylon)",
    "Acoustic Guitar (steel)", "Electric Guitar (jazz)", "Electric Guitar (clean)",
    "Electric Guitar (muted)", "Overdriven Guitar", "Distortion Guitar",
    "Guitar Harmonics", "Acoustic Bass", "Electric Bass (finger)",
    "Electric Bass (pick)", "Fretless Bass", "Slap Bass 1", "Slap Bass 2",
    "Synth Bass 1", "Synth Bass 2", "Violin", "Viola", "Cello", "Contrabass",
    "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp", "Timpani",
    "String Ensemble 1", "String Ensemble 2", "Synth Strings 1",
    "Synth Strings 2", "Choir Aahs", "Voice Oohs", "Synth Voice", "Orchestra Hit",
    "Trumpet", "Trombone", "Tuba", "Muted Trumpet", "French Horn", "Brass Section",
    "Synth Brass 1", "Synth Brass 2", "Soprano Sax", "Alto Sax", "Tenor Sax",
    "Baritone Sax", "Oboe", "English Horn", "Bassoon", "Clarinet", "Piccolo",
    "Flute", "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle",
    "Ocarina", "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)",
    "Lead 4 (chiff)", "Lead 5 (charang)", "Lead 6 (voice)", "Lead 7 (fifths)",
    "Lead 8 (bass + lead)", "Pad 1 (new age)", "Pad 2 (warm)", "Pad 3 (polysynth)",
    "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)", "Pad 7 (halo)",
    "Pad 8 (sweep)", "FX 1 (rain)", "FX 2 (soundtrack)", "FX 3 (crystal)",
    "FX 4 (atmosphere)", "FX 5 (brightness)", "FX 6 (goblins)", "FX 7 (echoes)",
    "FX 8 (sci-fi)", "Sitar", "Banjo", "Shamisen", "Koto", "Kalimba", "Bagpipe",
    "Fiddle", "Shanai", "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock",
    "Taiko Drum", "Melodic Tom", "Synth Drum", "Reverse Cymbal",
    "Guitar Fret Noise", "Breath Noise", "Seashore", "Bird Tweet",
    "Telephone Ring", "Helicopter", "Applause", "Gunshot",
]
