# -*- coding: UTF-8 -*-
"""Keeps the engine playing what the project says, and keeps a fresh copy of
every plug-in's settings so that neither a crash nor an undo loses them.

All methods run on the studio's own thread (the GUI thread in the window).
Answers from the engine arrive on another thread and come through `post`, which
hands a function over. Nothing here waits.
"""

import math

from . import history as _history
from . import model
from .i18n import _, lib
from .plugins import resolved

LEVELS = ("vol", "pan", "width", "mute", "solo", "arm")
_TINY = 1e-6


# ---------------------------------------------------------------------------
# Project -> protocol
# ---------------------------------------------------------------------------

def midi_events(clip):
    """What a MIDI clip really plays: (notes, ccs) relative to the clip start,
    loops written out, cut to the clip's window."""
    take = clip.take
    notes, ccs = [], []
    begin, end = take.offset, take.offset + clip.len
    period = take.period or max([n.end for n in take.notes] or [0.0])
    looping = clip.loop and period > model.MIN_LEN
    first = int(math.floor(begin / period + _TINY)) if looping else 0
    last = int(math.ceil(end / period - _TINY)) if looping else 1
    for k in range(first, last):
        shift = k * period if looping else 0.0
        for n in take.notes:
            start, stop = n.p + shift, n.end + shift
            if looping:
                if n.p >= period - _TINY:
                    continue
                stop = min(stop, shift + period)
            # A note already sounding where the window opens starts there:
            # a held drone must survive a split.
            start, stop = max(start, begin), min(stop, end)
            if stop - start < min(model.MIN_LEN, n.len) - _TINY:
                continue
            notes.append({"p": model.clean(start - begin), "len": model.clean(stop - start),
                          "key": n.key, "cents": n.cents, "vel": n.vel})
        for p, cc, value in take.ccs:
            at = p + shift
            if begin - _TINY <= at < end - _TINY and not (looping and p >= period):
                ccs.append({"p": model.clean(max(0.0, at - begin)), "cc": cc, "value": value})
    notes.sort(key=lambda n: (n["p"], n["key"]))
    ccs.sort(key=lambda c: c["p"])
    return notes, ccs


def engine_clips(project, clip):
    """The clip as the engine's clips (several when an audio file loops)."""
    take = clip.take
    if take.kind == "midi":
        notes, ccs = midi_events(clip)
        return [{"id": clip.id, "kind": "midi", "pos": clip.pos, "len": clip.len,
                 "offset": 0.0, "loop": False, "mute": clip.mute,
                 "transpose": take.transpose, "gain": clip.gain,
                 "notes": notes, "ccs": ccs}]
    if not take.file:
        return []
    parts, pos, offset = [], clip.pos, take.offset
    total = take.seconds
    if clip.loop and total > 0.01:
        offset %= total
    while pos < clip.end - _TINY:
        length = clip.end - pos
        if clip.loop and total > 0.01:
            length = min(length, project.beats_after(pos, (total - offset) / take.speed))
        length = max(length, model.MIN_LEN)
        parts.append({"id": clip.id if not parts else "%s#%d" % (clip.id, len(parts)),
                      "kind": "audio", "file": take.file, "pos": model.clean(pos),
                      "len": model.clean(length), "offset": offset, "gain": clip.gain,
                      "fadeIn": 0.0, "fadeOut": 0.0, "reverse": take.reverse,
                      "rate": take.rate, "stretch": take.stretch,
                      "pitch": take.pitch, "loop": False, "mute": clip.mute})
        pos += length
        offset = 0.0
    if parts:
        parts[0]["fadeIn"] = min(clip.fade_in, parts[0]["len"])
        parts[-1]["fadeOut"] = min(clip.fade_out, parts[-1]["len"])
    return parts


def engine_track(project, t):
    return {"id": t.id, "name": t.name, "kind": t.kind, "vol": t.vol, "pan": t.pan,
            "width": t.width, "mute": t.mute, "solo": t.solo, "arm": t.arm,
            "monitor": t.monitor, "input": t.input, "output": t.output,
            "sends": t.sends,
            "clips": [part for c in t.clips for part in engine_clips(project, c)],
            "automation": [{"target": lane["target"],
                            "points": sorted(lane["points"], key=lambda p: p[0])}
                           for lane in t.automation if lane["points"]]}


def engine_project(project):
    return {"tempo": [{"beat": b, "bpm": v} for b, v in project.tempo],
            "meter": [{"beat": b, "num": n, "den": d} for b, n, d in project.meter],
            "loop": project.loop, "metronome": project.metronome, "a4": project.a4}


def destinations_first(tracks):
    """The engine drops a route to a track it has not met, so send the targets
    of routes before the tracks that use them."""
    wanted = {t.id: t for t in tracks}
    ordered, seen = [], set()

    def visit(t):
        if t.id in seen:
            return
        seen.add(t.id)
        for tid in [t.output] + [s["to"] for s in t.sends]:
            if tid in wanted:
                visit(wanted[tid])
        ordered.append(t)
    for t in tracks:
        visit(t)
    return ordered


# ---------------------------------------------------------------------------

class Sync(object):
    """notice(text) speaks problems; post(fn) runs fn on the studio's thread."""

    def __init__(self, link, project, post=None, notice=None):
        self.link = link
        self.project = project
        self.post = post or (lambda fn: fn())
        self.notice = notice or (lambda text: None)
        self.info = {}              # fx id -> what the engine said about it
        self.failed = {}            # fx id -> why it is not running
        self.live = {}              # fx id -> (state, {param id: value} set since)
        self.editors = set()        # plug-ins whose own window is open
        self._stale = set()         # plug-ins to ask for their state again
        self._loaded = {}           # track id -> [fx ids in the engine, in order]
        # (fx id, "state" or "params") the engine already has: it told us.
        self.echo = set()
        self.preparing = {}         # track id -> clips not yet worked out
        self._told_preparing = False
        self.after = lambda seconds, fn: None
        self.missed = False         # edits the engine refused while rendering
        self._generation = 0
        self._closed = False
        self.device = {}            # parameters for device.open
        self.on_device = None
        self.on_failed = None       # fn(Fx) when it could not be loaded
        self.on_loaded = None       # fn(Fx, info) when a plug-in is running
        self._heard = self._event
        link.add_listener(self._heard)
        link.set_restore(lambda _link: self.post(self.push))

    def close(self):
        self._closed = True
        self.link.remove_listener(self._heard)
        self.link.set_restore(None)

    def ask(self, method, params, done=None):
        """A request whose failure is spoken unless `done` takes care of it.
        Answers about a project that has been replaced are dropped."""
        generation = self._generation

        def answered(ok, result):
            def handle():
                if self._closed or generation != self._generation:
                    return
                if not ok and result.code == "rendering":
                    # The engine changes nothing while it renders. What it
                    # missed is made up for in rendered().
                    self.missed = True
                    if method not in ("transport.play", "transport.record"):
                        return
                if done is not None:
                    done(ok, result)
                elif not ok and result.code not in ("engine_died", "not_running"):
                    self.notice(str(result))
            self.post(handle)
        self.link.request(method, params, answered)

    def rendered(self):
        """Rendering ended: give the engine the edits made meanwhile."""
        if self.missed:
            self.push()

    # ---- the whole project ----
    def open_device(self, done=None):
        def opened(ok, result):
            if self.on_device:
                self.on_device(ok, result)
            if done:
                done(ok, result)
            elif not ok and result.code not in ("engine_died", "not_running"):
                self._explain(result)
        self.ask("device.open", self.device, opened)

    def _explain(self, error):
        """The driver's own words say little when there is simply no device."""
        def listed(ok, result):
            if ok and not any(t.get("outputs") for t in result.get("types", ())
                              if t.get("type") != "null"):
                # Translators: the computer has no sound card that works.
                self.notice(_("No sound device was found. You can edit and render, but you will "
                              "hear nothing until one is connected."))
            else:
                self.notice(str(error))
        self.ask("device.list", {}, listed)

    def push(self):
        """Send everything: a new project, or an engine that just started."""
        if self._closed or not self.link.ready:
            return
        self._generation += 1
        self.missed = False
        self.info, self.failed, self._loaded = {}, {}, {}
        self.preparing = {}
        self.editors.clear()
        self.ask("project.reset", {})
        self.open_device()
        self.ask("project.set", engine_project(self.project))
        for t in destinations_first(self.project.all_tracks()):
            self._put(t)
        self._order()
        for t in self.project.all_tracks():
            self._sync_fx(t)

    def replace_project(self, project):
        self.project = project
        self.live = {}
        self._stale = set()
        self.push()

    def _put(self, t):
        def done(ok, result):
            if not ok:
                self.notice(str(result))
            else:
                for warning in result.get("warnings") or ():
                    self.notice(lib("sayreasons").reason(warning))
                self._prepare(t.id, result.get("preparing") or ())
        self.ask("track.put", engine_track(self.project, t), done)

    def _prepare(self, tid, clips):
        """The engine is working out stretched clips, which are silent until then.
        Most take a moment, so only a longer wait is worth words."""
        self.preparing.pop(tid, None)
        if clips:
            self.preparing[tid] = set(clips)
            self.after(1.0, self._still_preparing)
        else:
            self._prepared()

    def _still_preparing(self):
        if self.preparing and not self._told_preparing and not self._closed:
            self._told_preparing = True
            # Translators: stretched or shifted recordings are being worked out;
            # they are silent until "Ready" is said.
            self.notice(_("Preparing the sound"))

    def _prepared(self):
        if self._told_preparing and not self.preparing:
            self._told_preparing = False
            # Translators: stretched or shifted recordings can be heard now.
            self.notice(_("Ready"))

    def _clip_over(self, data, failed):
        clips = self.preparing.get(data.get("track"))
        if clips is None or data.get("clip") not in clips:
            return                  # it was changed again meanwhile, or is gone
        clips.discard(data["clip"])
        if not clips:
            del self.preparing[data["track"]]
        if failed:
            _t, c = self.project.find_clip(str(data["clip"]).split("#")[0])
            # Translators: a recording could not be stretched or shifted; reason
            # comes from the engine.
            self.notice(_("{name} cannot be stretched: {reason}").format(
                name=(c.name or c.take.name) if c else "", reason=lib("sayreasons").reason(data.get("e", ""))))
        self._prepared()

    def _order(self):
        self.ask("track.order", {"ids": [t.id for t in self.project.tracks]})

    # ---- changes ----
    def apply(self, changes):
        """changes: what history.py reports after a commit, undo or redo."""
        self._note_states(changes)
        echo, self.echo = self.echo, set()
        if not self.link.ready:
            return
        level, put, removed, fx_tracks = {}, set(), [], set()
        whole = order = False
        for key, (old, new) in changes.items():
            if key[0] == "p":
                if key[1] in ("tempo", "meter", "loop", "metronome", "a4"):
                    whole = True
                if key[1] == "tempo":
                    # Looping audio lasts a different number of beats now.
                    put.update(t.id for t in self.project.tracks
                               if any(c.kind == "audio" and c.loop for c in t.clips))
                order = order or key[1] == "order"
            elif key[0] == "t":
                if key[2] == "kind" and new is _history.ABSENT:
                    removed.append(key[1])
                elif key[2] == "fxorder":
                    fx_tracks.add(key[1])
                elif key[2] in LEVELS and old is not _history.ABSENT:
                    level.setdefault(key[1], {})[key[2]] = new
                elif key[2] != "frozen":
                    put.add(key[1])
            elif key[0] == "c":
                put.add(key[1])
            elif key[0] == "f":
                fx_tracks.add(key[1])
        if whole:
            self.ask("project.set", engine_project(self.project))
        for t in destinations_first([t for t in self.project.all_tracks() if t.id in put]):
            self._put(t)
        for tid, values in level.items():
            if tid not in put and self.project.track(tid) is not None:
                self.ask("track.level", dict(values, id=tid))
        for tid in removed:
            self.ask("track.remove", {"id": tid})
            self.preparing.pop(tid, None)
            for fid in self._loaded.pop(tid, ()):
                self._forget(fid)
        if order:
            self._order()
        # Every removal before any addition: a plug-in dragged to another
        # track keeps its id, and the engine allows an id only once.
        tracks = [t for t in map(self.project.track, fx_tracks) if t is not None]
        for t in tracks:
            self._drop_fx(t)
        for t in tracks:
            self._sync_fx(t, changes, echo)

    def _forget(self, fid):
        self.info.pop(fid, None)
        self.failed.pop(fid, None)
        self._stale.discard(fid)
        self.editors.discard(fid)

    def _note_states(self, changes):
        """The project's own state or values changed: they are now the truth."""
        for key, (old, new) in changes.items():
            if key[0] != "f" or key[3] not in ("state", "params") or new is _history.ABSENT:
                continue
            _t, f = self.project.find_fx(key[2])
            if f is None:
                continue
            if key[3] == "state" or f.id not in self.live:
                self.live[f.id] = (f.state, dict(f.params))
            elif ("f", key[1], key[2], "state") not in changes:
                state, params = self.live[f.id]
                # Only what this change touched: the rest may have been moved
                # in the plug-in's own window since.
                old = {} if old is _history.ABSENT else old
                if set(old) - set(new):
                    self.live[f.id] = (f.state, dict(f.params))
                    continue
                params.update({k: v for k, v in new.items() if old.get(k) != v})

    # ---- plug-ins ----
    def _ask_fx(self, method, fid, **params):
        """A request about one plug-in. If it never loaded, that was said
        already, and there is no use in complaining about every further step."""
        known = fid in self.failed

        def done(ok, result):
            if not ok and not known and fid not in self.failed and result.code not in (
                    "engine_died", "not_running"):
                self.notice(str(result))
        self.ask(method, dict(params, fx=fid), done)

    def _place(self, t, index):
        """Where a plug-in stands in the engine, which holds only those that
        loaded."""
        return len([f for f in t.fx[:index] if f.id not in self.failed])

    def _drop_fx(self, t):
        have = self._loaded.setdefault(t.id, [])
        want = [f.id for f in t.fx]
        for fid in [x for x in have if x not in want]:
            self._ask_fx("fx.remove", fid)
            have.remove(fid)
            self._forget(fid)

    def _sync_fx(self, t, changes=None, echo=()):
        changes = changes or {}
        have = self._loaded.setdefault(t.id, [])
        for index, f in enumerate(t.fx):
            if f.id not in have:
                self._add(t, index, f)
                have.insert(index, f.id)
                continue
            if have.index(f.id) != index:
                self._ask_fx("fx.move", f.id, index=self._place(t, index))
                have.remove(f.id)
                have.insert(index, f.id)
            if ("f", t.id, f.id, "bypass") in changes:
                self._ask_fx("fx.bypass", f.id, on=f.bypass)
            if ("f", t.id, f.id, "tuning") in changes:
                self.tune(f)
            state_changed = ("f", t.id, f.id, "state") in changes \
                and (f.id, "state") not in echo
            if state_changed and f.state:
                self._ask_fx("fx.state", f.id, data=f.state)
            params = changes.get(("f", t.id, f.id, "params"))
            if (f.id, "params") in echo:
                params = None
                self._stale.add(f.id)
            elif params and params[0] is not _history.ABSENT \
                    and set(params[0]) - set(params[1]):
                # A value set by hand is no longer set: only the state knows
                # what it was, so start again from there.
                state_changed = True
            if params or state_changed:
                before = {} if state_changed or not params else params[0]
                for pid, value in f.params.items():
                    if before.get(pid) != value:
                        self._ask_fx("fx.param", f.id, param=pid, value=value)
                self._stale.add(f.id)

    def _add(self, t, index, f):
        state, params = self.live.get(f.id, (f.state, f.params))
        request = {"track": t.id, "index": self._place(t, index), "fx": f.id, "desc": resolved(f.desc),
                   "isolated": f.isolated and f.desc.get("format") != "builtin"}
        if state:
            request["state"] = state

        def added(ok, result):
            if ok:
                self.info[f.id] = result
                self.failed.pop(f.id, None)
                if self.on_loaded:
                    self.on_loaded(f, result)
            else:
                self.failed[f.id] = str(result)
                if self.on_failed:
                    self.on_failed(f)
                if result.code not in ("engine_died", "not_running"):
                    # Translators: a plug-in did not load; reason is a sentence.
                    self.notice(_("{name} could not be loaded. {reason}").format(
                        name=f.name, reason=result))
        self.ask("fx.add", request, added)
        # If the plug-in did not load, these fail too; once is enough to say so.
        for pid, value in params.items():
            self.ask("fx.param", {"fx": f.id, "param": pid, "value": value}, _ignore)
        if f.bypass:
            self.ask("fx.bypass", {"fx": f.id, "on": True}, _ignore)
        if f.tuning != "auto":
            self.tune(f)
        self.live[f.id] = (state, dict(params))
        if not state or params:
            self._stale.add(f.id)

    def tune(self, f):
        """Choose how quarter tones reach the plug-in."""
        def done(ok, result):
            if ok and f.id in self.info:
                self.info[f.id].update(result)
            elif not ok and f.id not in self.failed:
                self.notice(str(result))
        self.ask("fx.tuning", {"fx": f.id, "route": f.tuning}, done)

    def reload_fx(self, fid):
        """Start a plug-in again after it crashed, with its last settings."""
        t, f = self.project.find_fx(fid)
        if f is None:
            return
        self.ask("fx.remove", {"fx": fid}, _ignore)
        self._add(t, t.fx.index(f), f)

    def _event(self, name, data):
        if name in ("clip.ready", "clip.failed"):
            self.post(lambda: self._clip_over(data, name == "clip.failed"))
        if name == "fx.changed":
            self.post(lambda: self.touched(data.get("fx"), data.get("param"),
                                           data.get("value")))

    def touched(self, fid, pid, value):
        """A parameter moved, by us or in the plug-in's own window."""
        if fid not in self.live or pid is None or value is None:
            return
        self.live[fid][1][str(pid)] = float(value)
        self._stale.add(fid)

    def stale(self, fid):
        """The plug-in says its settings changed in a way it cannot name."""
        if fid in self.live:
            self._stale.add(fid)

    def refresh(self, done=None, only=None):
        """Fetch the settings of plug-ins that may have changed, then done().
        Plug-ins with an open window always count: not all of them report."""
        wanted = [fid for fid in (self._stale | self.editors)
                  if fid in self.info and (only is None or fid in only)]
        left = [len(wanted)]
        if not wanted or not self.link.ready:
            if done:
                done()
            return

        def fetch(fid):
            before = dict(self.live.get(fid, ("", {}))[1])
            self._stale.discard(fid)

            def answered(ok, result):
                def handle():
                    if ok and fid in self.live and result.get("data"):
                        # Values set after the question are not in the answer.
                        later = {k: v for k, v in self.live[fid][1].items()
                                 if before.get(k) != v}
                        self.live[fid] = (result["data"], later)
                    elif not ok:
                        self._stale.add(fid)
                    left[0] -= 1
                    if left[0] == 0 and done:
                        done()
                self.post(handle)
            # Not through ask: a save must finish even if the engine dies now.
            self.link.request("fx.state", {"fx": fid}, answered)
        for fid in wanted:
            fetch(fid)

    def states(self):
        """For projectfile.save: the freshest settings known."""
        return {fid: value for fid, value in self.live.items() if value[0] or value[1]}

    def absorb(self, plugins):
        """Write the freshest settings into these Fx objects, so that copies,
        chains and undo carry them. The caller amends the history."""
        for f in plugins:
            if f.id in self.live:
                state, params = self.live[f.id]
                f.state, f.params = state, dict(params)


def _ignore(ok, result):
    pass
