# -*- coding: utf-8 -*-
"""
score.py — the internal music model (FOUNDATION for version 3.0).

This module defines the data structures that will sit at the heart of the
add-on's future role as a full music producer: a single, engine-independent
representation of a piece of music that everything else converts to and from.

The vision (3.0 and the versions leading to it):
  * Import a Standard MIDI File  -> Score   (midifile.py)
  * Export a Score               -> MIDI    (midifile.py)
  * Import sheet music (MusicXML) -> Score   (musicxml.py, planned)
  * Export a Score               -> sheet music (MusicXML)
  * Play a Score through the built-in engine OR the SoundFont engine
  * Edit a Score (insert/delete/move notes, change instruments, tempo, etc.)
    through an accessible interface, with a menu bar (Alt) over everything.

Keeping ONE model in the middle means we write each importer/exporter once and
they all interoperate. Maqam/quarter-tone support is first-class here (notes
carry a precise pitch in cents, not just a MIDI key), which is what will let the
add-on handle Arabic music that ordinary MIDI/score tools cannot.

NOTE: This is a foundation. The classes are intentionally simple and stable so
later versions can build on them without churn. Nothing here touches audio or
NVDA; it is pure data + a few helpers, and is safe to import anywhere.
"""

import math

# A quarter note is divided into this many ticks internally. 480 is the common
# MIDI resolution (PPQN) and divides cleanly by 2,3,4,5,6,8 for tuplets.
TICKS_PER_QUARTER = 480


class Note(object):
    """One musical note.

    pitch_midi : nearest MIDI key (0..127). Always present so standard tools and
                 the SoundFont engine can use it directly.
    cents      : fine offset from pitch_midi in cents (e.g. -50 for a half-flat).
                 This is how quarter tones and any microtonal maqam pitch are
                 represented exactly. 0 for ordinary 12-tone notes.
    start      : start time in ticks from the beginning of the score.
    duration   : length in ticks.
    velocity   : 1..127 loudness.
    channel    : 0..15 (track/voice grouping; channel 9 is GM percussion).
    tied       : True if this note ties into the next (for notation).
    """
    __slots__ = ("pitch_midi", "cents", "start", "duration", "velocity",
                 "channel", "tied")

    def __init__(self, pitch_midi, start, duration, velocity=100,
                 cents=0.0, channel=0, tied=False):
        self.pitch_midi = int(pitch_midi)
        self.cents = float(cents)
        self.start = int(start)
        self.duration = int(duration)
        self.velocity = int(velocity)
        self.channel = int(channel)
        self.tied = bool(tied)

    @property
    def end(self):
        return self.start + self.duration

    def frequency(self, a4=440.0):
        """Exact frequency of this note, honoring the cents offset (so quarter
        tones come out right). This is what a player feeds to either engine."""
        semis = (self.pitch_midi - 69) + self.cents / 100.0
        return a4 * (2.0 ** (semis / 12.0))

    def copy(self):
        return Note(self.pitch_midi, self.start, self.duration, self.velocity,
                    self.cents, self.channel, self.tied)

    def is_valid(self):
        """True if this note's fields are within sane musical ranges."""
        return (0 <= self.pitch_midi <= 127 and self.start >= 0
                and self.duration > 0 and 1 <= self.velocity <= 127
                and 0 <= self.channel <= 15 and -200.0 <= self.cents <= 200.0)

    def clamp(self):
        """Force every field into a valid range in place. Returns self. Used to
        make notes from imperfect MIDI files or transforms safe for the engines,
        which can crash or sound wrong on out-of-range values."""
        if self.pitch_midi < 0:
            self.pitch_midi = 0
        elif self.pitch_midi > 127:
            self.pitch_midi = 127
        if self.start < 0:
            self.start = 0
        if self.duration < 1:
            self.duration = 1
        if self.velocity < 1:
            self.velocity = 1
        elif self.velocity > 127:
            self.velocity = 127
        if self.channel < 0:
            self.channel = 0
        elif self.channel > 15:
            self.channel = 15
        # fold large cent offsets into the pitch so the engine gets a clean note
        if self.cents > 100.0 or self.cents < -100.0:
            shift = int(round(self.cents / 100.0))
            self.pitch_midi = max(0, min(127, self.pitch_midi + shift))
            self.cents -= shift * 100.0
        return self

    def __repr__(self):
        c = "" if abs(self.cents) < 1e-6 else "%+.0f¢" % self.cents
        return "Note(key=%d%s start=%d dur=%d vel=%d ch=%d)" % (
            self.pitch_midi, c, self.start, self.duration, self.velocity,
            self.channel)


class Track(object):
    """A sequence of notes plus its instrument and name. Roughly a MIDI track or
    a staff in notation."""
    __slots__ = ("name", "program", "channel", "notes", "is_percussion", "pan",
                 "bank", "sound")

    def __init__(self, name="", program=0, channel=0, is_percussion=False):
        self.name = name
        self.program = int(program)      # General MIDI program 0..127
        self.channel = int(channel)
        self.notes = []                  # list of Note, kept sorted by start
        self.is_percussion = bool(is_percussion)
        self.pan = 0.0                   # stereo pan -1..+1 (CC10); 0 = centre
        self.bank = 0                    # bank select (CC0) chosen with program
        self.sound = ""                  # a sampled instrument (.sfz) instead of program

    def add(self, note):
        self.notes.append(note)

    def sort(self):
        self.notes.sort(key=lambda n: (n.start, n.pitch_midi))

    def length_ticks(self):
        return max((n.end for n in self.notes), default=0)

    def __repr__(self):
        return "Track(%r program=%d notes=%d)" % (self.name, self.program,
                                                  len(self.notes))


def default_channel(index):
    """The MIDI channel for the index-th melodic track. Channel 9 is skipped:
    General MIDI plays it as drums, so a tenth layer used to turn into a kit."""
    ch = index % 15
    return ch + 1 if ch >= 9 else ch


class TempoEvent(object):
    """A tempo change: from `tick` onward the tempo is `bpm`."""
    __slots__ = ("tick", "bpm")

    def __init__(self, tick, bpm):
        self.tick = int(tick)
        self.bpm = float(bpm)


class TimeSignature(object):
    """A time signature change at `tick` (e.g. 4/4, 7/8, 10/8 for maqam pieces)."""
    __slots__ = ("tick", "numerator", "denominator")

    def __init__(self, tick, numerator, denominator):
        self.tick = int(tick)
        self.numerator = int(numerator)
        self.denominator = int(denominator)


class Score(object):
    """A whole piece: several tracks, a tempo map, time signatures, and the
    tick resolution. This is the lingua franca between MIDI, sheet music, the
    editor, and the players.

    A future MidiPlayer will walk a Score and call note_on/note_off on the
    chosen engine at the right times; a future editor will mutate the Score; the
    importers/exporters convert files to and from it.
    """

    def __init__(self, ticks_per_quarter=TICKS_PER_QUARTER):
        self.ticks_per_quarter = int(ticks_per_quarter)
        self.tracks = []                 # list of Track
        self.tempos = [TempoEvent(0, 120.0)]   # always at least one
        self.time_signatures = [TimeSignature(0, 4, 4)]
        self.title = ""
        self.maqam = ""                  # optional: the maqam this piece is in

    # ---- construction helpers ----
    def add_track(self, track):
        self.tracks.append(track)
        return track

    def new_track(self, name="", program=0, channel=None):
        if channel is None:
            channel = default_channel(len(self.tracks))
        t = Track(name=name, program=program, channel=channel)
        self.tracks.append(t)
        return t

    def set_tempo(self, bpm, tick=0):
        # replace if one already exists exactly at this tick, else insert sorted
        for te in self.tempos:
            if te.tick == tick:
                te.bpm = bpm
                return
        self.tempos.append(TempoEvent(tick, bpm))
        self.tempos.sort(key=lambda e: e.tick)

    def tempo_at(self, tick):
        bpm = self.tempos[0].bpm
        for te in self.tempos:
            if te.tick <= tick:
                bpm = te.bpm
            else:
                break
        return bpm

    # ---- queries ----
    def length_ticks(self):
        return max((t.length_ticks() for t in self.tracks), default=0)

    def all_notes(self):
        """Every note across all tracks, sorted by start time — handy for a
        player or for an accessible 'read the notes in order' view."""
        notes = []
        for t in self.tracks:
            notes.extend(t.notes)
        notes.sort(key=lambda n: (n.start, n.pitch_midi))
        return notes

    def pitched_notes(self):
        """all_notes() without percussion, whose numbers name drums, not
        pitches. Use this for ranges, tonics and maqam analysis."""
        notes = [n for t in self.tracks
                 if not (t.is_percussion or t.channel == 9) for n in t.notes]
        notes.sort(key=lambda n: (n.start, n.pitch_midi))
        return notes

    def ticks_to_seconds(self, tick):
        """Convert a tick position to seconds, following the tempo map. Needed by
        a player to schedule notes and by an editor to report timings."""
        if tick <= 0:
            return 0.0
        tpq = self.ticks_per_quarter
        seconds = 0.0
        prev_tick = 0
        bpm = self.tempos[0].bpm
        # walk tempo segments up to `tick`
        segments = sorted(self.tempos, key=lambda e: e.tick)
        for te in segments:
            if te.tick >= tick:
                break
            if te.tick > prev_tick:
                spb = 60.0 / bpm  # seconds per quarter
                seconds += (te.tick - prev_tick) / tpq * spb
                prev_tick = te.tick
            bpm = te.bpm
        spb = 60.0 / bpm
        seconds += (tick - prev_tick) / tpq * spb
        return seconds

    def validate_and_repair(self):
        """Make the whole score safe to play, transform, and export: clamp every
        note into range, drop empty/zero-length notes, ensure at least one tempo,
        and re-sort each track. Returns a small report of what was fixed, so a
        loaded MIDI file with odd data can't crash the engines or sound wrong.

        This is called after importing any external MIDI file and is cheap enough
        to call defensively before risky operations."""
        report = {"clamped": 0, "dropped": 0, "tracks": len(self.tracks)}
        # ensure a tempo exists and is sane
        if not self.tempos:
            self.tempos = [TempoEvent(0, 120.0)]
        for te in self.tempos:
            if te.bpm < 20.0:
                te.bpm = 20.0
            elif te.bpm > 400.0:
                te.bpm = 400.0
        if self.ticks_per_quarter <= 0:
            self.ticks_per_quarter = TICKS_PER_QUARTER
        for tr in self.tracks:
            kept = []
            for n in tr.notes:
                if not n.is_valid():
                    before = (n.pitch_midi, n.start, n.duration, n.velocity,
                              n.channel, n.cents)
                    n.clamp()
                    if (n.pitch_midi, n.start, n.duration, n.velocity,
                            n.channel, n.cents) != before:
                        report["clamped"] += 1
                if n.duration <= 0:
                    report["dropped"] += 1
                    continue
                kept.append(n)
            tr.notes = kept
            tr.sort()
            # clamp the track's program/channel too
            try:
                tr.program = max(0, min(127, int(tr.program)))
                tr.channel = max(0, min(15, int(tr.channel)))
            except Exception:
                tr.program = 0
                tr.channel = 0
        return report

    def statistics(self):
        """A dictionary of musical statistics about the score, for an accessible
        'tell me about this piece' summary: note count, track count, length, the
        pitch range (lowest and highest note names), the average note length in
        beats, and how many notes carry a microtonal (quarter-tone) offset."""
        notes = self.all_notes()
        stats = {
            "notes": len(notes),
            "tracks": len(self.tracks),
            "length_seconds": self.ticks_to_seconds(self.length_ticks()),
            "length_ticks": self.length_ticks(),
            "tempo_bpm": self.tempos[0].bpm if self.tempos else None,
            "lowest": None,
            "highest": None,
            "microtonal_notes": 0,
            "avg_note_beats": 0.0,
            "polyphony_max": 0,
        }
        if not notes:
            return stats
        pitched = self.pitched_notes()
        if pitched:
            lo = min(pitched, key=lambda n: n.pitch_midi * 100.0 + n.cents)
            hi = max(pitched, key=lambda n: n.pitch_midi * 100.0 + n.cents)
            stats["lowest"] = midi_to_name(lo.pitch_midi, lo.cents)
            stats["highest"] = midi_to_name(hi.pitch_midi, hi.cents)
        stats["microtonal_notes"] = sum(1 for n in notes if abs(n.cents) > 5.0)
        total_beats = sum(n.duration for n in notes) / float(self.ticks_per_quarter)
        stats["avg_note_beats"] = total_beats / len(notes)
        # maximum simultaneous notes (a rough polyphony measure)
        events = []
        for n in notes:
            events.append((n.start, 1))
            events.append((n.end, -1))
        events.sort()
        cur = 0
        peak = 0
        for _, delta in events:
            cur += delta
            if cur > peak:
                peak = cur
        stats["polyphony_max"] = peak
        return stats

    def __repr__(self):
        return "Score(title=%r tracks=%d length=%d ticks)" % (
            self.title, len(self.tracks), self.length_ticks())


# ---- small helpers shared by importers/exporters ----

def midi_to_name(pitch_midi, cents=0.0):
    """A readable note name, e.g. 'C4', 'Eb3', and quarter tones as 'B half-flat'.
    Useful for an accessible editor that speaks notes."""
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    octave = pitch_midi // 12 - 1
    pc = pitch_midi % 12
    name = names[pc] + str(octave)
    if abs(cents) >= 25:
        if cents < 0:
            name += " half-flat" if cents > -75 else " flat"
        else:
            name += " half-sharp" if cents < 75 else " sharp"
    return name


def split_voices(notes):
    """Lay notes out as voices for written music. A voice is a list of chords in
    time order, none overlapping the next; a chord is (start, duration, [notes])
    and holds notes that begin and end together."""
    chords = {}
    for n in notes:
        chords.setdefault((n.start, max(1, n.duration)), []).append(n)
    voices = []
    for (start, dur), group in sorted(chords.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
        group.sort(key=lambda n: n.pitch_midi * 100 + n.cents)
        for v in voices:
            if v[-1][0] + v[-1][1] <= start:
                break
        else:
            v = []
            voices.append(v)
        v.append((start, dur, group))
    return voices


# Quarter-tone spelling, by quarter steps above C: (letter, alteration in
# semitones). Neutral notes are written half-flat of the upper
# natural (E half-flat, B half-flat), as Arabic music writes them, unless the
# lower natural is a quarter away and the upper one is not.
_QUARTER_SPELLING = [
    ("C", 0), ("C", .5), ("C", 1), ("D", -.5), ("D", 0), ("D", .5),
    ("D", 1), ("E", -.5), ("E", 0), ("E", .5), ("F", 0), ("F", .5),
    ("F", 1), ("G", -.5), ("G", 0), ("G", .5), ("G", 1), ("A", -.5),
    ("A", 0), ("A", .5), ("A", 1), ("B", -.5), ("B", 0), ("B", .5)]


def spell_pitch(pitch_midi, cents):
    """(letter, alteration, octave, rest) for a note: the alteration is a whole
    or half number of semitones, and rest is what is left over, in cents."""
    total = pitch_midi * 100.0 + cents
    q = int(math.floor(total / 50.0 + 0.5))
    letter, alter = _QUARTER_SPELLING[q % 24]
    return letter, alter, q // 24 - 1, total - q * 50.0


def quantize_tick(tick, grid):
    """Snap a tick to the nearest grid division (grid in ticks). For an editor's
    note-entry quantization."""
    if grid <= 0:
        return tick
    return int(round(tick / float(grid)) * grid)


def freq_to_midi_cents(freq, a4=440.0):
    """Convert a frequency to (nearest_midi_key, cents_offset). The inverse of
    Note.frequency — used to bring real played pitches (including quarter tones)
    into the Score model. Returns cents in roughly [-50, +50]."""
    if freq <= 0:
        return 69, 0.0
    midi_float = 69.0 + 12.0 * math.log(freq / a4, 2.0)
    nearest = int(round(midi_float))
    cents = (midi_float - nearest) * 100.0
    nearest = max(0, min(127, nearest))
    return nearest, cents


def recording_to_score(recorded, gm_program=0, default_dur_seconds=0.4,
                       tempo_bpm=120.0, a4=440.0):
    """Turn the keyboard's recording — a list of (time_seconds, instrument, freq)
    tuples — into a Score. Percussion-kit hits are recorded with ("drum", key) in
    place of the frequency; they go to a percussion track of their own. This is the bridge from the existing 'record what I
    play' feature to the full music model, so a recording can be exported to a
    MIDI file (via midifile.write_midi) or opened in the future editor.

    Each event becomes a note starting at its timestamp; its duration runs until
    the next event on the same approximate pitch, or a default length. Quarter
    tones are preserved through freq_to_midi_cents.
    """
    score = Score()
    score.set_tempo(tempo_bpm)
    track = score.new_track(name="Recording", program=gm_program)
    tpq = score.ticks_per_quarter
    sec_per_quarter = 60.0 / tempo_bpm

    def sec_to_ticks(s):
        return int(round((s / sec_per_quarter) * tpq))

    events = []
    hits = []
    for e in sorted(recorded, key=lambda e: e[0]):
        (hits if isinstance(e[2], (tuple, list)) else events).append(e)
    n = len(events)
    for idx in range(n):
        t_sec, _inst, freq = events[idx]
        start = sec_to_ticks(t_sec)
        # duration: until the next event, capped/floored to something musical
        if idx + 1 < n:
            dur_sec = max(0.08, min(events[idx + 1][0] - t_sec, 2.0))
        else:
            dur_sec = default_dur_seconds
        dur = max(1, sec_to_ticks(dur_sec))
        key, cents = freq_to_midi_cents(freq, a4)
        track.add(Note(key, start, dur, velocity=100, cents=cents))
    track.sort()
    if hits:
        drums = Track(name="Drums", channel=9, is_percussion=True)
        for t_sec, _inst, hit in hits:
            drums.add(Note(max(0, min(127, int(hit[1]))), sec_to_ticks(t_sec),
                           max(1, sec_to_ticks(0.1)), velocity=100, channel=9))
        score.add_track(drums)
        if not events:
            score.tracks.remove(track)
    return score

