# -*- coding: UTF-8 -*-
"""Studio actions on time: the cursor, playing, recording, markers, regions,
tempo, metre, the maqam timeline, loop, punch and the metronome."""

import time

from . import model
from .base import Actions, Cannot, speaks
from .i18n import _, lib
from .model import beats_text, clean, count_text, number, seconds_text

_TINY = 1e-6


class TimeActions(Actions):

    def _drive(self, method, params, done=None):
        """A transport request. While one is unanswered, what the engine
        reports about its state is older than what was just asked."""
        self._driving += 1

        def answered(ok, result):
            self._driving = max(0, self._driving - 1)
            if done:
                done(ok, result)
            elif not ok:
                self.say(str(result))
        self.sync.ask(method, params, answered)

    def transport_event(self, state, beat):
        """The engine started, moved or stopped by itself."""
        if self._driving:
            return
        if state in ("playing", "recording"):
            self.transport, self.play_from = state, (beat, time.monotonic())
        elif state == "stopped" and self.transport != "stopped":
            self._end_ride()
            self.transport, self.play_from, self.stop_at = "stopped", None, None
        elif state in ("paused", "countin"):
            self.transport = state

    # ---- the cursor ----
    def place_cursor(self, beat):
        """Move without speaking; the engine follows if it is playing."""
        self.cursor = clean(max(0.0, beat))
        self._locate()

    def _locate(self):
        # While recording the engine must be left alone.
        if self.transport == "playing":
            self.play_from = (self.cursor, time.monotonic())
            self._drive("transport.locate", {"beat": self.cursor})

    def _moved_text(self, old):
        """Only what changed: inside the same bar just the beat."""
        bar, beat = self.project.bar_beat(self.cursor)
        parts = []
        if self.project.bar_beat(old)[0] == bar and abs(old - self.cursor) > _TINY:
            # Translators: the cursor moved inside a bar.
            parts.append(_("beat {beat}").format(beat=number(beat, 3)))
        elif abs(beat - 1) < 1e-4:
            # Translators: the cursor is at the start of a bar.
            parts.append(_("bar {bar}").format(bar=bar))
        else:
            parts.append(self._where())
        parts.extend(self._here())
        return ", ".join(parts)

    def _here(self):
        """Marker names and items of this track that begin exactly here."""
        found = [m["name"] for m in self.project.markers if abs(m["pos"] - self.cursor) < _TINY]
        t = self.project.track(self.track_id)
        if t is not None:
            found.extend(self.item_text(c).split(",")[0] for c in t.clips
                         if abs(c.pos - self.cursor) < _TINY)
        return found

    @speaks
    def go_to(self, beat):
        old = self.cursor
        self.place_cursor(beat)
        return self._moved_text(old)

    @speaks
    def step_beats(self, beats):
        if self.cursor + beats < -_TINY and self.cursor < _TINY:
            # Translators: refusal: the cursor is already there.
            return _("Beginning")
        return self.go_to(self.cursor + beats)

    def step_beat(self, delta):
        """By beats as the metre counts them."""
        _start, _bar, _num, den = self.project.meter_at(self.cursor)
        return self.step_beats(delta * 4.0 / den)

    def step_grid(self, delta):
        grid = self.project.grid
        position = self.cursor / grid
        target = round(position) + delta if abs(position - round(position)) < 1e-4 else (
            int(position) + (1 if delta > 0 else 0))
        return self.step_beats(target * grid - self.cursor)

    def step_bar(self, delta):
        bar, beat = self.project.bar_beat(self.cursor)
        if delta < 0 and beat > 1.0001:
            delta += 1                          # first to the start of this bar
        if bar + delta < 1:
            return self.step_beats(-1.0) if self.cursor < _TINY else self.go_to(0.0)
        return self.go_to(self.project.bar_start(bar + delta))

    def go_to_bar(self, bar):
        return self.go_to(self.project.bar_start(bar))

    def go_start(self):
        return self.go_to(0.0)

    def go_end(self):
        return self.go_to(self.project.end())

    @speaks
    def set_grid(self, beats):
        self.project.grid = clean(max(1.0 / 32, beats))
        # Translators: the step for moving and quantising.
        return self._done(_("Grid"), _("Grid {length}").format(
            length=beats_text(self.project.grid)))

    GRIDS = (4.0, 2.0, 1.0, 0.5, 1.0 / 3, 0.25, 1.0 / 6, 0.125)

    def cycle_grid(self, delta):
        now = min(range(len(self.GRIDS)),
                  key=lambda i: abs(self.GRIDS[i] - self.project.grid))
        return self.set_grid(self.GRIDS[max(0, min(len(self.GRIDS) - 1, now + delta))])

    def where_text(self, full=False):
        """Where am I. In full it adds time, tempo, metre, maqam and modes."""
        beat = self.play_position()
        parts = [self._where(beat)]
        t = self.project.track(self.track_id)
        if t is not None:
            parts.append(t.name)
            for c in t.clips:
                if c.pos - _TINY <= beat < c.end - _TINY:
                    # Translators: the cursor is inside the item named.
                    parts.append(_("inside {item}").format(
                        item=self.item_text(c).split(", ")[0]))
        if not full:
            return ", ".join(parts)
        parts.append(seconds_text(self.project.seconds(beat)))
        # Translators: the tempo, in beats per minute.
        parts.append(_("tempo {bpm}").format(bpm=number(self.project.bpm_at(beat), 2)))
        _start, _bar, num, den = self.project.meter_at(beat)
        # Translators: the time signature, like "metre 10 8".
        parts.append(_("metre {num} {den}").format(num=num, den=den))
        parts.append(self.maqam_text(beat))
        # Translators: the step for moving and quantising.
        parts.append(_("grid {length}").format(length=beats_text(self.project.grid)))
        for r in self.project.regions:
            if r["start"] <= beat < r["end"]:
                # Translators: the cursor is inside a named region.
                parts.append(_("region {name}").format(name=r["name"]))
        if self.time_selection:
            parts.append(self._selection_text())
        if self.project.loop["on"]:
            # Translators: playing repeats a stretch.
            parts.append(_("loop on"))
        if self.project.punch["on"]:
            # Translators: recording happens only inside a stretch.
            parts.append(_("punch on"))
        if self.project.ripple != model.RIPPLE_OFF:
            parts.append(self.ripple_text())
        if self.automation_mode != "read":
            parts.append(self.automation_mode_text())
        parts.append(self.transport_text())
        return ", ".join(parts)

    def maqam_text(self, beat=None):
        name, tonic = self.project.maqam_at(self.cursor if beat is None else beat)
        # Translators: a maqam and its tonic, like "Bayati on D 4".
        return _("{maqam} on {note}").format(maqam=name, note=model.pitch_name(tonic))

    # ---- time selection ----
    def _selection_text(self):
        start, end = self.time_selection
        # Translators: the selected time.
        return _("selected {start} to {end}, {length}").format(
            start=self._where(start), end=self._where(end), length=beats_text(end - start))

    @speaks
    def mark_selection(self, side):
        """[ and ]: one end of the time selection goes to the cursor. The
        first press only remembers the place."""
        place = self.play_position()
        other = self._pending_edge if self.time_selection is None else \
            self.time_selection[1 if side == "start" else 0]
        if other is None or (place >= other if side == "start" else place <= other):
            self._pending_edge = place
            self.time_selection = None
            if side == "start":
                # Translators: the first end of a time selection was set.
                return _("Selection starts at {where}").format(where=self._where(place))
            # Translators: the last end of a time selection was set.
            return _("Selection ends at {where}").format(where=self._where(place))
        self.time_selection = (place, other) if side == "start" else (other, place)
        self._pending_edge = None
        return self._selection_text()

    @speaks
    def select_time(self, start, end):
        if end - start < model.MIN_LEN:
            # Translators: refusal.
            raise Cannot(_("The selection would be empty."))
        self.time_selection = (clean(start), clean(end))
        return self._selection_text()

    @speaks
    def select_time_of_items(self):
        items = self._items()
        return self.select_time(min(c.pos for _t, c in items), max(c.end for _t, c in items))

    @speaks
    def clear_selection(self):
        had = self.time_selection or len(self.selected) > 0 or self._pending_edge is not None
        self.time_selection = self._pending_edge = None
        self.selected = set()
        # Translators: the time and item selection was removed.
        return _("Selection cleared") if had else _("Nothing was selected")

    # ---- playing ----
    def play_position(self):
        """Where the music is now, from the last word of the engine and the clock."""
        if self.transport not in ("playing", "recording") or not self.play_from:
            return self.cursor
        beat, since = self.play_from
        now = self.project.beat_at(self.project.seconds(beat) + time.monotonic() - since)
        loop = self.project.loop
        if loop["on"] and self.transport == "playing" and beat < loop["end"] <= now:
            now = loop["start"] + (now - loop["start"]) % (loop["end"] - loop["start"])
        return clean(now)

    def transport_text(self):
        # Translators: what the studio is doing.
        return {"playing": _("playing"), "recording": _("recording"), "paused": _("paused"),
                "countin": _("counting in")}.get(self.transport, _("stopped"))

    def _need_engine(self):
        if not self.link.ready:
            # Translators: refusal.
            raise Cannot(_("The audio engine is not running."))

    @speaks
    def play(self, start=None):
        """Play from the cursor. Says nothing: the music is the answer."""
        self._need_engine()
        start = self.cursor if start is None else start
        self.reset_meters()
        self.transport, self.play_from = "playing", (start, time.monotonic())
        self._drive("transport.play", {"from": start})
        return ""

    def play_stop(self):
        return self.play() if self.transport in ("stopped", "paused") else self.stop()

    @speaks
    def play_selection(self):
        """Play only the selected time, once."""
        start, end = self._need_time()
        self.stop_at = end
        return self.play(start)

    @speaks
    def stop(self, here=False):
        """Stop. The cursor stays where it was, or with `here` moves to where
        the music stopped."""
        recording = self.transport in ("recording", "countin")
        if here:
            self.cursor = self.play_position()
        self.stop_at = None
        if self.transport != "stopped":
            self._drive("transport.stop", {})
        self._end_ride()
        self.transport, self.play_from = "stopped", None
        if here:
            return self._where()
        # Translators: recording ended.
        return _("Stopped") if recording else ""

    @speaks
    def pause(self):
        self._need_engine()
        if self.transport != "playing":
            return self.play()
        self.cursor = self.play_position()
        self._drive("transport.pause", {})
        self.transport, self.play_from = "paused", None
        return self._where()

    def tick(self):
        """Called several times a second by the window."""
        if self.announce_markers and self.transport == "playing":
            now, last = self.play_position(), self._passed
            self._passed = now
            if last is not None and last <= now < last + 4:
                for m in self.project.markers:
                    if last < m["pos"] <= now:
                        self.say(m["name"])
        else:
            self._passed = None
        if self.stop_at is not None and self.transport == "playing" \
                and self.play_position() >= self.stop_at:
            self.stop()

    # ---- recording ----
    RECORD_MODES = ("overdub", "takes", "replace")

    def record_mode_text(self, mode=None):
        return {
            # Translators: new notes join the item already there.
            "overdub": _("Overdub: new notes join the item"),
            # Translators: every recording becomes a take of the item.
            "takes": _("Takes: every recording is kept as a take"),
            # Translators: a recording takes the place of what was there.
            "replace": _("Replace: a recording replaces what was there")}[mode or self.record_mode]

    def cycle_record_mode(self):
        modes = self.RECORD_MODES
        self.record_mode = modes[(modes.index(self.record_mode) + 1) % len(modes)]
        return self.record_mode_text()

    @speaks
    def record(self):
        """Record every armed track from the cursor; arms this one if none is."""
        self._need_engine()
        if self.transport in ("recording", "countin"):
            return self.stop()
        armed = [t for t in self.project.tracks if t.arm]
        spoken = ""
        if not armed:
            t = self._thawed()
            t.arm = True
            # Translators: the name of an undo step.
            self.history.commit(_("Arm for recording"))
            # Translators: recording begins on a track that was not armed yet.
            spoken = _("Recording {name}").format(name=t.name)
        punch = self.project.punch
        start = self.cursor
        request = {"from": start, "dir": self.media_folder()}
        if self.project.count_in:
            request["countInBars"] = self.project.count_in
        if punch["on"] and punch["end"] > punch["start"]:
            request["punch"] = {"start": punch["start"], "end": punch["end"]}
            if start >= punch["end"]:
                # Translators: refusal.
                raise Cannot(_("The cursor is after the punch range."))
        self._recording_group = object()
        self.reset_meters()
        self.transport, self.play_from = "recording", (start, time.monotonic())

        def started(ok, result):
            if not ok:
                self.transport, self.play_from = "stopped", None
                self.say(str(result))
        self._drive("transport.record", request, started)
        return spoken

    def recorded_midi(self, data):
        """The engine hands over what was played on one track."""
        t = self.project.track(data.get("track"))
        notes = [model.Note(n["p"], n["len"], n["key"], n.get("cents", 0.0), n.get("vel", 0.8))
                 for n in data.get("notes", ())]
        if t is None or not (notes or data.get("ccs")):
            return
        start = data.get("start", self.cursor)
        length = max(data.get("len") or 0.0, max([n.end for n in notes] or [0.0]))
        take = model.Take("midi")
        take.notes = notes
        take.ccs = [[c["p"], c["cc"], c["value"]] for c in data.get("ccs", ())]
        self._place_recording(t, take, start, length, data.get("pass", 0))
        self._recorded_text(t, count_text(len(notes), _("1 note"), _("{n} notes")))

    def recorded_audio(self, data):
        t = self.project.track(data.get("track"))
        if t is None:
            return
        take = model.Take("audio")
        take.file, take.offset = data["file"], data.get("offset", 0.0)
        start, length = data.get("start", self.cursor), max(model.MIN_LEN, data.get("beats", 0.0))
        take.seconds = data.get("seconds") or take.offset + (
            self.project.seconds(start + length) - self.project.seconds(start))
        self._place_recording(t, take, start, length, data.get("pass", 0))
        self._recorded_text(t, beats_text(length))

    def _recorded_text(self, t, what):
        # Translators: the name of an undo step. All tracks of one recording
        # are undone together.
        self.history.commit(_("Recording"), merge=("record", id(self._recording_group)))
        self._revalidate()
        # Translators: spoken after recording; {what} is like "14 notes".
        self.say(_("{track}: {what}").format(track=t.name, what=what))

    def _place_recording(self, t, take, start, length, number_of_pass):
        """As the record mode says: join, become a take, or replace. Later
        passes of a loop are always takes: nothing played is thrown away."""
        under = [c for c in t.clips if c.pos < start + length - _TINY and c.end > start + _TINY]
        mode = "takes" if number_of_pass else self.record_mode
        if mode == "overdub" and take.kind == "midi":
            for c in under:
                if c.kind == "midi" and not c.loop and c.pos <= start + _TINY \
                        and c.end >= start + length - _TINY:
                    shift = start - c.pos + c.take.offset
                    for n in take.notes:
                        n.p = clean(n.p + shift)
                    c.take.notes.extend(take.notes)
                    c.take.ccs.extend([clean(p + shift), cc, v] for p, cc, v in take.ccs)
                    c.take.sort()
                    self.item_id, self.selected = c.id, {c.id}
                    return
        if mode == "takes":
            for c in under:
                if abs(c.pos - start) < 0.01 and c.kind == take.kind:
                    # Translators: the automatic name of a recorded take.
                    take.name = _("Take {n}").format(n=len(c.takes) + 1)
                    c.takes.append(take)
                    c.active = len(c.takes) - 1
                    c.len = max(c.len, clean(length))
                    self.item_id, self.selected = c.id, {c.id}
                    return
        if mode == "replace":
            for c in under:
                for b in (start, start + length):
                    for x in list(t.clips):
                        if x.pos + _TINY < b < x.end - _TINY:
                            self._split(t, x, b)
            t.clips = [c for c in t.clips
                       if not (c.pos >= start - _TINY and c.end <= start + length + _TINY)]
        c = model.Clip(take, start, length)
        t.clips.append(c)
        t.sort()
        self.item_id, self.selected = c.id, {c.id}

    # ---- loop, punch, metronome ----
    def _range(self, box, name, on, off):
        """Switch a range on over the time selection, or off."""
        if self.time_selection and (not box["on"] or
                                    (box["start"], box["end"]) != self.time_selection):
            box["start"], box["end"] = self.time_selection
            box["on"] = True
        elif not box["on"] and box["end"] <= box["start"]:
            raise Cannot(_("Select some time first."))
        else:
            box["on"] = not box["on"]
        if not box["on"]:
            return self._done(name, off)
        # Translators: a range was switched on, like "Loop on, bar 1, beat 1 to bar 3, beat 1".
        return self._done(name, _("{on}, {start} to {end}").format(
            on=on, start=self._where(box["start"]), end=self._where(box["end"])))

    @speaks
    def toggle_loop(self):
        # Translators: undo name, then the two states.
        return self._range(self.project.loop, _("Loop"), _("Loop on"), _("Loop off"))

    @speaks
    def toggle_punch(self):
        # Translators: undo name, then the two states.
        return self._range(self.project.punch, _("Punch"), _("Punch on"), _("Punch off"))

    @speaks
    def toggle_metronome(self):
        m = self.project.metronome
        m["on"] = not m["on"]
        # Translators: undo name, then the two states.
        return self._done(_("Metronome"), _("Metronome on") if m["on"] else _("Metronome off"))

    @speaks
    def set_metronome(self, volume=None, accents=None):
        m = self.project.metronome
        if volume is not None:
            m["volume"] = max(-60.0, min(6.0, float(volume)))
        if accents is not None:
            m["accents"] = list(accents)
        # Translators: how loud the metronome is.
        return self._done(_("Metronome"), _("Metronome at {level}").format(
            level=model.db_text(m["volume"])))

    @speaks
    def set_count_in(self, bars=None):
        p = self.project
        p.count_in = (p.count_in + 1) % 5 if bars is None else max(0, min(8, int(bars)))
        # Translators: undo name, then how long is counted before recording.
        return self._done(_("Count-in"), _("No count-in") if not p.count_in else
                          count_text(p.count_in, _("Count-in of 1 bar"), _("Count-in of {n} bars")))

    # ---- markers and regions ----
    @speaks
    def add_marker(self, name=""):
        place = self.play_position()
        for m in self.project.markers:
            if abs(m["pos"] - place) < _TINY:
                # Translators: refusal.
                raise Cannot(_("There is already a marker here: {name}").format(name=m["name"]))
        taken = {m["name"] for m in self.project.markers}
        n = len(taken) + 1
        # Translators: the automatic name of a marker.
        while not name and _("Marker {n}").format(n=n) in taken:
            n += 1
        name = name or _("Marker {n}").format(n=n)
        self.project.markers.append({"id": model.new_id("m"), "pos": place, "name": name})
        self.project.markers.sort(key=lambda m: m["pos"])
        # Translators: undo name, then the marker and its place.
        return self._done(_("Add marker"), "%s, %s" % (name, self._where(place)))

    def marker_here(self):
        for m in self.project.markers:
            if abs(m["pos"] - self.cursor) < _TINY:
                return m
        return None

    def _need_marker(self, mid=None):
        for m in self.project.markers:
            if m["id"] == mid:
                return m
        found = self.marker_here()
        if found is None:
            # Translators: refusal.
            raise Cannot(_("There is no marker here."))
        return found

    @speaks
    def delete_marker(self, mid=None):
        m = self._need_marker(mid)
        self.project.markers.remove(m)
        # Translators: undo name, then what was deleted.
        return self._done(_("Delete marker"), _("Deleted {name}").format(name=m["name"]))

    @speaks
    def rename_marker(self, name, mid=None):
        m = self._need_marker(mid)
        m["name"] = name.strip() or m["name"]
        # Translators: the name of an undo step.
        return self._done(_("Rename marker"), _("Renamed to {name}").format(name=m["name"]))

    @speaks
    def step_marker(self, delta):
        """To the next marker or edge of a region."""
        places = {m["pos"] for m in self.project.markers}
        for r in self.project.regions:
            places |= {r["start"], r["end"]}
        if delta > 0:
            ahead = sorted(x for x in places if x > self.cursor + _TINY)
        else:
            ahead = sorted((x for x in places if x < self.cursor - _TINY), reverse=True)
        if not ahead:
            # Translators: refusal: no marker in that direction.
            raise Cannot(_("No more markers."))
        self.place_cursor(ahead[0])
        names = [m["name"] for m in self.project.markers if m["pos"] == ahead[0]]
        for r in self.project.regions:
            if r["start"] == ahead[0]:
                # Translators: the cursor is at the beginning of a region.
                names.append(_("start of {name}").format(name=r["name"]))
            if r["end"] == ahead[0]:
                # Translators: the cursor is at the end of a region.
                names.append(_("end of {name}").format(name=r["name"]))
        return ", ".join(names + [self._where()])

    @speaks
    def go_to_marker(self, n):
        """Markers by number, from 1."""
        if not 1 <= n <= len(self.project.markers):
            # Translators: refusal.
            raise Cannot(_("There is no marker {n}.").format(n=n))
        m = self.project.markers[n - 1]
        self.place_cursor(m["pos"])
        return "%s, %s" % (m["name"], self._where())

    @speaks
    def add_region(self, name=""):
        start, end = self._need_time()
        # Translators: the automatic name of a region.
        name = name or _("Region {n}").format(n=len(self.project.regions) + 1)
        self.project.regions.append({"id": model.new_id("r"), "start": start, "end": end,
                                     "name": name})
        self.project.regions.sort(key=lambda r: r["start"])
        # Translators: undo name, then the region and its length.
        return self._done(_("Add region"), "%s, %s" % (name, beats_text(end - start)))

    def _need_region(self, rid):
        for r in self.project.regions:
            if r["id"] == rid or (rid is None and r["start"] <= self.cursor < r["end"]):
                return r
        # Translators: refusal.
        raise Cannot(_("There is no region here."))

    @speaks
    def delete_region(self, rid=None):
        r = self._need_region(rid)
        self.project.regions.remove(r)
        # Translators: the name of an undo step.
        return self._done(_("Delete region"), _("Deleted {name}").format(name=r["name"]))

    @speaks
    def select_region(self, rid=None):
        r = self._need_region(rid)
        self.time_selection = (r["start"], r["end"])
        self.place_cursor(r["start"])
        return "%s, %s" % (r["name"], beats_text(r["end"] - r["start"]))

    # ---- tempo, metre, maqam ----
    @staticmethod
    def _put_event(events, event):
        events[:] = [e for e in events if abs(e[0] - event[0]) > _TINY]
        events.append(event)
        events.sort(key=lambda e: e[0])

    @speaks
    def set_tempo(self, bpm, change=False):
        """The tempo here. With `change` a new tempo begins at the cursor,
        otherwise the one in force is altered."""
        bpm = round(float(bpm), 3)
        if not 10 <= bpm <= 600:
            # Translators: refusal.
            raise Cannot(_("The tempo must be between 10 and 600."))
        p = self.project
        audio = [(c, p.seconds(c.end) - p.seconds(c.pos)) for t in p.tracks for c in t.clips
                 if c.kind == "audio" and not c.loop]
        if change:
            self._put_event(p.tempo, [self.cursor, bpm])
        else:
            [e for e in p.tempo if e[0] <= self.cursor + _TINY][-1][1] = bpm
        for c, seconds in audio:
            # A recording lasts as long as it lasts, whatever the tempo.
            c.len = max(model.MIN_LEN, p.beats_after(c.pos, seconds))
            c.tidy()
        # Translators: undo name, then the tempo.
        text = _("Tempo {bpm}").format(bpm=number(bpm))
        if change and self.cursor > 0:
            # Translators: something begins at a place, like "Tempo 90 from bar 5, beat 1".
            text = _("{what} from {where}").format(what=text, where=self._where())
        return self._done(_("Tempo"), text, merge="tempo")

    def nudge_tempo(self, delta):
        return self.set_tempo(self.project.bpm_at(self.cursor) + delta)

    def tap_tempo(self):
        """Call on every tap; after three taps the tempo follows them."""
        now = time.monotonic()
        if self._taps and now - self._taps[-1] > 2.5:
            self._taps = []
        self._taps = (self._taps + [now])[-8:]
        if len(self._taps) < 3:
            return ""
        return self.set_tempo(round(60.0 * (len(self._taps) - 1)
                                    / (self._taps[-1] - self._taps[0]), 1))

    @speaks
    def set_meter(self, num, den):
        """From this bar on (whole metre changes happen at bar lines)."""
        if not 1 <= int(num) <= 64 or int(den) not in (1, 2, 4, 8, 16, 32):
            # Translators: refusal.
            raise Cannot(_("That is not a time signature."))
        bar, _beat = self.project.bar_beat(self.cursor)
        start = self.project.bar_start(bar)
        self._put_event(self.project.meter, [start, int(num), int(den)])
        # Translators: undo name, then the time signature.
        text = _("Metre {num} {den}").format(num=int(num), den=int(den))
        if start > 0:
            text = _("{what} from {where}").format(what=text, where=self._where(start))
        return self._done(_("Metre"), text)

    @speaks
    def set_maqam(self, name, tonic=None, change=False):
        """The maqam here; tonic in absolute cents, by default the maqam's own.
        Notes already written keep their tuning."""
        maqam = model.maqam_named(name)
        if maqam is None:
            # Translators: refusal.
            raise Cannot(_("There is no maqam called {name}.").format(name=name))
        if tonic is None:
            tonic = model.default_tonic(maqam)
        key = int((tonic + 50.0) // 100)
        event = [self.cursor if change else
                 [e for e in self.project.maqams if e[0] <= self.cursor + _TINY][-1][0],
                 maqam["n"], key, round(tonic - key * 100.0, 3)]
        self._put_event(self.project.maqams, event)
        text = self.maqam_text()
        if change and self.cursor > 0:
            text = _("{what} from {where}").format(what=text, where=self._where())
        # Translators: the name of an undo step.
        return self._done(_("Maqam"), text)

    def intonations(self):
        """[(key, name)] of the tunings to choose from."""
        maqamat = lib("maqamat")
        side = "ar" if maqamat._is_arabic() else "name"
        return [(k, maqamat.INTONATIONS[k][side]) for k in maqamat.INTONATION_ORDER]

    @speaks
    def set_intonation(self, key):
        """Whose quarter tones snapping, degrees and the maqam tools use.
        Notes already written keep their tuning."""
        self.project.intonation = key
        # Translators: undo name for choosing the school of tuning.
        return self._done(_("Intonation"), dict(self.intonations())[key])

    @speaks
    def delete_change(self, field):
        """Remove the tempo ("tempo"), metre ("meter") or maqam ("maqams")
        change in force here; the first one of the project stays."""
        events = getattr(self.project, field)
        found = [e for e in events if e[0] <= self.cursor + _TINY][-1]
        if found[0] <= 0:
            # Translators: refusal.
            raise Cannot(_("Nothing changes here."))
        events.remove(found)
        # Translators: a tempo, metre or maqam change was removed.
        return self._done(_("Remove change"), _("Change at {where} removed").format(
            where=self._where(found[0])))

    @speaks
    def set_a4(self, hz):
        hz = float(hz)
        if not 380 <= hz <= 500:
            # Translators: refusal.
            raise Cannot(_("Concert pitch must be between 380 and 500 hertz."))
        self.project.a4 = hz
        # Translators: undo name, then the frequency of A 4.
        return self._done(_("Concert pitch"), _("A is {hz} hertz").format(hz=number(hz)))
