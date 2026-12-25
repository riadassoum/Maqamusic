# -*- coding: utf-8 -*-
"""
session.py — multi-track overdub session (V3 BACKBONE).

This is the heart of what version 3.0 will become: a layering studio. The player
records a first layer (say, a bass line), then plays it back from the top while
recording a second layer (a melody) over it; the two mix and play together, then
a third layer (the rhythm) is recorded over both, and so on — classic overdubbing
for building a full arrangement one part at a time.

A Session holds:
  * a growing Score (score.py) — every committed layer is a Track in it;
  * a shared transport clock so new layers line up with existing ones;
  * the state machine for record/playback/overdub.

This module is pure logic and data — it does NOT touch audio or NVDA directly.
It calls back into whatever plays and captures sound, through two small
collaborators the host supplies:
  * a "player" that can play the existing Score from a given time (player.py's
    ScorePlayer fits this);
  * a "capture" source that reports live notes the user performs, each as
    (time_seconds, frequency, velocity, program).

Keeping the session engine free of audio/NVDA makes it fully testable here and
lets the same logic drive either sound engine later.

Status: BACKBONE. The state machine, the timeline math, layer commit/undo, and
the merge into the Score are implemented and tested. Wiring it to live audio
capture and the menu is a later step; this lays the rails.
"""

import threading
import time

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


# session states
IDLE = "idle"
RECORDING = "recording"        # capturing the very first layer (no playback)
PLAYING = "playing"            # playing back existing layers only
OVERDUBBING = "overdubbing"    # playing existing layers AND capturing a new one


class Layer(object):
    """One recorded layer before/after it is committed to the Score. Holds the
    raw performance events plus the instrument it was played with."""
    __slots__ = ("name", "program", "events", "a4")

    def __init__(self, name="", program=0, a4=440.0):
        self.name = name
        self.program = int(program)
        # each event: (time_seconds, frequency, velocity, duration_seconds_or_None)
        self.events = []
        self.a4 = a4

    def add_event(self, t_seconds, freq, velocity=100, duration=None):
        self.events.append((float(t_seconds), float(freq), int(velocity),
                            duration))

    def to_track(self, tempo_bpm, ticks_per_quarter):
        """Convert this layer's raw events into a Score Track (notes with ticks
        and quarter-tone-accurate pitch)."""
        track = _score.Track(name=self.name, program=self.program)
        sec_per_quarter = 60.0 / tempo_bpm

        def sec_to_ticks(s):
            return int(round((s / sec_per_quarter) * ticks_per_quarter))

        evs = sorted(self.events, key=lambda e: e[0])
        n = len(evs)
        for i in range(n):
            t_sec, freq, vel, dur = evs[i]
            # a note played just before an aligned clock starts has a time below 0
            start = max(0, sec_to_ticks(t_sec))
            if dur is not None:
                dur_sec = max(0.05, dur)
            elif i + 1 < n:
                dur_sec = max(0.08, min(evs[i + 1][0] - t_sec, 2.0))
            else:
                dur_sec = 0.4
            key, cents = _score.freq_to_midi_cents(freq, self.a4)
            track.add(_score.Note(key, start, max(1, sec_to_ticks(dur_sec)),
                                  velocity=vel, cents=cents))
        track.sort()
        return track


class Session(object):
    """The overdub state machine and timeline.

    The host drives it with: start_first_layer(), start_overdub(), start_playback(),
    stop(), plus feed_note(...) while a layer is being captured. The session keeps
    a single Score that grows by one Track each time a captured layer is
    committed. A shared clock (seconds from the top of the piece) timestamps both
    playback position and newly captured notes so layers stay in sync.
    """

    def __init__(self, tempo_bpm=120.0, a4=440.0):
        self.score = _score.Score()
        self.score.set_tempo(tempo_bpm)
        self.tempo_bpm = tempo_bpm
        self.a4 = a4
        self.state = IDLE
        self._lock = threading.RLock()   # start_overdub() may call start_first_layer()
        self._clock_start = None       # perf_counter when the transport started
        self._capture = None           # the Layer currently being recorded
        self._count_in_beats = 0
        # callbacks the host may set:
        #   on_state_change(old, new)
        #   on_layer_committed(track_index, track)
        self.on_state_change = None
        self.on_layer_committed = None

    # ---- transport clock ----
    def now(self):
        """Seconds since the transport started, or 0 if stopped. This is the
        master clock everything aligns to."""
        if self._clock_start is None:
            return 0.0
        return time.perf_counter() - self._clock_start

    def _start_clock(self):
        self._clock_start = time.perf_counter()

    def set_clock_start(self, when):
        """Align the capture clock to an external reference (the moment the
        backing layers actually begin sounding), so an overdubbed layer lines up
        with the layers underneath it to the sample, with no drift."""
        self._clock_start = when

    def clock_start(self):
        return self._clock_start

    def _stop_clock(self):
        self._clock_start = None

    def _set_state(self, new):
        old = self.state
        self.state = new
        if self.on_state_change and old != new:
            try:
                self.on_state_change(old, new)
            except Exception:
                pass

    # ---- recording the first layer (no playback under it) ----
    def start_first_layer(self, name="Layer 1", program=0):
        with self._lock:
            if self.state != IDLE:
                return False
            self._capture = Layer(name=name, program=program, a4=self.a4)
            self._start_clock()
            self._set_state(RECORDING)
            return True

    # ---- overdub: play existing layers AND capture a new one ----
    def start_overdub(self, name=None, program=0):
        with self._lock:
            if self.state != IDLE:
                return False
            if not self.score.tracks:
                # nothing to play under it; this is really a first layer
                return self.start_first_layer(name or "Layer 1", program)
            idx = len(self.score.tracks) + 1
            self._capture = Layer(name=name or ("Layer %d" % idx),
                                  program=program, a4=self.a4)
            self._start_clock()
            self._set_state(OVERDUBBING)
            return True

    # ---- playback only (no capture) ----
    def start_playback(self):
        with self._lock:
            if self.state != IDLE or not self.score.tracks:
                return False
            self._start_clock()
            self._set_state(PLAYING)
            return True

    # ---- feed a live note while capturing ----
    def feed_note(self, freq, velocity=100, duration=None):
        """Record one performed note at the current clock time. No-op unless a
        layer is being captured."""
        if self.state not in (RECORDING, OVERDUBBING):
            return
        capture = self._capture        # stop() may clear it from another thread
        if capture is None:
            return
        capture.add_event(self.now(), freq, velocity, duration)

    # ---- stop: commit any captured layer, return to idle ----
    def stop(self):
        with self._lock:
            committed_index = None
            if self._capture is not None and self._capture.events:
                track = self._capture.to_track(self.tempo_bpm,
                                               self.score.ticks_per_quarter)
                self.score.add_track(track)
                committed_index = len(self.score.tracks) - 1
            self._capture = None
            self._stop_clock()
            self._set_state(IDLE)
        if committed_index is not None and self.on_layer_committed:
            try:
                self.on_layer_committed(committed_index,
                                        self.score.tracks[committed_index])
            except Exception:
                pass
        return committed_index

    # ---- editing the stack of layers ----
    def layer_count(self):
        return len(self.score.tracks)

    def remove_last_layer(self):
        """Undo the most recent committed layer."""
        with self._lock:
            if self.score.tracks:
                self.score.tracks.pop()
                return True
            return False

    def remove_layer(self, index):
        with self._lock:
            if 0 <= index < len(self.score.tracks):
                self.score.tracks.pop(index)
                return True
            return False

    def clear(self):
        with self._lock:
            self.score = _score.Score()
            self.score.set_tempo(self.tempo_bpm)
            self._capture = None
            self._stop_clock()
            self._set_state(IDLE)

    def beats_to_seconds(self, beats):
        """Convert a number of beats to seconds at the session tempo. Used for a
        metronome count-in before recording, so the player can come in on the
        beat and the layer lines up with the others."""
        return beats * (60.0 / self.tempo_bpm)

    def set_tempo(self, bpm):
        # Once any layer is recorded the tempo is locked: changing it would slide
        # the existing layers out of sync with new ones. Silently ignore changes
        # after the first layer so an arrangement stays coherent.
        if self.score.tracks:
            return False
        self.tempo_bpm = bpm
        self.score.set_tempo(bpm)
        return True

    @property
    def tempo_locked(self):
        return bool(self.score.tracks)

    # ---- notes due for playback in a time window (for the host's player) ----
    def notes_in_window(self, t0_seconds, t1_seconds):
        """Return (track_index, Note) for every existing note whose start falls
        in [t0, t1). The host can poll this each tick to know what to sound from
        the already-recorded layers while overdubbing."""
        out = []
        tpq = self.score.ticks_per_quarter
        sec_per_quarter = 60.0 / self.tempo_bpm

        def sec_to_ticks(s):
            return int(round((s / sec_per_quarter) * tpq))

        a = sec_to_ticks(t0_seconds)
        b = sec_to_ticks(t1_seconds)
        for ti, tr in enumerate(self.score.tracks):
            for note in tr.notes:
                if a <= note.start < b:
                    out.append((ti, note))
        return out
