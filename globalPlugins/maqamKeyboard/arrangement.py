# -*- coding: UTF-8 -*-
"""
arrangement.py — song arrangement on a timeline (V3 BACKBONE, dormant).

Where score.py holds the raw notes, an arrangement is how a producer organises a
piece: named CLIPS (a bit of musical material) placed as REGIONS on a timeline,
grouped into SECTIONS (intro, verse, chorus, ...). The same clip can be reused in
many places — lay down a four-bar phrase once and drop it wherever it recurs —
which is the heart of loop- and pattern-based production.

This module is a pure, deterministic model: it references material from a Score
by time-range and lets you arrange, repeat, move and label it, then "flatten"
the arrangement back into a plain Score that the player can render. No audio.
Gated behind V3, not user-reachable yet.

Design:
  * Clip — a reusable chunk: a name plus a list of notes (relative to the clip's
    own start), with a length in ticks. Built from a Score range or by hand.
  * Region — one placement of a clip on the timeline: which clip, at what start
    tick, on which track, optionally looped N times.
  * Section — a labelled span of the timeline (e.g. "Chorus", bars 17–24).
  * Arrangement — the clips, regions and sections together, with flatten() to
    produce a Score, plus arrange helpers (repeat, duplicate section, move).
"""

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


class Clip(object):
    """A reusable piece of musical material. Notes are stored relative to the
    clip's start (tick 0)."""

    def __init__(self, name="", length_ticks=0):
        self.name = name
        self.length_ticks = int(length_ticks)
        self.notes = []                  # list of score.Note (start relative)

    def add_note(self, note):
        self.notes.append(note)
        self.length_ticks = max(self.length_ticks, note.start + note.duration)

    @classmethod
    def from_score_range(cls, score, start_tick, end_tick, track_index=0, name=""):
        """Capture the notes of one track between two ticks into a clip, with
        their starts made relative to start_tick. The clip keeps the length of the
        range even when a note rings past its end, so loops stay on the bar."""
        clip = cls(name=name, length_ticks=end_tick - start_tick)
        if track_index < len(score.tracks):
            for n in score.tracks[track_index].notes:
                if start_tick <= n.start < end_tick:
                    c = n.copy()
                    c.start = n.start - start_tick
                    clip.notes.append(c)
        return clip

    def copy(self):
        c = Clip(self.name, self.length_ticks)
        c.notes = [n.copy() for n in self.notes]
        return c


class Region(object):
    """One placement of a clip on the timeline."""

    def __init__(self, clip, start_tick, track_index=0, loops=1, gain=1.0):
        self.clip = clip
        self.start_tick = int(start_tick)
        self.track_index = int(track_index)
        self.loops = max(1, int(loops))
        self.gain = float(gain)          # simple per-region velocity scale

    def end_tick(self):
        return self.start_tick + self.clip.length_ticks * self.loops


class Section(object):
    """A labelled span of the timeline."""

    def __init__(self, name, start_tick, end_tick):
        self.name = name
        self.start_tick = int(start_tick)
        self.end_tick = int(end_tick)

    def length(self):
        return self.end_tick - self.start_tick


class Arrangement(object):
    def __init__(self, ticks_per_quarter=480):
        self.ticks_per_quarter = ticks_per_quarter
        self.clips = {}                  # name -> Clip
        self.regions = []                # list[Region]
        self.sections = []               # list[Section]
        self.tempo_bpm = 120.0
        self.source = None               # Score whose track settings to reuse

    def copy_track_settings(self, score):
        """Give the flattened tracks the names, instruments, channels and pans of
        this score's tracks, index by index, and its time signatures."""
        self.source = score

    # -- clips -----------------------------------------------------------
    def add_clip(self, clip):
        self.clips[clip.name] = clip
        return clip

    # -- regions ---------------------------------------------------------
    def place(self, clip_or_name, start_tick, track_index=0, loops=1, gain=1.0):
        clip = clip_or_name if isinstance(clip_or_name, Clip) else self.clips[clip_or_name]
        r = Region(clip, start_tick, track_index, loops, gain)
        self.regions.append(r)
        self.regions.sort(key=lambda x: (x.track_index, x.start_tick))
        return r

    def repeat(self, region, times, gap_ticks=0):
        """Place `times` further copies of a region back-to-back after it."""
        out = []
        step = region.clip.length_ticks * region.loops + gap_ticks
        for i in range(1, times + 1):
            out.append(self.place(region.clip, region.start_tick + step * i,
                                   region.track_index, region.loops, region.gain))
        return out

    def move_region(self, region, new_start_tick):
        region.start_tick = int(new_start_tick)
        self.regions.sort(key=lambda x: (x.track_index, x.start_tick))

    # -- sections --------------------------------------------------------
    def add_section(self, name, start_tick, end_tick):
        s = Section(name, start_tick, end_tick)
        self.sections.append(s)
        self.sections.sort(key=lambda x: x.start_tick)
        return s

    def duplicate_section(self, section, at_tick=None):
        """Copy every region that falls inside a section to a new location
        (default: immediately after the section). Returns the new regions and a
        new Section label. This is how a producer says 'repeat the chorus'."""
        if at_tick is None:
            at_tick = section.end_tick
        offset = at_tick - section.start_tick
        new_regions = []
        for r in list(self.regions):     # place() adds to the list being read
            if section.start_tick <= r.start_tick < section.end_tick:
                new_regions.append(self.place(r.clip, r.start_tick + offset,
                                              r.track_index, r.loops, r.gain))
        new_sec = self.add_section(section.name + " (copy)",
                                   section.start_tick + offset,
                                   section.end_tick + offset)
        return new_regions, new_sec

    def length_ticks(self):
        e = 0
        for r in self.regions:
            e = max(e, r.end_tick())
        for s in self.sections:
            e = max(e, s.end_tick)
        return e

    # -- flatten ---------------------------------------------------------
    def flatten(self):
        """Render the arrangement into a plain Score: every region's clip notes
        are written out at the region's position (and repeated for each loop),
        on the region's track. The result is exactly what the player plays."""
        score = _score.Score(ticks_per_quarter=self.ticks_per_quarter)
        score.set_tempo(self.tempo_bpm)
        # ensure enough tracks exist
        max_track = 0
        for r in self.regions:
            max_track = max(max_track, r.track_index)
        tracks = []
        for i in range(max_track + 1):
            tr = score.new_track(name="Track %d" % (i + 1))
            if self.source is not None and i < len(self.source.tracks):
                src = self.source.tracks[i]
                tr.name = src.name or tr.name
                tr.program, tr.bank = src.program, src.bank
                tr.channel, tr.pan = src.channel, src.pan
                tr.is_percussion = src.is_percussion
            tracks.append(tr)
        if self.source is not None and self.source.time_signatures:
            score.time_signatures = [_score.TimeSignature(t.tick, t.numerator, t.denominator)
                                     for t in self.source.time_signatures]
        for r in self.regions:
            tr = tracks[r.track_index]
            for loop in range(r.loops):
                base = r.start_tick + loop * r.clip.length_ticks
                for n in r.clip.notes:
                    c = n.copy()
                    c.start = base + n.start
                    if r.gain != 1.0:
                        c.velocity = max(1, min(127, int(c.velocity * r.gain)))
                    tr.add(c)
        for tr in tracks:
            tr.sort()
        return score
