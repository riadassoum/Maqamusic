# -*- coding: UTF-8 -*-
"""Studio actions on tracks, buses, routing and the mixer."""

import os
import time

from . import model
from .base import Actions, Cannot, speaks
from .i18n import _, lib
from .model import count_text, db_text, pan_text


def tracks_text(n):
    # Translators: a number of tracks.
    return count_text(n, _("1 track"), _("{n} tracks"))


class TrackActions(Actions):

    # ---- describing ----
    def track_text(self, t=None, full=False):
        """Number, what is out of the ordinary, name, contents. The ordinary
        (not muted, not armed, centred, 0 dB) is left out unless `full`."""
        t = t or self._track()
        parts = []
        if t.kind != "master":
            parts.append(str(self.project.index(t.id) + 1))
        if t.arm:
            # Translators: a track ready to record.
            parts.append(_("armed"))
        if t.mute:
            # Translators: a silenced track, item or automation value.
            parts.append(_("muted"))
        if t.solo:
            # Translators: a track heard alone.
            parts.append(_("solo"))
        if t.frozen:
            # Translators: a track replaced by its own recording to spare the processor.
            parts.append(_("frozen"))
        if t.id in self.marked:
            # Translators: a track marked to be handled together with others.
            parts.append(_("marked"))
        # Translators: names a bus in the track list.
        parts.append(_("bus {name}").format(name=t.name) if t.kind == "bus" else t.name)
        out = self.project.track(t.output)
        if out is not None and t.kind != "master" and (full or t.output != model.MASTER):
            # Translators: which bus a track's sound goes through.
            parts.append(_("through {name}").format(name=out.name))
        if t.kind == "track":
            # Translators: how many items a track holds.
            parts.append(count_text(len(t.clips), _("1 item"), _("{n} items"))
                         if t.clips else _("empty"))
        if full or abs(t.vol) > 0.05:
            parts.append(db_text(t.vol))
        if full or abs(t.pan) >= 0.005:
            parts.append(pan_text(t.pan))
        broken = [f for f in t.fx if f.id in self.sync.failed]
        if broken:
            # Translators: a plug-in of this track is not running.
            parts.append(_("{name} is not running").format(name=broken[0].name))
        if full:
            parts.extend(self.fx_text(f) for f in t.fx if f not in broken)
            parts.extend(self._send_text(s) for s in t.sends)
            if t.kind == "track":
                parts.append(self._input_text(t))
        return ", ".join(parts)

    def _send_text(self, s):
        to = self.project.track(s["to"])
        # Translators: a send from a track to a bus.
        text = _("send to {name} at {level}").format(
            name=to.name if to else "?", level=db_text(s["level"]))
        if s.get("pre"):
            # Translators: a send taken before the track's own volume.
            text += " " + _("before the fader")
        if s.get("sidechain"):
            # Translators: a send that only steers a compressor or gate.
            text += " " + _("as a side chain")
        return text

    @staticmethod
    def _input_text(t):
        if t.input["kind"] == "midi":
            # Translators: what an armed track records.
            return _("records the keyboard")
        channel = t.input.get("channel", 0)
        if not channel:
            # Translators: what an armed track records.
            return _("records the stereo input")
        # Translators: what an armed track records.
        return _("records input {channel}").format(channel=channel)

    @speaks
    def overview(self, field):
        """Which tracks are muted, solo or armed, in one sentence."""
        found = [t.name for t in self.project.all_tracks() if getattr(t, field)]
        # Translators: the state of the tracks named after it.
        word = {"mute": _("Muted"), "solo": _("Solo"), "arm": _("Armed")}[field]
        # Translators: no track is in the state asked about.
        return "%s: %s" % (word, ", ".join(found) if found else _("none"))

    # ---- choosing ----
    @speaks
    def select_track(self, tid):
        self.track_id = self._track(tid).id
        self._track_changed()
        return self.track_text()

    @speaks
    def step_track(self, delta):
        tracks = self.project.all_tracks()
        ids = [t.id for t in tracks]
        now = ids.index(self.track_id) if self.track_id in ids else 0
        self.track_id = ids[max(0, min(len(ids) - 1, now + delta))]
        self._track_changed()
        return self.track_text()

    @speaks
    def toggle_marked(self):
        t = self._track()
        if t.kind == "master":
            # Translators: refusal.
            raise Cannot(_("The master cannot be marked."))
        self.marked ^= {t.id}
        # Translators: a track was marked or unmarked for a common action.
        return _("Marked {name}").format(name=t.name) if t.id in self.marked else \
            _("Unmarked {name}").format(name=t.name)

    # ---- making and removing ----
    def _unique_name(self, name):
        taken = {t.name.lower() for t in self.project.tracks}
        if name.lower() not in taken:
            return name
        n = 2
        while "%s %d" % (name.lower(), n) in taken:
            n += 1
        return "%s %d" % (name, n)

    def _named(self, internal, kind="track"):
        """A new track with a name of Maqamusic's own, like "Oud". The internal
        name is kept with it, so that the project says it in whatever language
        it is opened; a track the user renames keeps what was typed."""
        return model.Track(self._unique_name(lib("saynames").say(internal)), kind, internal)

    def _insert_track(self, t, after=None):
        index = self.project.index(after or self.track_id)
        self.project.tracks.insert(index + 1 if index >= 0 else len(self.project.tracks), t)
        self.track_id = t.id
        self._track_changed()

    @speaks
    def add_track(self, name="", desc=None, preset=""):
        """A new track after the current one, with an instrument if given."""
        name = name or (not preset and (desc or {}).get("name")) or ""
        # Translators: the name of a new track; a number is added when needed.
        t = model.Track(self._unique_name(name)) if name else self._named(preset or "Track")
        if desc:
            f = model.Fx(desc)
            f.preset = preset
            t.fx.append(f)
        self._insert_track(t)
        # Translators: a track was added.
        return self._done(_("Add track"), _("Added track {name}").format(name=t.name))

    @speaks
    def add_bus(self, name=""):
        # Translators: the name of a new bus.
        t = self._named("Bus", "bus") if name in ("", _("Bus")) else model.Track(
            self._unique_name(name), "bus")
        self._insert_track(t)
        # Translators: a bus was added.
        return self._done(_("Add bus"), _("Added bus {name}").format(name=t.name))

    @speaks
    def make_folder(self, name=""):
        """The marked tracks, or the current one, play through a new bus."""
        members = [x for x in self.project.tracks if x.id in self.marked] or \
            [x for x in self.project.tracks if x.id == self.track_id]
        if not members:
            # Translators: refusal.
            raise Cannot(_("Mark the tracks to put in the folder first."))
        # Translators: the name of a new folder of tracks.
        t = self._named("Folder", "bus") if name in ("", _("Folder")) else model.Track(
            self._unique_name(name), "bus")
        outputs = {x.output for x in members}
        if len(outputs) == 1:
            t.output = outputs.pop()
        self.project.tracks.insert(self.project.index(members[0].id), t)
        for x in members:
            x.output = t.id
        self.track_id = t.id
        self.marked = set()
        # Translators: tracks were grouped; {tracks} is like "3 tracks".
        return self._done(_("Make folder"), _("Folder {name} holds {tracks}").format(
            name=t.name, tracks=tracks_text(len(members))))

    @speaks
    def delete_track(self):
        t = self._track()
        if t.kind == "master":
            # Translators: refusal.
            raise Cannot(_("The master cannot be deleted."))
        self._keep_states(t.fx)
        index = self.project.index(t.id)
        self.project.tracks.remove(t)
        for x in self.project.all_tracks():
            # Whatever played through a deleted bus goes where the bus went.
            if x.output == t.id:
                x.output = t.output
            x.sends = [s for s in x.sends if s["to"] != t.id]
            x.automation = [a for a in x.automation if a["target"] != "send:" + t.id]
        rest = self.project.tracks
        self.track_id = rest[min(index, len(rest) - 1)].id if rest else model.MASTER
        self._track_changed()
        # Translators: a track was deleted; {now} describes the track selected now.
        return self._done(_("Delete track"), _("Deleted {name}. Now {now}").format(
            name=t.name, now=self.track_text()))

    @speaks
    def duplicate_track(self):
        t = self._track()
        if t.kind == "master":
            # Translators: refusal.
            raise Cannot(_("The master cannot be duplicated."))
        self._keep_states(t.fx)
        new = self.copy_track(t.data())
        new.name = self._unique_name(t.name)
        self._insert_track(new, t.id)
        # Translators: a track was copied.
        return self._done(_("Duplicate track"), _("Duplicated as {name}").format(name=new.name))

    @staticmethod
    def copy_track(data):
        """A track from plain data, with new ids throughout."""
        t = model.Track.load(data)
        if t.kind != "master":
            t.id = model.new_id("t")
        t.clips = [c.copy() for c in t.clips]
        renamed, copies = {}, []
        for f in t.fx:
            c = f.copy()
            renamed[f.id] = c.id
            copies.append(c)
        t.fx = copies
        for lane in t.automation:
            parts = lane["target"].split(":", 2)
            if parts[0] == "fx" and parts[1] in renamed:
                parts[1] = renamed[parts[1]]
                lane["target"] = ":".join(parts)
        t.sort()
        return t

    @speaks
    def rename_track(self, name):
        t = self._track()
        name = name.strip()
        if not name:
            # Translators: refusal.
            raise Cannot(_("The name is empty."))
        t.name, t.made = name, ""
        # Translators: something was renamed.
        return self._done(_("Rename track"), _("Renamed to {name}").format(name=name))

    @speaks
    def move_track(self, delta):
        t = self._track()
        index = self.project.index(t.id)
        new = index + delta
        if index < 0 or not 0 <= new < len(self.project.tracks):
            # Translators: refusal: the track is already first or last.
            raise Cannot(_("It cannot move further."))
        self.project.tracks.insert(new, self.project.tracks.pop(index))
        other = self.project.tracks[new - 1 if delta > 0 else new + 1]
        if delta > 0:
            # Translators: a track was moved down the list.
            text = _("After {other}").format(other=other.name)
        else:
            # Translators: a track was moved up the list.
            text = _("Before {other}").format(other=other.name)
        # Translators: the name of an undo step.
        return self._done(_("Move track"), text)

    # ---- mixer ----
    @speaks
    def set_volume(self, db, tid=None):
        t = self._track(tid)
        t.vol = round(max(model.SILENCE, min(model.MAX_VOL, float(db))), 2)
        self._ride(t, "vol", t.vol)
        # Translators: the name of an undo step.
        return self._done(_("Volume"), db_text(t.vol) + self._lane_note(t, "vol"),
                          merge=("vol", t.id))

    def nudge_volume(self, delta, tid=None):
        t = self.project.track(tid or self.track_id)
        now = t.vol if t else 0.0
        if delta > 0:
            now = max(now, -61.0)       # the way up from silence would be long
        elif now + delta < -60.0:
            return self.set_volume(model.SILENCE, tid)
        return self.set_volume(now + delta, tid)

    @speaks
    def set_pan(self, pan, tid=None):
        t = self._track(tid)
        t.pan = round(max(-1.0, min(1.0, float(pan))), 3)
        self._ride(t, "pan", t.pan)
        # Translators: the name of an undo step.
        return self._done(_("Pan"), pan_text(t.pan) + self._lane_note(t, "pan"),
                          merge=("pan", t.id))

    def nudge_pan(self, delta, tid=None):
        t = self.project.track(tid or self.track_id)
        return self.set_pan((t.pan if t else 0.0) + delta, tid)

    def _lane_note(self, t, target):
        lane = t.lane(target)
        if lane and lane["points"] and self.automation_mode == "read":
            # Translators: added when a fader is moved that automation controls.
            return ", " + _("but automation is in control")
        return ""

    @speaks
    def set_width(self, width):
        t = self._track()
        t.width = round(max(0.0, min(2.0, float(width))), 2)
        # Translators: the stereo width of a track, in percent.
        return self._done(_("Stereo width"), _("Width {percent} percent").format(
            percent=int(round(t.width * 100))), merge=("width", t.id))

    def _toggle(self, field, tid, name, on, off):
        """The key acts on the marked tracks when the current one is among
        them; they all take the state the current one gets."""
        t = self._track(tid)
        value = not getattr(t, field)
        group = [t]
        if tid is None and t.id in self.marked and len(self.marked) > 1:
            group = [x for x in self.project.tracks if x.id in self.marked]
        for x in group:
            if field != "arm" or (x.kind == "track" and not x.frozen):
                setattr(x, field, value)
        text = on if value else off
        if len(group) > 1:
            text = "%s, %s" % (tracks_text(len(group)), text)
        elif tid is not None:
            text = "%s, %s" % (t.name, text)
        return self._done(name, text)

    @speaks
    def toggle_mute(self, tid=None):
        # Translators: undo name, then the two states.
        return self._toggle("mute", tid, _("Mute"), _("muted"), _("unmuted"))

    @speaks
    def toggle_solo(self, tid=None):
        # Translators: undo name, then the two states.
        return self._toggle("solo", tid, _("Solo"), _("solo"), _("solo off"))

    @speaks
    def toggle_arm(self, tid=None):
        self._thawed(tid)
        # Translators: undo name, then the two states.
        return self._toggle("arm", tid, _("Arm for recording"), _("armed"), _("disarmed"))

    @speaks
    def toggle_monitor(self, tid=None):
        self._plain_track(tid)
        # Translators: hearing the input while recording, or not.
        return self._toggle("monitor", tid, _("Monitoring"), _("monitoring on"),
                            _("monitoring off"))

    @speaks
    def clear_solo_mute(self):
        for t in self.project.all_tracks():
            t.solo = t.mute = False
        # Translators: every solo and mute was switched off.
        return self._done(_("Clear solo and mute"), _("Nothing is solo or muted"))

    # ---- routing ----
    def destinations(self, t):
        """Where this track could play into without running in a circle."""
        return [self.project.master] + [
            b for b in self.project.buses()
            if b.id != t.id and not self.project.feeds(b.id, t.id)]

    def _destination(self, t, to):
        target = self.project.track(to)
        if t.kind == "master" or target is None or target not in self.destinations(t):
            # Translators: refusal.
            raise Cannot(_("That would send the sound round in a circle."))
        return target

    @speaks
    def set_output(self, to):
        t = self._track()
        target = self._destination(t, to)
        t.output = to
        # Translators: a track now plays through a bus or the master.
        return self._done(_("Track output"), _("{name} plays through {to}").format(
            name=t.name, to=target.name))

    @speaks
    def set_send(self, to, level=-12.0, pre=False, sidechain=False):
        """Create a send, or change the one there is."""
        t = self._track()
        if self._destination(t, to).kind != "bus" and not sidechain:
            # Translators: refusal.
            raise Cannot(_("A send needs a bus to go to."))
        send = {"to": to, "level": round(max(model.SILENCE, min(model.MAX_VOL, float(level))), 2),
                "pre": bool(pre), "sidechain": bool(sidechain)}
        if to in [s["to"] for s in t.sends]:
            t.sends = [send if s["to"] == to else s for s in t.sends]
        else:
            t.sends.append(send)
        # Translators: the name of an undo step.
        return self._done(_("Send"), self._send_text(send), merge=("send", t.id, to))

    @speaks
    def remove_send(self, to):
        t = self._track()
        if to not in [s["to"] for s in t.sends]:
            # Translators: refusal.
            raise Cannot(_("There is no such send."))
        t.sends = [s for s in t.sends if s["to"] != to]
        t.automation = [a for a in t.automation if a["target"] != "send:" + to]
        # Translators: a send was removed.
        return self._done(_("Remove send"), _("Send removed"))

    @speaks
    def set_input(self, kind, channel=0):
        t = self._thawed()
        t.input = {"kind": kind, "channel": int(channel)}
        # An open microphone near speakers howls, so audio starts unmonitored.
        t.monitor = kind == "midi"
        # Translators: the name of an undo step.
        return self._done(_("Track input"), "%s %s" % (t.name, self._input_text(t)))

    # ---- freezing ----
    @speaks
    def freeze_track(self):
        """Play a recording of the track instead of its plug-ins."""
        t = self._thawed()
        if not t.clips:
            # Translators: refusal.
            raise Cannot(_("There is nothing on {name} to freeze.").format(name=t.name))
        if not t.fx:
            # Translators: refusal.
            raise Cannot(_("{name} has no plug-ins, so freezing it gains nothing.").format(
                name=t.name))
        start, end = t.clips[0].pos, max(c.end for c in t.clips)
        safe = "".join(c if c.isalnum() else "_" for c in t.name)
        path = os.path.join(self.media_folder(), "freeze_%s_%d.wav" % (safe, time.time() * 1000))
        tid, serial = t.id, self.history.serial

        def finished(ok, result):
            t = self.project.track(tid)
            made = [f["file"] for f in result["files"] if f.get("track") == tid] if ok else []
            if not made:
                # Translators: spoken when freezing failed; reason is a sentence.
                self.say(_("Freezing failed. {reason}").format(reason="" if ok else result))
            elif t is None or t.frozen or self.history.serial != serial:
                # Translators: spoken when the project changed during freezing.
                self.say(_("The project changed meanwhile, so nothing was frozen."))
            else:
                self.sync.refresh(lambda: self._freeze(tid, start, made[0], result["seconds"]),
                                  only=[f.id for f in t.fx])
        self.render_job({"file": path, "from": start, "to": end, "format": "wav32f",
                         "stems": [tid], "mix": False, "prefader": True}, finished)
        # Translators: a track is being turned into audio; this takes a while.
        return _("Freezing {name}").format(name=t.name)

    def _freeze(self, tid, start, path, seconds):
        t = self.project.track(tid)
        if t is None or t.frozen:
            return
        self._keep_states(t.fx)
        t.frozen = {"clips": [c.data() for c in t.clips], "fx": [f.data() for f in t.fx],
                    "automation": [a for a in t.automation if a["target"].startswith("fx:")]}
        take = model.Take("audio", t.name)
        take.file, take.seconds = path, seconds
        t.clips = [model.Clip(take, start, self.project.beats_after(start, seconds), t.name,
                              t.made)]
        t.automation = [a for a in t.automation if not a["target"].startswith("fx:")]
        t.fx = []
        t.arm = False
        # Translators: a track was replaced by its recording.
        self.say(self._done(_("Freeze track"), _("{name} is frozen").format(name=t.name)))

    @speaks
    def unfreeze_track(self):
        t = self._plain_track()
        if not t.frozen:
            # Translators: refusal.
            raise Cannot(_("{name} is not frozen.").format(name=t.name))
        kept, t.frozen = t.frozen, None
        t.clips = [model.Clip.load(c) for c in kept["clips"]]
        t.fx = [model.Fx.load(f) for f in kept["fx"]]
        t.automation = t.automation + list(kept.get("automation", ()))
        t.sort()
        # Translators: a frozen track is live again.
        return self._done(_("Unfreeze track"), _("{name} is live again").format(name=t.name))
