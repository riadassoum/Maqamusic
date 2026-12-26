# -*- coding: UTF-8 -*-
"""Studio actions on notes: moving through them by ear, editing pitch to the
cent, quantising, step input and the tools that know the maqam and the iqa'."""

import random

from . import model
from .base import Actions, Cannot, speaks
from .i18n import _, lib
from .model import beats_text, clean, count_text, number, pitch_name

_TINY = 1e-6
_TPQ = 1920         # fine enough that a trip through ticks moves nothing audibly


def notes_text(n):
    # Translators: a number of notes.
    return count_text(n, _("1 note"), _("{n} notes"))


class NoteActions(Actions):

    # ---- which notes ----
    def note_clip(self):
        c = self.current_item()
        if c is None or c.kind != "midi":
            # Translators: refusal.
            raise Cannot(_("Go to a MIDI item first."))
        t = self.project.track(self.track_id)
        if t.frozen:
            raise Cannot(self._frozen_text(t))
        return c

    def visible_notes(self, c=None):
        """[(index in the take, note)] inside the item's window."""
        c = c or self.note_clip()
        begin = c.take.offset
        end = begin + (max(c.len, c.take.period) if c.loop else c.len)
        return [(i, n) for i, n in enumerate(c.take.notes)
                if n.p < end - _TINY and n.end > begin + _TINY]

    def note_place(self, c, n):
        return clean(c.pos + n.p - c.take.offset)

    def current_note(self):
        c = self.note_clip()
        visible = dict(self.visible_notes(c))
        if not visible:
            # Translators: refusal.
            raise Cannot(_("There are no notes in this item."))
        if self.note_index not in visible:
            self.note_index = min(visible)
        return visible[self.note_index]

    def _chosen(self, everything=False):
        """(clip, notes) an edit applies to: the selected notes, else the
        current one, or with `everything` all of them."""
        c = self.note_clip()
        visible = self.visible_notes(c)
        chosen = [n for i, n in visible if i in self.note_selection]
        if not chosen:
            chosen = [n for _i, n in visible] if everything else [self.current_note()]
        if not chosen:
            raise Cannot(_("There are no notes in this item."))
        return c, chosen

    def _notes_changed(self, c, chosen):
        """Sort again, keeping the selection and the place on the same notes."""
        keep = [n for n in chosen if n in c.take.notes]
        current = c.take.notes[self.note_index] if \
            self.note_index < len(c.take.notes) else None
        had = bool(self.note_selection)
        c.take.sort()
        where = {id(n): i for i, n in enumerate(c.take.notes)}
        if had:
            self.note_selection = {where[id(n)] for n in keep}
        if current is not None:
            self.note_index = where[id(current)]

    # ---- describing ----
    def degree_text(self, pitch, beat):
        """The note's place in the maqam in force there, "3rd of Rast"."""
        name, tonic = self.project.maqam_at(beat)
        degrees = self.project.degrees(name)
        _octave, index, away = model.degree_of(pitch, tonic, degrees)
        if abs(away) > 30:
            # Translators: a note that does not belong to the maqam.
            return _("outside {maqam}").format(maqam=lib("saynames").say(name))
        theory = lib("maqamtheory")
        word = theory.degree_name(index, lib("maqamat")._is_arabic())
        # Translators: a note's degree, like "3rd of Rast".
        return _("{degree} of {maqam}").format(
            degree=word, maqam=lib("saynames").say(name))

    def note_text(self, n, c=None, full=False):
        c = c or self.note_clip()
        place = self.note_place(c, n)
        parts = [pitch_name(n.pitch + c.take.transpose * 100.0), self._where(place),
                 beats_text(n.len)]
        if full:
            parts.append(self.degree_text(n.pitch + c.take.transpose * 100.0, place))
            # Translators: how hard a note is played, 1 to 127.
            parts.append(_("velocity {n}").format(n=int(round(n.vel * 127))))
            if n.cents:
                # Translators: a note's exact tuning.
                parts.append(_("{cents} cents from the key").format(cents=number(n.cents, 1)))
        return ", ".join(parts)

    def chord_at(self, c, n):
        return [(i, x) for i, x in self.visible_notes(c) if abs(x.p - n.p) < 0.02]

    # ---- moving and selecting ----
    @speaks
    def open_notes(self):
        c = self.note_clip()
        visible = self.visible_notes(c)
        self.note_selection = set()
        later = [i for i, n in visible if self.note_place(c, n) >= self.cursor - _TINY]
        self.note_index = later[0] if later else (visible[0][0] if visible else 0)
        # Translators: the note editor opened on an item.
        return _("Notes of {item}").format(item=self.item_text(c)) if visible else \
            _("No notes yet. Press Insert to add one.")

    @speaks
    def step_note(self, delta, extend=False):
        """To the next or previous place where notes begin."""
        c = self.note_clip()
        now = self.current_note()
        visible = self.visible_notes(c)
        places = sorted({n.p for _i, n in visible})
        # Notes begun nearly together are one chord.
        steps = [p for k, p in enumerate(places) if k == 0 or p - places[k - 1] >= 0.02]
        at = max([k for k, p in enumerate(steps) if p <= now.p + _TINY] or [0]) + delta
        if not 0 <= at < len(steps):
            # Translators: refusal: already at the first or last note.
            raise Cannot(_("No more notes."))
        chord = [(i, n) for i, n in visible if 0 <= n.p - steps[at] < 0.02]
        if extend:
            self.note_selection |= {self.note_index} | {i for i, _n in chord}
        else:
            self.note_selection = set()
        self.note_index, n = chord[0]
        self.cursor = self.note_place(c, n)
        self._sound([x for _i, x in chord], c)
        if len(chord) > 1:
            names = ", ".join(pitch_name(x.pitch + c.take.transpose * 100.0) for _i, x in chord)
            # Translators: several notes together: how many, their names, where.
            return _("{n} notes: {names}, {where}").format(
                n=len(chord), names=names, where=self._where())
        return self.note_text(n, c)

    @speaks
    def step_in_chord(self, delta):
        c = self.note_clip()
        chord = self.chord_at(c, self.current_note())
        at = [i for i, _n in chord].index(self.note_index) + delta
        if not 0 <= at < len(chord):
            raise Cannot(_("No more notes."))
        self.note_index, n = chord[at]
        self._sound([n], c)
        return self.note_text(n, c)

    @speaks
    def toggle_note(self):
        self.current_note()
        self.note_selection ^= {self.note_index}
        # Translators: how many notes are selected now.
        return _("{notes} selected").format(notes=notes_text(len(self.note_selection)))

    @speaks
    def select_notes(self, same_pitch=False):
        """All notes; inside the time selection if there is one; or all of the
        current note's pitch."""
        c = self.note_clip()
        start, end = self.time_selection or (0.0, float("inf"))
        pitch = self.current_note().pitch if same_pitch else None
        self.note_selection = {
            i for i, n in self.visible_notes(c)
            if start - _TINY <= self.note_place(c, n) < end - _TINY
            and (pitch is None or abs(n.pitch - pitch) < 1)}
        return _("{notes} selected").format(notes=notes_text(len(self.note_selection)))

    def note_full_text(self):
        try:
            return self.note_text(self.current_note(), full=True)
        except Cannot as reason:
            return str(reason)

    @speaks
    def play_note(self):
        c, chosen = self._chosen()
        self._sound(chosen, c)
        return ""

    def _sound(self, notes, c):
        """Let the notes be heard on their own track for a moment."""
        if not self.preview or self.transport != "stopped" or not self.link.ready:
            return
        voices = []
        for n in notes[:8]:
            sounding = n.copy()
            sounding.set_pitch(n.pitch + c.take.transpose * 100.0)
            voices.append(self.link.note_on(sounding.key, sounding.cents, n.vel, self.track_id,
                                            silent=True))
        bpm = self.project.bpm_at(self.cursor)
        seconds = max(0.15, min(1.2, max(n.len for n in notes) * 60.0 / bpm))
        self.after(seconds, lambda: [self.link.note_off(v) for v in voices])

    # ---- editing ----
    def _edited(self, name, c, chosen, single, merge=None):
        """Finish an edit: one note says its new value, more say how many."""
        self._notes_changed(c, chosen)
        if len(chosen) > 1:
            single = "%s, %s" % (notes_text(len(chosen)), single)
        return self._done(name, single, merge)

    @speaks
    def add_note(self, pitch, length=None, vel=0.8, beat=None):
        """A note at the cursor; pitch in absolute cents."""
        c = self.note_clip()
        beat = self.cursor if beat is None else beat
        if beat < c.pos - _TINY:
            raise Cannot(_("The cursor is before the start of the item."))
        n = model.Note(beat - c.pos + c.take.offset, length or self.project.grid, 60, 0, vel)
        n.set_pitch(pitch)
        c.take.notes.append(n)
        c.len = max(c.len, clean(beat + n.len - c.pos))
        c.take.sort()
        self.note_index = c.take.notes.index(n)
        self.note_selection = set()
        self._sound([n], c)
        # Translators: the name of an undo step.
        return self._done(_("Add note"), self.note_text(n, c))

    @speaks
    def delete_notes(self):
        c, chosen = self._chosen()
        gone = {id(n) for n in chosen}
        c.take.notes = [n for n in c.take.notes if id(n) not in gone]
        self.note_selection = set()
        self.note_index = max(0, min(self.note_index, len(c.take.notes) - 1))
        # Translators: undo name, then how many notes were deleted.
        return self._done(_("Delete notes"), _("Deleted {notes}").format(
            notes=notes_text(len(chosen))))

    @speaks
    def change_pitch(self, cents):
        """Up or down by cents: 100 a semitone, 50 a quarter tone, 1 a cent."""
        c, chosen = self._chosen()
        if not all(0 <= n.pitch + cents <= 12700 for n in chosen):
            # Translators: refusal.
            raise Cannot(_("That is out of range."))
        for n in chosen:
            n.set_pitch(n.pitch + cents)
        self._sound(chosen, c)
        # Translators: the name of an undo step.
        return self._edited(_("Change pitch"), c, chosen, pitch_name(chosen[0].pitch),
                            merge=("pitch", c.id, len(chosen)))

    @speaks
    def change_degree(self, delta):
        """Up or down along the maqam in force at each note."""
        c, chosen = self._chosen()
        for n in chosen:
            name, tonic = self.project.maqam_at(self.note_place(c, n))
            degrees = self.project.degrees(name)
            octave, index, away = model.degree_of(n.pitch, tonic, degrees)
            if abs(away) > 30:
                # From outside the scale the first step only enters it.
                step = delta - 1 if delta > 0 and away < 0 else \
                    delta + 1 if delta < 0 and away > 0 else delta
            else:
                step = delta
            up, index = divmod(index + step, len(degrees))
            n.set_pitch(tonic + (octave + up) * 1200.0 + degrees[index])
        self._sound(chosen, c)
        first = chosen[0]
        # Translators: the name of an undo step.
        return self._edited(_("Change degree"), c, chosen, "%s, %s" % (
            pitch_name(first.pitch), self.degree_text(first.pitch, self.note_place(c, first))),
            merge=("degree", c.id, len(chosen)))

    @speaks
    def set_pitch(self, pitch):
        c, chosen = self._chosen()
        for n in chosen:
            n.set_pitch(pitch)
        self._sound(chosen[:1], c)
        return self._edited(_("Change pitch"), c, chosen, pitch_name(chosen[0].pitch))

    @speaks
    def set_cents(self, cents):
        """The exact distance from the note's key, -100 to 100."""
        cents = float(cents)
        if not -100 <= cents <= 100:
            # Translators: refusal.
            raise Cannot(_("Cents go from minus 100 to 100."))
        c, chosen = self._chosen()
        for n in chosen:
            n.cents = round(cents, 3)
        self._sound(chosen, c)
        # Translators: the name of an undo step.
        return self._edited(_("Tune note"), c, chosen, pitch_name(chosen[0].pitch))

    @speaks
    def move_notes(self, beats):
        c, chosen = self._chosen()
        earliest = min(n.p for n in chosen) - c.take.offset
        beats = max(beats, -earliest)
        for n in chosen:
            n.p = clean(n.p + beats)
        end = max(n.end for n in chosen) - c.take.offset
        if not c.loop and min(n.p for n in chosen) - c.take.offset >= c.len - _TINY:
            c.len = clean(end)          # never let a note vanish past the end
        self.cursor = self.note_place(c, chosen[0])
        # Translators: the name of an undo step.
        return self._edited(_("Move notes"), c, chosen, self._where(),
                            merge=("movenotes", c.id, len(chosen)))

    @speaks
    def change_length(self, beats):
        c, chosen = self._chosen()
        for n in chosen:
            n.len = max(model.MIN_LEN, clean(n.len + beats))
        # Translators: the name of an undo step.
        return self._edited(_("Note length"), c, chosen, beats_text(chosen[0].len),
                            merge=("notelen", c.id, len(chosen)))

    @speaks
    def set_note_length(self, beats):
        c, chosen = self._chosen()
        for n in chosen:
            n.len = max(model.MIN_LEN, clean(beats))
        return self._edited(_("Note length"), c, chosen, beats_text(chosen[0].len))

    @speaks
    def change_velocity(self, delta):
        """delta in MIDI steps of 1 to 127."""
        c, chosen = self._chosen()
        for n in chosen:
            n.vel = round(max(1 / 127.0, min(1.0, n.vel + delta / 127.0)), 4)
        self._sound(chosen, c)
        # Translators: the name of an undo step.
        return self._edited(_("Velocity"), c, chosen, _("velocity {n}").format(
            n=int(round(chosen[0].vel * 127))), merge=("vel", c.id, len(chosen)))

    @speaks
    def copy_notes(self, cut=False):
        c, chosen = self._chosen()
        first = min(n.p for n in chosen)
        self.clipboard = {"kind": "notes", "span": max(n.end for n in chosen) - first,
                          "notes": [(clean(n.p - first),) + n.data()[1:] for n in chosen]}
        if cut:
            self.delete_notes()
            # Translators: notes went to the clipboard.
            return _("Cut {notes}").format(notes=notes_text(len(chosen)))
        # Translators: notes went to the clipboard.
        return _("Copied {notes}").format(notes=notes_text(len(chosen)))

    @speaks
    def paste_notes(self):
        if not self.clipboard or self.clipboard["kind"] != "notes":
            # Translators: refusal.
            raise Cannot(_("There are no notes on the clipboard."))
        c = self.note_clip()
        base = self.cursor - c.pos + c.take.offset
        if self.cursor < c.pos - _TINY:
            raise Cannot(_("The cursor is before the start of the item."))
        new = [model.Note(p + base, *rest) for p, *rest in self.clipboard["notes"]]
        c.take.notes.extend(new)
        c.len = max(c.len, clean(max(n.end for n in new) - c.take.offset))
        self.note_selection = {-1}      # marks that there is a selection to keep
        self._notes_changed(c, new)
        self.note_index = min(self.note_selection)
        self.cursor = clean(self.cursor + self.clipboard["span"])
        # Translators: undo name, then what was pasted and where the cursor is.
        return self._done(_("Paste notes"), _("Pasted {notes}, now at {where}").format(
            notes=notes_text(len(new)), where=self._where()))

    # ---- whole-phrase tools, through the add-on's own transforms ----
    def _transform(self, work, name, sentence, tuning=False):
        """Run work(score) on the chosen notes, or on all if none is selected.
        Ticks count from the project's beginning, so grids fall where the
        metronome does."""
        score_lib = lib("score")
        c, chosen = self._chosen(everything=True)
        base = c.pos - c.take.offset
        score = score_lib.Score(_TPQ)
        track = score.new_track("t")
        pairs = []
        for n in chosen:
            s = score_lib.Note(n.key, round((n.p + base) * _TPQ), max(1, round(n.len * _TPQ)),
                               max(1, int(round(n.vel * 127))), n.cents)
            pairs.append((n, s, s.start, s.duration, s.velocity))
            track.add(s)
        work(score)
        changed = 0
        for n, s, start, duration, velocity in pairs:
            before = n.data()
            # Only what the tool changed: untouched values keep their fineness.
            if s.start != start:
                n.p = max(c.take.offset, clean(s.start / float(_TPQ) - base))
            if s.duration != duration:
                n.len = max(model.MIN_LEN, clean(s.duration / float(_TPQ)))
            if s.velocity != velocity:
                n.vel = round(s.velocity / 127.0, 4)
            n.key, n.cents = s.pitch_midi, round(s.cents, 3)
            changed += n.data() != before
        if not changed:
            # Translators: refusal: a tool found nothing to do.
            raise Cannot(_("Nothing needed changing."))
        self._notes_changed(c, chosen)
        # Translators: what a tool did and to how many notes.
        return self._done(name, _("{what}, {notes} changed").format(
            what=sentence, notes=notes_text(changed)))

    @speaks
    def quantise(self, grid=None, strength=1.0, swing=0.0, ends=False):
        """Pull note starts to the grid. strength 0 to 1; swing 0 to 0.5 of the
        grid delays every second step; ends also rounds the lengths."""
        grid = grid or self.project.grid
        ticks = max(1, int(round(grid * _TPQ)))
        strength = max(0.0, min(1.0, strength))
        tools = lib("transforms")

        def work(score):
            for s in score.tracks[0].notes:
                # Where the note belongs is decided before anything moves it.
                # On a swung grid the late step is home, so take its delay off
                # first; that way quantising twice changes nothing.
                delay = int(ticks * swing)
                step = min((abs(s.start - (k * ticks + (delay if k % 2 else 0))), k)
                           for k in range(s.start // ticks - 1, s.start // ticks + 3)
                           if k >= 0)[1]
                target = step * ticks + (delay if step % 2 else 0)
                s.start = int(round(s.start + (target - s.start) * strength))
                if ends:
                    whole = max(1, int(round(s.duration / float(ticks)))) * ticks
                    s.duration = int(round(s.duration + (whole - s.duration) * strength))
            tools.clamp_all(score)
        # Translators: notes were pulled to a grid.
        text = _("Quantised to {length}").format(length=beats_text(grid))
        if strength < 1:
            # Translators: how strongly notes were pulled to the grid.
            text += ", " + _("strength {percent} percent").format(percent=int(strength * 100))
        if swing:
            # Translators: how late every second step is.
            text += ", " + _("swing {percent} percent").format(percent=int(swing * 100))
        # Translators: the name of an undo step.
        return self._transform(work, _("Quantise"), text)

    @speaks
    def humanise(self, beats=0.02, velocity=6):
        seed = random.randrange(1 << 30)
        # Translators: small irregularities were added to notes.
        return self._transform(
            lambda s: lib("transforms").humanize(s, max(1, int(beats * _TPQ)), int(velocity),
                                                 seed=seed),
            _("Humanise"), _("Humanised"))

    @speaks
    def make_legato(self):
        # Translators: notes were lengthened to touch the next ones.
        return self._transform(lambda s: lib("transforms").legato(s, 0.0), _("Legato"),
                               _("Legato"))

    @speaks
    def make_staccato(self, fraction=0.5):
        # Translators: notes were shortened.
        return self._transform(lambda s: lib("transforms").staccato(s, fraction),
                               _("Staccato"), _("Staccato"))

    @speaks
    def crescendo(self, start=40, end=110):
        """Velocity rises or falls evenly over the chosen notes."""
        def work(score):
            notes = score.tracks[0].notes
            first, last = min(s.start for s in notes), max(s.start for s in notes)
            for s in notes:
                part = (s.start - first) / float(last - first) if last > first else 0.0
                s.velocity = max(1, min(127, int(round(start + (end - start) * part))))
        # Translators: notes grow louder or softer.
        return self._transform(work, _("Crescendo"), _("Velocity from {start} to {end}").format(
            start=start, end=end))

    @speaks
    def even_velocity(self, amount=0.5, target=80):
        # Translators: loud and soft notes were brought closer together.
        return self._transform(
            lambda s: lib("transforms").compress_dynamics(s, amount, target),
            _("Even velocity"), _("Velocity evened"))

    @speaks
    def invert_notes(self):
        """Mirror the melody around its first note."""
        # Translators: a melody was turned upside down.
        return self._transform(
            lambda s: lib("transforms").invert(s, s.tracks[0].notes[0].pitch_midi
                                               + s.tracks[0].notes[0].cents / 100.0),
            _("Invert"), _("Inverted"))

    @speaks
    def transpose_items(self, semitones):
        """Whole items, by semitones; 0.5 is a quarter tone. The notes keep
        their own pitch, so it can be taken back any time."""
        for _t, c in self._items():
            if c.kind != "midi":
                # Translators: refusal.
                raise Cannot(_("Only MIDI items can be transposed. For a recording, use "
                               "Pitch of audio."))
            c.take.transpose = round(max(-48.0, min(48.0, c.take.transpose + semitones)), 3)
        # Translators: undo name, then how far an item is transposed.
        return self._done(_("Transpose"), _("Transposed by {n} semitones").format(
            n=number(c.take.transpose)))

    # ---- maqam ----
    @speaks
    def snap_to_maqam(self):
        """Every chosen note to the nearest degree of the maqam in force."""
        c = self.note_clip()
        base = c.pos - c.take.offset

        def work(score):
            for s in score.tracks[0].notes:
                name, tonic = self.project.maqam_at(s.start / float(_TPQ))
                degrees = self.project.degrees(name)
                octave, index, _away = model.degree_of(s.pitch_midi * 100.0 + s.cents, tonic,
                                                       degrees)
                self._retune(s, tonic + octave * 1200.0 + degrees[index])
        beat = max(self.cursor, base)
        # Translators: notes were moved to the nearest degrees of a maqam.
        return self._transform(work, _("Snap to maqam"), _("Snapped to {maqam}").format(
            maqam=self.maqam_text(beat)))

    @staticmethod
    def _retune(s, pitch):
        n = model.Note(0, 1, 0)
        n.set_pitch(pitch)
        s.pitch_midi, s.cents = n.key, n.cents

    @speaks
    def change_maqam_of_notes(self, name, tonic=None):
        """The melody in another maqam: every degree becomes the same degree
        there, on the same tonic unless another is given."""
        maqam = model.maqam_named(name)
        if maqam is None:
            raise Cannot(_("There is no maqam called {name}.").format(name=name))
        new = self.project.degrees(name)

        def work(score):
            for s in score.tracks[0].notes:
                old_name, old_tonic = self.project.maqam_at(s.start / float(_TPQ))
                old = self.project.degrees(old_name)
                octave, index, away = model.degree_of(s.pitch_midi * 100.0 + s.cents,
                                                      old_tonic, old)
                if abs(away) > 30:          # an ornament between degrees stays one
                    lower = index if away > 0 else index - 1
                    index, away = lower, 0.5
                else:
                    away = 0.0

                def degree(k):
                    up, k = divmod(k, len(new))
                    return up * 1200.0 + new[k]
                place = degree(index) + (degree(index + 1) - degree(index)) * away
                self._retune(s, (old_tonic if tonic is None else tonic) + octave * 1200.0 + place)
        # Translators: a melody was rewritten in another maqam.
        return self._transform(work, _("Change maqam"), _("Now in {maqam}").format(
            maqam=lib("saynames").say(maqam["n"])))

    @speaks
    def identify_maqam(self):
        """Which maqam the chosen notes, or the item, seem to be in."""
        _c, chosen = self._chosen(everything=True)
        score_lib = lib("score")
        ranked = lib("maqamanalysis").analyze_notes([
            score_lib.Note(n.key, int(n.p * _TPQ), max(1, int(n.len * _TPQ)), 100, n.cents)
            for n in chosen])
        best, second = ranked[0], ranked[1]
        names = lib("saynames")
        # Translators: the most and second most likely maqam of some notes.
        return _("Most likely {maqam} on {tonic}, then {other} on {otherTonic}").format(
            maqam=names.say(best[0]), tonic=names.note(best[2]),
            other=names.say(second[0]), otherTonic=names.note(second[2]))

    def _span(self):
        """The time a generated track should fill."""
        if self.time_selection:
            return self.time_selection
        end = self.project.end()
        bars = 8 * self.project.bar_length(0.0)
        return (0.0, end if end > 0 else bars)

    @speaks
    def add_drone(self, fifth=True, preset="Drone"):
        """A held tonic, and fifth, that follows the maqam timeline."""
        start, end = self._span()
        take = model.Take("midi")
        changes = [e[0] for e in self.project.maqams if start < e[0] < end]
        for a, b in zip([start] + changes, changes + [end]):
            _name, tonic = self.project.maqam_at(a)
            for interval, vel in ((0, 0.45), (700, 0.35)) if fifth else ((0, 0.45),):
                n = model.Note(a - start, b - a, 48, 0, vel)
                n.set_pitch(tonic - 1200.0 + interval)
                take.notes.append(n)
        # Translators: the name of a track holding a drone.
        t = self._named("Drone")
        t.vol = -6.0
        self._give_instrument(t, "analog", preset)
        t.clips = [model.Clip(take, start, end - start)]
        self._insert_track(t)
        self.item_id = t.clips[0].id
        # Translators: undo name, then what was made.
        return self._done(_("Add drone"), _("Drone on {note}, {length}").format(
            note=pitch_name(self.project.maqam_at(start)[1] - 1200.0),
            length=beats_text(end - start)))

    @speaks
    def add_iqaa(self, name, layers=("Darbuka",), fills=0, texture=False):
        """A rhythm as real tracks. layers: any of Darbuka, Riqq and Daff, each
        its own track; fills: ornament every so many cycles, 0 for never."""
        iqa = None
        for x in lib("iqaat").IQAAT:
            if x["n"].lower() == lib("saynames").internal(name).lower():
                iqa = x
        if iqa is None:
            # Translators: refusal.
            raise Cannot(_("There is no rhythm called {name}.").format(name=name))
        ornaments = lib("ornaments")
        cell = 4.0 / iqa.get("res", 16)             # beats per written stroke
        cycle = clean(len(iqa["pat"]) * cell)
        start, end = self._span()
        made = []
        for layer in layers:
            take = model.Take("midi", iqa["n"])
            cycles = max(1, int(fills))
            for k in range(cycles):
                fancy = bool(fills) and k == cycles - 1
                for index, drum, velocity in ornaments.voiced_percussion(
                        iqa, ornamented=fancy, texture=texture and layer == "Darbuka"):
                    if layer == "Daff" and drum != ornaments.DRUM_DUM:
                        continue            # the frame drum only grounds the dums
                    scale = {"Darbuka": 1.0, "Riqq": 0.7}.get(layer, 0.8)
                    take.notes.append(model.Note(
                        k * cycle + index * cell, cell * 0.9, drum, 0, velocity / 127.0 * scale))
                if layer == "Riqq":
                    for i in range(int(round(cycle / 0.5))):
                        take.notes.append(model.Note(k * cycle + i * 0.5, 0.2,
                                                     ornaments.DRUM_TAMB, 0,
                                                     0.4 if i % 2 else 0.5))
            take.sort()
            take.period = clean(cycles * cycle)
            t = self._named(layer)
            t.pan = {"Riqq": 0.25, "Daff": -0.15}.get(layer, 0.0)
            self._give_instrument(t, "percussion", layer)
            c = model.Clip(take, start, max(cycle, end - start),
                           lib("saynames").say(iqa["n"]), iqa["n"])
            c.loop = True
            t.clips = [c]
            self._insert_track(t)
            made.append(t.name)
            self.item_id = c.id
        # Translators: undo name, then the rhythm and the tracks made for it.
        return self._done(_("Add rhythm"), _("{name}, {length} per cycle, on {tracks}").format(
            name=lib("saynames").say(iqa["n"]), length=beats_text(cycle), tracks=", ".join(made)))

    @speaks
    def double_melody(self, desc=None, preset="", octave=0, seconds=0.018):
        """The current item again on a new track with another instrument, a
        little loose in time: the heterophony of a takht."""
        c = self.note_clip()
        source = self._thawed()
        new = c.copy()
        rng = random.Random(c.id)
        for n in new.take.notes:
            n.p = max(new.take.offset, clean(
                n.p + rng.uniform(-seconds, seconds) * self.project.bpm_at(c.pos) / 60.0))
            n.vel = max(0.05, min(1.0, round(n.vel * rng.uniform(0.85, 1.0), 4)))
            if octave:
                n.set_pitch(n.pitch + 1200.0 * octave)
        new.take.sort()
        # Translators: a track playing the same melody as another.
        t = self._named(preset) if preset else model.Track(
            self._unique_name(_("{name} double").format(name=source.name)))
        t.output = source.output
        if desc:
            f = model.Fx(desc)
            f.preset = preset
            t.fx.append(f)
        elif source.instrument is not None:
            self._keep_states([source.instrument])
            t.fx.append(source.instrument.copy())
        t.clips = [new]
        self._insert_track(t, source.id)
        self.item_id = new.id
        # Translators: undo name, then the new track.
        return self._done(_("Double melody"), _("{name} plays the same melody").format(
            name=t.name))

    # ---- step input ----
    @speaks
    def toggle_step_input(self):
        """Write notes one by one from the musical keyboard, each a grid step."""
        self.step_input = not self.step_input
        self._step_beat = None
        if not self.step_input:
            # Translators: step input was switched off.
            return _("Step input off")
        c = self.current_item()
        if c is None or c.kind != "midi":
            self.insert_midi_item()
        # Translators: step input was switched on; {length} is each step.
        return _("Step input on, steps of {length}").format(
            length=beats_text(self.project.grid))

    def stepped(self, key, cents, vel, together=False):
        """A key was played. Keys pressed while another is still held join the
        same step, as a chord."""
        if together and self._step_beat is not None:
            beat = self._step_beat
        else:
            beat = self._step_beat = self.cursor
        preview, self.preview = self.preview, False     # it is sounding already
        try:
            text = self.add_note(key * 100.0 + cents, self.project.grid, vel, beat)
        finally:
            self.preview = preview
        self.cursor = clean(beat + self.project.grid)
        return text

    @speaks
    def step_rest(self):
        self._step_beat = None
        self.cursor = clean(self.cursor + self.project.grid)
        # Translators: a rest was entered; says where the next note goes.
        return _("Rest, now {where}").format(where=self._where())
