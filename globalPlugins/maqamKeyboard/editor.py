# -*- coding: utf-8 -*-
"""
editor.py — accessible Score editor backbone (V3 BACKBONE, dormant).

This is the engine behind what version 3.0 aims to be: a MIDI/score editor that
is genuinely usable without sight — better than any existing accessible MIDI
editor. The idea is that you navigate a piece note by note (hearing each as you
land on it), select one or a range, and edit by simple spoken-friendly commands
or by text. Everything operates on the Score model (score.py), so the same edits
apply whether the music came from a MIDI file, a recording, or imported notation,
and the result can be played through either engine.

This module is part of the 3.0 backbone and is NOT exposed to the user yet.

What the backbone provides:
  * A cursor over a chosen track's notes (move next/prev/first/last; by time).
  * A selection (single note, or a range) the host can build by ear.
  * Edit operations that are easy to drive by voice/text: transpose, move in
    time, change length, change velocity, delete, insert, quantize, set the
    microtonal cents (for tuning a note to a maqam degree).
  * An undo stack so edits are safe.
  * A tiny text-command parser ("up 2", "left 1/8", "delete", "velocity 80",
    "quarter-flat") so the whole editor can be driven by typed commands too.
  * A spoken description of any note, for reading the music aloud.

Pure logic. No audio, no NVDA. The host wires "play this note" to an engine and
"speak this" to NVDA; the editor itself just manipulates the Score.
"""

import copy

try:
    from . import saynames
except ImportError:
    import saynames

# Translations: bind _() to this add-on's own catalogue; identity outside NVDA.
try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s

try:
    import score as _score
except Exception:                       # pragma: no cover
    from . import score as _score


class ScoreEditor(object):
    def __init__(self, score, ticks_per_quarter=None):
        self.score = score
        self.tpq = ticks_per_quarter or score.ticks_per_quarter
        self.track_index = 0
        self.cursor = 0           # index into the current track's notes
        self.sel_start = None     # selection range (note indices), inclusive
        self.sel_end = None
        self._undo = []
        self._redo = []
        if score.tracks:
            self.score.tracks[0].sort()

    # ---- track / cursor navigation ----
    @property
    def track(self):
        if 0 <= self.track_index < len(self.score.tracks):
            return self.score.tracks[self.track_index]
        return None

    def notes(self):
        t = self.track
        return t.notes if t else []

    def select_track(self, index):
        if 0 <= index < len(self.score.tracks):
            self.track_index = index
            self.cursor = 0
            self.clear_selection()
            self.track.sort()
            return True
        return False

    def move(self, delta):
        """Move the cursor by delta notes; returns the note landed on (or None)."""
        notes = self.notes()
        if not notes:
            return None
        self.cursor = max(0, min(len(notes) - 1, self.cursor + delta))
        return notes[self.cursor]

    def move_to(self, index):
        notes = self.notes()
        if not notes:
            return None
        self.cursor = max(0, min(len(notes) - 1, index))
        return notes[self.cursor]

    def first(self):
        return self.move_to(0)

    def last(self):
        return self.move_to(len(self.notes()) - 1)

    def current(self):
        notes = self.notes()
        if notes and 0 <= self.cursor < len(notes):
            return notes[self.cursor]
        return None

    def note_at_time(self, seconds):
        """Place the cursor on the first note at/after a time in seconds — for
        'jump to where I heard that note'."""
        # the score's own clock follows every tempo change in the piece
        notes = self.notes()
        for i, n in enumerate(notes):
            if self.score.ticks_to_seconds(n.start) >= seconds - 1e-6:
                self.cursor = i
                return n
        if notes:
            self.cursor = len(notes) - 1
            return notes[self.cursor]
        return None

    # ---- selection ----
    def select_current(self):
        self.sel_start = self.sel_end = self.cursor

    def extend_selection_to_current(self):
        if self.sel_start is None:
            self.sel_start = self.cursor
        self.sel_end = self.cursor

    def select_range(self, start_index, end_index):
        self.sel_start = min(start_index, end_index)
        self.sel_end = max(start_index, end_index)

    def select_all(self):
        if self.notes():
            self.sel_start = 0
            self.sel_end = len(self.notes()) - 1

    def clear_selection(self):
        self.sel_start = self.sel_end = None

    def selected_notes(self):
        """The notes currently selected, or just the cursor note if no range."""
        notes = self.notes()
        if not notes:
            return []
        if self.sel_start is None:
            return [notes[self.cursor]] if 0 <= self.cursor < len(notes) else []
        return notes[self.sel_start:self.sel_end + 1]

    # ---- undo / redo ----
    def _copy_tracks(self):
        """A copy of every track for the undo stack. Copying note by note is
        several times quicker than deepcopy, which froze NVDA for a noticeable
        moment on every edit of a large file."""
        out = []
        for t in self.score.tracks:
            c = copy.copy(t)
            c.notes = [n.copy() for n in t.notes]
            out.append(c)
        return out

    def _snapshot(self):
        self._undo.append(self._copy_tracks())
        if len(self._undo) > 50:
            self._undo.pop(0)
        self._redo = []

    def undo(self):
        if self._undo:
            self._redo.append(self._copy_tracks())
            self.score.tracks = self._undo.pop()
            self._clamp_cursor()
            return True
        return False

    def redo(self):
        if self._redo:
            self._undo.append(self._copy_tracks())
            self.score.tracks = self._redo.pop()
            self._clamp_cursor()
            return True
        return False

    def _clamp_cursor(self):
        notes = self.notes()
        if notes:
            self.cursor = max(0, min(len(notes) - 1, self.cursor))
        else:
            self.cursor = 0
        self.clear_selection()

    def _resort(self):
        """Sort the track after notes moved in time, keeping the cursor and the
        selection on the notes they were on rather than on their old positions."""
        t = self.track
        if t is None:
            return
        cur = self.current()
        chosen = self.selected_notes() if self.sel_start is not None else []
        t.sort()
        where = dict((id(n), i) for i, n in enumerate(t.notes))
        if cur is not None:
            self.cursor = where[id(cur)]
        if chosen:
            places = sorted(where[id(n)] for n in chosen)
            # a selection is one unbroken range; if other notes now lie between
            # the moved ones, keeping the range would silently select them too
            if places[-1] - places[0] + 1 == len(places):
                self.sel_start, self.sel_end = places[0], places[-1]
            else:
                self.clear_selection()

    # ---- edit operations (operate on the selection) ----
    def transpose(self, semitones):
        """Move selected notes by a number of semitones."""
        self._snapshot()
        for n in self.selected_notes():
            n.pitch_midi = max(0, min(127, n.pitch_midi + semitones))
        return True

    def set_cents(self, cents):
        """Set the microtonal offset of selected notes (e.g. -50 to tune a note
        to a quarter-flat maqam degree)."""
        self._snapshot()
        for n in self.selected_notes():
            n.cents = float(cents)
        return True

    def shift_cents(self, delta):
        """Raise or lower the selected notes by a few cents, moving to the next
        key once past a quarter tone, so repeated quarter-tone steps climb
        C, C half-sharp, C sharp instead of piling up cents on the same key."""
        self._snapshot()
        for n in self.selected_notes():
            pitch, cents = n.pitch_midi, n.cents + float(delta)
            while cents > 50.0:
                pitch, cents = pitch + 1, cents - 100.0
            while cents < -50.0:
                pitch, cents = pitch - 1, cents + 100.0
            if 0 <= pitch <= 127:
                n.pitch_midi, n.cents = pitch, cents
        return True

    def nudge_time(self, delta_ticks):
        """Slide selected notes earlier/later in time."""
        self._snapshot()
        for n in self.selected_notes():
            n.start = max(0, n.start + delta_ticks)
        self._resort()
        return True

    def set_length(self, ticks):
        self._snapshot()
        for n in self.selected_notes():
            n.duration = max(1, ticks)
        return True

    def scale_length(self, factor):
        self._snapshot()
        for n in self.selected_notes():
            n.duration = max(1, int(round(n.duration * factor)))
        return True

    def set_velocity(self, velocity):
        self._snapshot()
        for n in self.selected_notes():
            n.velocity = max(1, min(127, velocity))
        return True

    def delete_selected(self):
        if not self.selected_notes():
            return False
        self._snapshot()
        sel = set(id(n) for n in self.selected_notes())
        self.track.notes = [n for n in self.track.notes if id(n) not in sel]
        self._clamp_cursor()
        return True

    def insert_note(self, pitch_midi, start_ticks, duration_ticks,
                    velocity=90, cents=0.0):
        self._snapshot()
        note = _score.Note(pitch_midi, start_ticks, duration_ticks,
                           velocity=velocity, cents=cents)
        self.track.add(note)
        self.track.sort()
        # place the cursor on the new note
        self.cursor = self.track.notes.index(note)
        return note

    def quantize_selected(self, grid_ticks):
        """Snap the start of each selected note to a grid (e.g. tpq//4 = 16ths)."""
        self._snapshot()
        for n in self.selected_notes():
            n.start = _score.quantize_tick(n.start, grid_ticks)
        self._resort()
        return True

    # ---- reading a note aloud ----
    def describe(self, note=None):
        """A spoken-friendly description of a note: name, octave, length, and
        where it falls. The host speaks this through NVDA."""
        if note is None:
            note = self.current()
        if note is None:
            # Translators: spoken when there is no note to describe.
            return _("no note")
        name = saynames.note(_score.midi_to_name(note.pitch_midi, note.cents))
        beats = note.duration / float(self.tpq)
        length = self._beats_word(beats)
        start_beat = note.start / float(self.tpq) + 1
        # Translators: a note read aloud: its name, its length and the beat it
        # starts on, for example "C4, quarter note, beat 3".
        return _("{name}, {length}, beat {beat}").format(
            name=name, length=length, beat=self._number(start_beat))

    @staticmethod
    def _number(value):
        """A beat position in plain digits, at most two decimals. ("%.2g" read
        beat 101 as "1e+02" and beat 12.5 as "12".)"""
        return ("%.2f" % value).rstrip("0").rstrip(".")

    def _beats_word(self, beats):
        words = ((4.0, _("whole note")), (2.0, _("half note")),
                 (1.0, _("quarter note")), (0.5, _("eighth note")),
                 (0.25, _("sixteenth note")),
                 # Translators: a note length, one and a half beats.
                 (1.5, _("dotted quarter")),
                 # Translators: a note length, three beats.
                 (3.0, _("dotted half")))
        for v, w in words:
            if abs(beats - v) < 0.05:
                return w
        # Translators: a note length that has no name of its own.
        return _("{n} beats").format(n=self._number(beats))

    # ---- text-command parser ----
    def run_command(self, text):
        """Drive the editor from a typed/spoken command. Returns a short result
        string for the host to speak. Examples:
            up 2          transpose selection up 2 semitones
            down 1        transpose down a semitone
            octave up     transpose up 12
            left 1/8      nudge earlier by an eighth note
            right 1/4     nudge later by a quarter note
            longer / shorter   double / halve length
            velocity 80   set velocity
            quarter flat  set -50 cents (maqam half-flat)
            quarter sharp set +50 cents
            natural       clear cents
            delete        remove the selection
            select all    select every note
            next / prev   move the cursor
            quantize 1/16 snap to a sixteenth grid
        """
        t = text.strip().lower()
        if not t:
            return ""
        words = t.split()

        def frac_to_ticks(word):
            m = word.strip()
            if "/" in m:
                a, b = m.split("/")
                try:
                    return int(round(self.tpq * 4 * (int(a) / int(b))))
                except Exception:
                    return self.tpq
            try:
                return int(round(float(m) * self.tpq))
            except Exception:
                return self.tpq

        if words[0] in ("up", "down") and len(words) >= 2 and words[1].lstrip("-").isdigit():
            n = int(words[1]) * (1 if words[0] == "up" else -1)
            self.transpose(n)
            return "%s %d" % (words[0], abs(n))
        if words[0] == "octave" and len(words) >= 2:
            n = 12 if words[1] == "up" else -12
            self.transpose(n)
            return "octave %s" % words[1]
        if words[0] in ("left", "right") and len(words) >= 2:
            ticks = frac_to_ticks(words[1])
            self.nudge_time(-ticks if words[0] == "left" else ticks)
            return "moved %s" % words[0]
        if words[0] == "longer":
            self.scale_length(2.0); return "longer"
        if words[0] == "shorter":
            self.scale_length(0.5); return "shorter"
        if words[0] == "velocity" and len(words) >= 2 and words[1].isdigit():
            self.set_velocity(int(words[1])); return "velocity %s" % words[1]
        if t in ("quarter flat", "half flat", "quarter-flat"):
            self.set_cents(-50.0); return "quarter flat"
        if t in ("quarter sharp", "half sharp", "quarter-sharp"):
            self.set_cents(50.0); return "quarter sharp"
        if words[0] in ("natural",):
            self.set_cents(0.0); return "natural"
        if words[0] == "delete":
            self.delete_selected(); return "deleted"
        if t == "select all":
            self.select_all(); return "selected all"
        if words[0] == "next":
            self.move(1); return self.describe()
        if words[0] in ("prev", "previous"):
            self.move(-1); return self.describe()
        if words[0] == "quantize" and len(words) >= 2:
            self.quantize_selected(frac_to_ticks(words[1])); return "quantized"
        if words[0] == "undo":
            return "undone" if self.undo() else "nothing to undo"
        if words[0] == "redo":
            return "redone" if self.redo() else "nothing to redo"
        return "unknown command"
