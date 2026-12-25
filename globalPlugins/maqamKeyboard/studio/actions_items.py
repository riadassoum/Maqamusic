# -*- coding: UTF-8 -*-
"""Studio actions on items (clips): cutting, moving, copying, takes, fades."""

from . import model
from .base import Actions, Cannot, speaks
from .i18n import _
from .model import beats_text, clean, count_text, db_text
from .sync import midi_events

_TINY = 1e-6


def items_text(n):
    # Translators: a number of items.
    return count_text(n, _("1 item"), _("{n} items"))


class ItemActions(Actions):

    # ---- describing and finding ----
    def item_text(self, c, full=False):
        t = c.take
        name = c.name or t.name
        if t.kind == "midi":
            # Translators: what an item holds.
            what = count_text(len(t.notes), _("1 note"), _("{n} notes")) if t.notes \
                else _("no notes")
        else:
            # Translators: what an item holds.
            what = _("audio")
        parts = []
        if len(self.selected) > 1 and c.id in self.selected:
            # Translators: an item or note that is part of the selection.
            parts.append(_("selected"))
        if c.mute:
            parts.append(_("muted"))
        parts.extend([name, what] if name else [what])
        parts.extend([self._where(c.pos), beats_text(c.len)])
        if c.loop:
            # Translators: an item that repeats its contents.
            parts.append(_("looped"))
        if len(c.takes) > 1:
            parts.append(self._take_text(c))
        if t.kind == "audio" and t.reverse:
            # Translators: an item that plays backwards.
            parts.append(_("reversed"))
        if t.kind == "audio" and abs(t.stretch - 1) > 1e-6:
            # Translators: a recording made longer or shorter at the same pitch.
            parts.append(_("stretched to {percent} percent").format(
                percent=model.number(t.stretch * 100, 1)))
        if t.kind == "audio" and t.pitch:
            parts.append(self._pitch_text(t.pitch))
        if full:
            if abs(c.gain) > 0.01:
                # Translators: the loudness of an item.
                parts.append(_("gain {level}").format(level=db_text(c.gain)))
            if c.fade_in:
                # Translators: an item's fade.
                parts.append(_("fade in {length}").format(length=beats_text(c.fade_in)))
            if c.fade_out:
                # Translators: an item's fade.
                parts.append(_("fade out {length}").format(length=beats_text(c.fade_out)))
        return ", ".join(parts)

    @staticmethod
    def _pitch_text(cents):
        # Translators: how far a recording is moved up (or, with minus, down).
        return _("pitch {n} semitones").format(n=model.number(cents / 100.0, 2))

    @staticmethod
    def _take_text(c):
        # Translators: which of several recordings of an item is heard.
        return _("take {n} of {total}").format(n=c.active + 1, total=len(c.takes))

    def current_item(self):
        """The item last visited, else the one under the cursor."""
        t = self.project.track(self.track_id)
        if t is None:
            return None
        c = t.clip(self.item_id) if self.item_id else None
        if c is None:
            for x in t.clips:
                if x.pos - _TINY <= self.cursor < x.end - _TINY:
                    c = x
        return c

    def _items(self):
        """[(track, item)] an action applies to: the selection or the current."""
        found = [(t, c) for t in self.project.tracks for c in t.clips if c.id in self.selected]
        if not found:
            c = self.current_item()
            if c is not None:
                found = [(self.project.track(self.track_id), c)]
        if not found:
            # Translators: refusal.
            raise Cannot(_("There is no item here."))
        for t, _c in found:
            if t.frozen:
                raise Cannot(self._frozen_text(t))
        return found

    @speaks
    def step_item(self, delta):
        """To the next or previous item on this track; the cursor goes along."""
        t = self._plain_track()
        if not t.clips:
            # Translators: refusal.
            raise Cannot(_("{name} is empty.").format(name=t.name))
        now = t.clip(self.item_id) if self.item_id else None
        if now is not None and abs(now.pos - self.cursor) < _TINY:
            index = t.clips.index(now) + delta
        elif delta > 0:
            index = len([c for c in t.clips if c.pos < self.cursor - _TINY])
        else:
            index = len([c for c in t.clips if c.pos < self.cursor - _TINY]) - 1
        if not 0 <= index < len(t.clips):
            # Translators: refusal: already at the first or last item.
            raise Cannot(_("No more items."))
        c = t.clips[index]
        self.item_id = c.id
        self.selected = {c.id}
        self.place_cursor(c.pos)
        return self.item_text(c)

    @speaks
    def toggle_item(self):
        c = self.current_item()
        if c is None:
            raise Cannot(_("There is no item here."))
        self.item_id = c.id
        self.selected ^= {c.id}
        # Translators: an item left the selection.
        word = _("selected") if c.id in self.selected else _("not selected")
        # Translators: how many items are selected now.
        return "%s, %s" % (word, _("{items} selected").format(
            items=items_text(len(self.selected))))

    @speaks
    def select_items(self, everywhere=False):
        """All items of the track, or of the project; inside the time
        selection if there is one."""
        tracks = self.project.tracks if everywhere else [self._plain_track()]
        start, end = self.time_selection or (0.0, float("inf"))
        self.selected = {c.id for t in tracks for c in t.clips
                         if c.pos < end - _TINY and c.end > start + _TINY}
        # Translators: how many items are selected now.
        return _("{items} selected").format(items=items_text(len(self.selected)))

    # ---- ripple ----
    def ripple_text(self):
        return {
            # Translators: whether later items follow when one is moved or deleted.
            model.RIPPLE_OFF: _("ripple off"),
            # Translators: later items on the same track follow.
            model.RIPPLE_TRACK: _("ripple on this track"),
            # Translators: later items on every track follow.
            model.RIPPLE_ALL: _("ripple on all tracks")}[self.project.ripple]

    def _rippled(self, sentence):
        """Forgetting that ripple is on ruins songs, so every edit says it."""
        if self.project.ripple != model.RIPPLE_OFF:
            sentence += ", " + self.ripple_text()
        return sentence

    @speaks
    def set_ripple(self, mode=None):
        modes = [model.RIPPLE_OFF, model.RIPPLE_TRACK, model.RIPPLE_ALL]
        self.project.ripple = mode or modes[(modes.index(self.project.ripple) + 1) % 3]
        # Translators: the name of an undo step.
        return self._done(_("Ripple mode"), self.ripple_text())

    def _shift(self, tracks, start, delta, but=(), marks=False):
        """Everything from `start` on moves by delta beats."""
        for t in tracks:
            for c in t.clips:
                if c.pos >= start - _TINY and c.id not in but:
                    c.pos = clean(max(0.0, c.pos + delta))
            for lane in t.automation:
                for point in lane["points"]:
                    if point[0] >= start - _TINY:
                        point[0] = clean(max(0.0, point[0] + delta))
                lane["points"].sort(key=lambda p: p[0])
            t.sort()
        if marks:
            for m in self.project.markers:
                if m["pos"] >= start - _TINY:
                    m["pos"] = clean(max(0.0, m["pos"] + delta))
            for r in self.project.regions:
                for side in ("start", "end"):
                    if r[side] >= start - _TINY:
                        r[side] = clean(max(0.0, r[side] + delta))

    # ---- cutting ----
    def _advance(self, c, beats):
        """Move the window of every take forward, without moving the clip."""
        seconds = self.project.seconds(c.pos + beats) - self.project.seconds(c.pos)
        for t in c.takes:
            if t.kind == "midi":
                t.offset = clean(t.offset + beats)
            else:
                t.offset = max(0.0, t.offset + seconds * t.speed)

    def _split(self, t, c, beat):
        """Cut c at beat; returns the right half."""
        right = c.copy()
        self._advance(right, beat - c.pos)
        right.pos = clean(beat)
        right.len = clean(c.end - beat)
        c.len = clean(beat - c.pos)
        right.fade_in = c.fade_out = 0.0
        c.tidy()
        right.tidy()
        t.clips.append(right)
        t.sort()
        if c.id in self.selected:
            self.selected.add(right.id)
        return right

    @speaks
    def split_items(self):
        """At the cursor: the selected items there, or any on this track. With
        a time selection the cut is made at both its ends."""
        beats = list(self.time_selection or (self.cursor,))

        def cuts(c):
            return any(c.pos + _TINY < b < c.end - _TINY for b in beats)
        chosen = {c.id for t in self.project.tracks for c in t.clips
                  if c.id in self.selected and cuts(c)}
        tracks = [t for t in self.project.tracks if any(c.id in chosen for c in t.clips)] \
            or [self._plain_track()]
        made = []
        for t in tracks:
            for b in beats:
                for c in list(t.clips):
                    if c.pos + _TINY < b < c.end - _TINY and (
                            not chosen or c.id in chosen or c.id in made):
                        if t.frozen:
                            raise Cannot(self._frozen_text(t))
                        made.append(self._split(t, c, b).id)
        if not made:
            # Translators: refusal.
            raise Cannot(_("There is no item to split here."))
        self.item_id = made[0]
        self.selected = {made[0]} if len(tracks) == 1 else set(made)
        # Translators: items were cut in two.
        return self._done(_("Split"), _("Split at {where}").format(where=self._where(beats[0]))
                          if len(made) == 1 else
                          # Translators: several cuts were made at once.
                          _("{n} splits").format(n=len(made)))

    @speaks
    def trim_start(self):
        """The item now begins at the cursor."""
        for t, c in self._items():
            delta = self.cursor - c.pos
            if delta >= c.len - _TINY:
                # Translators: refusal.
                raise Cannot(_("The cursor is after the end of the item."))
            if delta < 0 and c.kind == "audio" and not c.loop:
                spare = self.project.seconds(c.pos) - self.project.seconds(self.cursor)
                if spare * c.take.speed > c.take.offset + 1e-3:
                    # Translators: refusal.
                    raise Cannot(_("The recording does not begin that early."))
            self._advance(c, delta)
            c.len, c.pos = clean(c.len - delta), clean(self.cursor)
            c.tidy()
            t.sort()
        # Translators: the beginning of an item was cut off or uncovered.
        return self._done(_("Trim start"), _("Starts at {where}").format(where=self._where()))

    @speaks
    def trim_end(self):
        for _t, c in self._items():
            if self.cursor <= c.pos + _TINY:
                # Translators: refusal.
                raise Cannot(_("The cursor is before the start of the item."))
            c.len = clean(self.cursor - c.pos)
            c.tidy()
        # Translators: the end of an item was moved to the cursor.
        return self._done(_("Trim end"), _("Ends at {where}").format(where=self._where()))

    @speaks
    def set_item_length(self, beats):
        for _t, c in self._items():
            c.len = clean(beats)
            c.tidy()
        # Translators: the name of an undo step.
        return self._done(_("Item length"), beats_text(c.len))

    # ---- moving ----
    @speaks
    def move_items(self, beats):
        items = self._items()
        first = min(c.pos for _t, c in items)
        beats = max(beats, -first)
        if abs(beats) < _TINY:
            # Translators: refusal: the item is at the start of the project.
            raise Cannot(_("It is already at the beginning."))
        ids = {c.id for _t, c in items}
        if self.project.ripple == model.RIPPLE_ALL:
            self._shift(self.project.tracks, first, beats, ids, True)
        elif self.project.ripple == model.RIPPLE_TRACK:
            for t in {t.id: t for t, _c in items}.values():
                self._shift([t], min(c.pos for x, c in items if x is t), beats, ids)
        for t, c in items:
            c.pos = clean(c.pos + beats)
            t.sort()
        self.cursor = clean(first + beats)
        # Translators: the name of an undo step.
        return self._done(_("Move items"), self._rippled(self._where()),
                          merge=("move", tuple(sorted(ids))))

    @speaks
    def move_items_to_track(self, delta):
        plain = [t for t in self.project.tracks if t.kind == "track"]
        moves = []
        for t, c in self._items():
            index = plain.index(t) + delta
            if not 0 <= index < len(plain):
                # Translators: refusal.
                raise Cannot(_("There is no track there."))
            moves.append((t, self._thawed(plain[index].id), c))
        for old, new, c in moves:
            old.clips.remove(c)
            new.clips.append(c)
            new.sort()
        self.track_id = moves[0][1].id
        self._track_changed(False)
        # Translators: items were moved to another track.
        return self._done(_("Move items to track"), _("{items} now on {name}").format(
            items=items_text(len(moves)), name=moves[0][1].name))

    # ---- clipboard ----
    def _board(self, items):
        first = min(c.pos for _t, c in items)
        plain = [t for t in self.project.tracks if t.kind == "track"]
        top = min(plain.index(t) for t, _c in items)
        return {"kind": "items", "span": max(c.end for _t, c in items) - first,
                "items": [(plain.index(t) - top, c.pos - first, c.data()) for t, c in items]}

    @speaks
    def copy_items(self):
        items = self._items()
        self.clipboard = self._board(items)
        # Translators: items were put on the clipboard.
        return _("Copied {items}").format(items=items_text(len(items)))

    @speaks
    def cut_items(self):
        items = self._items()
        self.clipboard = self._board(items)
        # Translators: items were moved to the clipboard.
        return self._remove(items, _("Cut"), _("Cut {items}"))

    @speaks
    def delete_items(self):
        # Translators: items were deleted.
        return self._remove(self._items(), _("Delete items"), _("Deleted {items}"))

    def _remove(self, items, name, sentence):
        gone = sorted(items, key=lambda x: -x[1].pos)
        for t, c in gone:
            t.clips.remove(c)
        if self.project.ripple == model.RIPPLE_TRACK:
            for t, c in gone:
                self._shift([t], c.pos, -c.len)
        elif self.project.ripple == model.RIPPLE_ALL:
            # The gap closes once for everybody, however many items filled it.
            start = min(c.pos for _t, c in gone)
            end = max(c.end for _t, c in gone)
            self._shift(self.project.tracks, end, start - end, (), True)
        self.item_id = None
        self.selected = set()
        return self._done(name, self._rippled(sentence.format(items=items_text(len(items)))))

    @speaks
    def paste_items(self):
        """Items at the cursor, from the current track downwards."""
        if not self.clipboard or self.clipboard["kind"] != "items":
            # Translators: refusal.
            raise Cannot(_("There are no items on the clipboard."))
        made = self._place(self.clipboard, self.cursor)
        self.cursor = clean(self.cursor + self.clipboard["span"])
        # Translators: items were pasted; says where the cursor is now.
        return self._done(_("Paste"), self._rippled(_("Pasted {items}, now at {where}").format(
            items=items_text(len(made)), where=self._where())))

    def _place(self, board, beat):
        base = [t for t in self.project.tracks if t.kind == "track"]
        first = base.index(self._thawed())
        rows = sorted({row for row, _offset, _data in board["items"]})
        while len(base) <= first + rows[-1]:
            new = model.Track(self._unique_name(_("Track")))
            self.project.tracks.append(new)
            base.append(new)
        targets = {row: self._thawed(base[first + row].id) for row in rows}
        if self.project.ripple == model.RIPPLE_ALL:
            self._shift(self.project.tracks, beat, board["span"], (), True)
        elif self.project.ripple == model.RIPPLE_TRACK:
            self._shift(list(targets.values()), beat, board["span"])
        made = []
        for row, offset, data in board["items"]:
            c = model.Clip.load(data).copy()
            c.pos = clean(beat + offset)
            targets[row].clips.append(c)
            targets[row].sort()
            made.append(c)
        self.selected = {c.id for c in made}
        self.item_id = made[0].id
        return made

    @speaks
    def duplicate_items(self, times=1):
        """Copies right after the originals."""
        items = self._items()
        board = self._board(items)
        beat = min(c.pos for _t, c in items) + board["span"]
        here = self.track_id
        self.track_id = min((t for t, _c in items), key=lambda t: self.project.index(t.id)).id
        for _i in range(max(1, int(times))):
            self._place(board, beat)
            self.cursor = clean(beat)
            beat += board["span"]
        self.track_id = here
        # Translators: items were repeated; says where the last copy begins.
        return self._done(_("Duplicate"), self._rippled(
            _("Duplicated {items}, copy at {where}").format(
                items=items_text(len(items)), where=self._where())))

    # ---- making and joining ----
    @speaks
    def insert_midi_item(self, beats=None):
        """An empty MIDI item over the time selection, or one bar long."""
        t = self._thawed()
        start, end = self.time_selection or (
            self.cursor, self.cursor + (beats or self.project.bar_length(self.cursor)))
        c = model.Clip(model.Take("midi"), start, end - start)
        t.clips.append(c)
        t.sort()
        self.item_id, self.selected = c.id, {c.id}
        # Translators: an empty item was made.
        return self._done(_("New item"), _("New item, {where}, {length}").format(
            where=self._where(start), length=beats_text(c.len)))

    @speaks
    def join_items(self):
        """MIDI items become one with all their notes. Pieces of the same
        recording that still follow on become one again."""
        items = self._items()
        if len(items) < 2 or len({t.id for t, _c in items}) > 1:
            # Translators: refusal.
            raise Cannot(_("Select two or more items on one track to join them."))
        t = items[0][0]
        clips = sorted((c for _t, c in items), key=lambda c: c.pos)
        first, end = clips[0], max(c.end for c in clips)
        if all(c.kind == "midi" for c in clips):
            first.takes, first.active, first.loop = [self._merged_take(clips, first.pos)], 0, False
        else:
            for a, b in zip(clips, clips[1:]):
                if not self._continues(a, b):
                    # Translators: refusal.
                    raise Cannot(_("Only neighbouring pieces of one recording can be joined. "
                                   "To join different recordings, export them as one file."))
            first.fade_out = clips[-1].fade_out
        first.len = clean(end - first.pos)
        first.tidy()
        for c in clips[1:]:
            t.clips.remove(c)
        self.item_id, self.selected = first.id, {first.id}
        # Translators: items were joined into one.
        return self._done(_("Join"), _("Joined {items}").format(items=items_text(len(clips))))

    @staticmethod
    def _merged_take(clips, start):
        take = model.Take("midi", clips[0].take.name)
        for c in clips:
            if c.mute:
                continue
            notes, ccs = midi_events(c)
            for n in notes:
                note = model.Note(n["p"] + c.pos - start, n["len"], n["key"], n["cents"], n["vel"])
                if c.take.transpose:
                    note.set_pitch(note.pitch + c.take.transpose * 100.0)
                take.notes.append(note)
            take.ccs.extend([clean(x["p"] + c.pos - start), x["cc"], x["value"]] for x in ccs)
        take.sort()
        return take

    def _continues(self, a, b):
        x, y = a.take, b.take
        played = self.project.seconds(a.end) - self.project.seconds(a.pos)
        return ((x.kind, x.file, x.reverse, x.rate, x.stretch, x.pitch) ==
                (y.kind, y.file, y.reverse, y.rate, y.stretch, y.pitch)
                and abs(a.end - b.pos) < 1e-3 and not a.loop and not b.loop
                and abs(x.offset + played * x.speed - y.offset) < 5e-3)

    # ---- item settings ----
    def _flip(self, field, name, on, off):
        items = self._items()
        value = not getattr(items[0][1], field)
        for _t, c in items:
            setattr(c, field, value)
        text = on if value else off
        if len(items) > 1:
            text = "%s, %s" % (items_text(len(items)), text)
        return self._done(name, text)

    @speaks
    def toggle_item_mute(self):
        # Translators: undo name, then the two states of an item.
        return self._flip("mute", _("Mute item"), _("muted"), _("unmuted"))

    @speaks
    def toggle_item_loop(self):
        for _t, c in self._items():
            if not c.loop:
                for take in c.takes:
                    if take.kind == "midi" and not take.period:
                        # What repeats is what was visible when looping began.
                        take.period = clean(max(take.offset, 0.0) + c.len)
        # Translators: undo name, then whether an item repeats when made longer.
        return self._flip("loop", _("Loop item"), _("loops when lengthened"), _("does not loop"))

    @speaks
    def rename_item(self, name):
        for _t, c in self._items():
            c.name = name.strip()
        # Translators: the name of an undo step.
        return self._done(_("Rename item"), _("Renamed to {name}").format(name=name.strip()))

    @speaks
    def change_item_gain(self, delta):
        for _t, c in self._items():
            c.gain = round(max(-60.0, min(24.0, c.gain + delta)), 2)
        # Translators: the name of an undo step.
        return self._done(_("Item gain"), db_text(c.gain),
                          merge=("gain", tuple(sorted(self.selected))))

    @speaks
    def set_rate(self, rate):
        """Play a recording faster or slower, which also moves its pitch."""
        rate = max(0.1, min(8.0, float(rate)))
        for _t, c in self._items():
            if c.kind != "audio":
                # Translators: refusal.
                raise Cannot(_("Only audio items have a speed."))
            seconds = self.project.seconds(c.end) - self.project.seconds(c.pos)
            c.len = self.project.beats_after(c.pos, seconds * c.take.rate / rate)
            c.take.rate = rate
            c.tidy()
        # Translators: the name of an undo step; then the speed in percent.
        return self._done(_("Item speed"), _("Speed {percent} percent").format(
            percent=model.number(rate * 100, 1)))

    def _stretch(self, c, factor):
        seconds = self.project.seconds(c.end) - self.project.seconds(c.pos)
        long = seconds * factor / c.take.stretch
        c.len = self.project.beats_after(c.pos, long)
        c.take.stretch = factor
        c.tidy()

    def _audio_items(self):
        items = self._items()
        if any(c.kind != "audio" for _t, c in items):
            # Translators: refusal.
            raise Cannot(_("Only recordings can be stretched."))
        return items

    def _stretched(self, factor):
        # Translators: undo name, then the new length in percent of the recording.
        text = _("Stretched to {percent} percent").format(percent=model.number(factor * 100, 1))
        if not 0.67 <= factor <= 1.5:
            # Translators: a warning about a strong stretch.
            text += ", " + _("so much stretching can be heard")
        return self._done(_("Stretch"), text)

    @speaks
    def set_stretch(self, factor):
        """Make a recording longer or shorter without moving its pitch."""
        factor = max(0.25, min(4.0, float(factor)))
        for _t, c in self._audio_items():
            self._stretch(c, factor)
        return self._stretched(factor)

    @speaks
    def stretch_to_cursor(self):
        """The item is stretched until it ends at the cursor."""
        plans = []
        for _t, c in self._audio_items():
            now = self.project.seconds(c.end) - self.project.seconds(c.pos)
            wanted = self.project.seconds(self.cursor) - self.project.seconds(c.pos)
            factor = c.take.stretch * wanted / now
            if not 0.25 <= factor <= 4.0:
                # Translators: refusal.
                raise Cannot(_("That is too far. A recording can be stretched from a quarter "
                               "to four times its length."))
            plans.append((c, factor))
        for c, factor in plans:
            self._stretch(c, factor)
            c.len = max(model.MIN_LEN, clean(self.cursor - c.pos))
            c.tidy()
        return self._stretched(factor)

    @speaks
    def set_item_pitch(self, semitones):
        """Move the pitch of a recording and keep its length. 0.5 is a quarter tone."""
        cents = round(max(-2400.0, min(2400.0, semitones * 100.0)), 1)
        for _t, c in self._audio_items():
            c.take.pitch = cents
        # Translators: the name of an undo step.
        text = self._pitch_text(cents) if cents else _("original pitch")
        return self._done(_("Item pitch"), text)

    @speaks
    def set_fade(self, side, beats=None):
        """side "in" or "out"; without a length, the fade reaches the cursor."""
        for _t, c in self._items():
            length = beats
            if length is None:
                if not c.pos <= self.cursor <= c.end:
                    # Translators: refusal.
                    raise Cannot(_("Put the cursor inside the item first."))
                length = self.cursor - c.pos if side == "in" else c.end - self.cursor
            length = clean(max(0.0, min(length, c.len)))
            if side == "in":
                c.fade_in = length
                c.fade_out = min(c.fade_out, clean(c.len - length))
            else:
                c.fade_out = length
                c.fade_in = min(c.fade_in, clean(c.len - length))
        if side == "in":
            # Translators: undo name, then the length of the fade.
            return self._done(_("Fade in"), _("Fade in {length}").format(length=beats_text(length)))
        # Translators: undo name, then the length of the fade.
        return self._done(_("Fade out"), _("Fade out {length}").format(length=beats_text(length)))

    @speaks
    def crossfade(self, beats=0.25):
        """Neighbours fade into each other. Overlapping items use the overlap;
        audio items that just touch are lengthened to overlap first."""
        t = self._thawed()
        clips = [c for c in t.clips if c.id in self.selected and c.kind == "audio"]
        now = self.current_item()
        if len(clips) < 2 and now is not None:
            clips = [now] + [c for c in t.clips if c.pos > now.pos and c.kind == "audio"][:1]
        done = 0.0
        for a, b in zip(clips, clips[1:]):
            if a.kind != "audio":
                continue
            overlap = a.end - b.pos
            if abs(overlap) < model.MIN_LEN:
                grown = min(beats, a.len, b.len)
                if not a.loop:
                    left = (a.take.seconds - a.take.offset) / a.take.speed
                    grown = min(grown, self.project.beats_after(a.pos, left) - a.len)
                a.len = clean(a.len + max(0.0, grown))
                overlap = a.end - b.pos
            if model.MIN_LEN <= overlap <= min(a.len, b.len):
                a.fade_out = b.fade_in = done = clean(overlap)
                a.fade_in = min(a.fade_in, clean(a.len - overlap))
                b.fade_out = min(b.fade_out, clean(b.len - overlap))
        if not done:
            # Translators: refusal.
            raise Cannot(_("Select neighbouring audio items with some spare sound to crossfade."))
        # Translators: neighbouring items now fade into each other.
        return self._done(_("Crossfade"), _("Crossfaded over {length}").format(
            length=beats_text(done)))

    @speaks
    def reverse_items(self):
        for _t, c in self._items():
            take = c.take
            if take.kind == "midi":
                for n in take.notes:
                    n.p = clean(take.offset * 2 + c.len - n.end)
                take.sort()
            else:
                played = (self.project.seconds(c.end) - self.project.seconds(c.pos)) * take.speed
                take.offset = max(0.0, take.seconds - take.offset - played)
                take.reverse = not take.reverse
        # Translators: items now play backwards.
        return self._done(_("Reverse"), _("Reversed"))

    # ---- takes ----
    def _with_takes(self):
        _t, c = self._items()[0]
        if len(c.takes) < 2:
            # Translators: refusal.
            raise Cannot(_("This item has only one take."))
        return c

    @speaks
    def switch_take(self, delta=1):
        c = self._with_takes()
        c.active = (c.active + delta) % len(c.takes)
        # Translators: the name of an undo step.
        return self._done(_("Choose take"), self._take_text(c))

    @speaks
    def delete_take(self):
        c = self._with_takes()
        del c.takes[c.active]
        c.active = min(c.active, len(c.takes) - 1)
        # Translators: a take was deleted; {now} is like "take 1 of 2".
        return self._done(_("Delete take"), _("Take deleted, now {now}").format(
            now=self._take_text(c)))

    @speaks
    def keep_take(self):
        """Comping finished: only the takes being heard stay."""
        for _t, c in self._items():
            c.takes, c.active = [c.take], 0
        # Translators: all takes but the chosen ones were removed.
        return self._done(_("Keep chosen takes"), _("Kept only the chosen take"))

    @speaks
    def comp_here(self, delta=1):
        """For the time selection only, switch to another take: the item is
        cut at both ends of the selection when needed."""
        t = self._thawed()
        if not self.time_selection:
            # Translators: refusal.
            raise Cannot(_("Select the time where you want the other take."))
        start, end = self.time_selection
        for b in (start, end):
            for c in list(t.clips):
                if c.pos + _TINY < b < c.end - _TINY and len(c.takes) > 1:
                    self._split(t, c, b)
        inside = [c for c in t.clips if c.pos >= start - _TINY and c.end <= end + _TINY
                  and len(c.takes) > 1]
        if not inside:
            # Translators: refusal.
            raise Cannot(_("There are no takes in the time selection."))
        for c in inside:
            c.active = (c.active + delta) % len(c.takes)
        self.item_id, self.selected = inside[0].id, {c.id for c in inside}
        # Translators: another take was chosen for part of an item.
        return self._done(_("Comp take"), self._take_text(inside[0]))

    # ---- time ranges ----
    def _need_time(self):
        if not self.time_selection:
            # Translators: refusal.
            raise Cannot(_("Select some time first."))
        return self.time_selection

    @speaks
    def remove_time(self):
        """Cut the selected time out of the whole project."""
        start, end = self._need_time()
        self._no_frozen(start)
        p = self.project
        for t in p.all_tracks():
            for b in (start, end):
                for c in list(t.clips):
                    if c.pos + _TINY < b < c.end - _TINY:
                        self._split(t, c, b)
            t.clips = [c for c in t.clips
                       if not (c.pos >= start - _TINY and c.end <= end + _TINY)]
            for lane in t.automation:
                lane["points"] = [x for x in lane["points"] if not start <= x[0] < end]
        p.markers = [m for m in p.markers if not start <= m["pos"] < end]
        for r in p.regions:
            for side in ("start", "end"):
                if start < r[side] < end:
                    r[side] = end if side == "start" else start
        p.regions = [r for r in p.regions if r["end"] > r["start"]]
        self._shift(p.all_tracks(), end, start - end, (), True)
        self._shift_events(end, start - end, start)
        self.time_selection = None
        self.cursor = start
        # Translators: a stretch of time was removed from every track.
        return self._done(_("Remove time"), _("Removed {length} from every track").format(
            length=beats_text(end - start)))

    @speaks
    def insert_time(self, beats=None):
        """Empty time at the cursor on every track."""
        start = self.cursor
        if self.time_selection:
            start, end = self.time_selection
            beats = end - start
        beats = beats or self.project.bar_length(start)
        self._no_frozen(start)
        for t in self.project.tracks:
            for c in list(t.clips):
                if c.pos + _TINY < start < c.end - _TINY:
                    self._split(t, c, start)
        self._shift(self.project.all_tracks(), start, beats, (), True)
        self._shift_events(start, beats)
        # Translators: empty time was inserted on every track.
        return self._done(_("Insert time"), _("Inserted {length} at {where}").format(
            length=beats_text(beats), where=self._where(start)))

    def _no_frozen(self, start):
        # What waits inside a frozen track would not move along.
        for t in self.project.tracks:
            if t.frozen and any(c.end > start for c in t.clips):
                raise Cannot(self._frozen_text(t))

    def _shift_events(self, start, delta, floor=0.0):
        """Tempo, metre and maqam changes move with the music."""
        for field in ("tempo", "meter", "maqams"):
            kept, inside = [], None
            for e in getattr(self.project, field):
                if delta < 0 and floor <= e[0] < start and e[0] > 0:
                    inside = e                  # the last one still rules after the cut
                elif e[0] >= start and e[0] > 0:
                    if inside is not None and e[0] > start + _TINY:
                        kept.append([clean(floor)] + list(inside[1:]))
                    inside = None
                    kept.append([clean(e[0] + delta)] + list(e[1:]))
                else:
                    kept.append(list(e))
            if inside is not None:
                kept.append([clean(floor)] + list(inside[1:]))
            unique = {}
            for e in kept:
                unique[e[0]] = e
            setattr(self.project, field, [unique[k] for k in sorted(unique)])
