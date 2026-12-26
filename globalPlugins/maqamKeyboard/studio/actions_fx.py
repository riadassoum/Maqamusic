# -*- coding: UTF-8 -*-
"""Studio actions on plug-ins and on automation.

Plug-ins live in the engine, so much here ends later than it begins: the
action returns at once (perhaps with "Loading ...") and what comes of it is
spoken through self.say.
"""

import copy

from . import model, plugins
from .base import Actions, Cannot, speaks
from .i18n import _, lib
from .model import clean, count_text, db_text, number, pan_text

_TINY = 1e-6
_GAP = 1.0 / 128        # between two automation points that make a jump


class FxActions(Actions):

    # ---- describing ----
    def fx_text(self, f):
        parts = [f.name]
        if f.bypass:
            # Translators: a plug-in that is switched off.
            parts.append(_("bypassed"))
        if f.id in self.sync.failed:
            # Translators: a plug-in did not load or crashed.
            parts.append(_("not running"))
        if f.preset:
            # Translators: which preset a plug-in is on.
            parts.append(_("preset {name}").format(name=self.preset_text(f.id, f.preset)))
        return ", ".join(parts)

    def _fx(self, fid):
        t, f = self.project.find_fx(fid)
        if f is None:
            # Translators: refusal.
            raise Cannot(_("That plug-in is gone."))
        return t, f

    def _running(self, fid):
        t, f = self._fx(fid)
        self._need_engine()
        if fid not in self.sync.info:
            # Translators: refusal.
            raise Cannot(_("{name} is not running.").format(name=f.name))
        return t, f

    def fx_details(self, fid):
        """Everything worth knowing about a loaded plug-in."""
        _t, f = self.project.find_fx(fid)
        info = self.sync.info.get(fid)
        if f is None:
            return ""
        if info is None:
            return "%s, %s" % (self.fx_text(f), self.sync.failed.get(fid, ""))
        parts = [self.fx_text(f), f.desc.get("vendor", ""), f.desc.get("format", "").upper(),
                 # Translators: how many settings a plug-in has.
                 _("{n} parameters").format(n=info.get("params", 0))]
        if info.get("latency"):
            # Translators: the delay a plug-in causes; the studio makes up for it.
            parts.append(_("latency {n} samples, compensated").format(n=info["latency"]))
        if f.instrument:
            parts.append(self._tuning_text(f, info))
        return ", ".join(p for p in parts if p)

    def _tuning_text(self, f, info):
        if info.get("microtuning") == "none" or info.get("route") == "none":
            # Translators: a warning about an instrument.
            return _("cannot play quarter tones: it will sound on the nearest piano key")
        if info.get("verified") is False:
            # Translators: an instrument's tuning could not be measured.
            return _("quarter tones not confirmed, listen to be sure")
        # Translators: an instrument plays microtones correctly.
        return _("plays quarter tones")

    # ---- the chain ----
    def _keep_states(self, chain):
        """Take the freshest settings into the project before copying or
        removing plug-ins, without making that an undo step."""
        self.sync.absorb(chain)
        self.history.amend()

    def _give_instrument(self, t, uid, preset=""):
        f = model.Fx(plugins.builtin(uid))
        f.preset = preset
        t.fx.insert(0, f)
        return f

    @speaks
    def add_fx(self, desc, index=None, tid=None, preset="", isolated=True):
        t = self._track(tid)
        if t.frozen:
            raise Cannot(self._frozen_text(t))
        if desc.get("instrument") and t.kind != "track":
            # Translators: refusal.
            raise Cannot(_("Instruments go on tracks, not on buses."))
        f = model.Fx(desc)
        f.preset, f.isolated = preset, isolated
        if desc.get("instrument"):
            index = 0 if index is None else index
            old = t.instrument
            if old is not None:
                # Two instruments on one track would both play every note.
                self._keep_states([old])
                index = t.fx.index(old)
                t.fx.remove(old)
        t.fx.insert(len(t.fx) if index is None else index, f)
        self._announce.add(f.id)
        self.catalogue.used(desc)
        # Translators: a plug-in is being started; the result is spoken later.
        text = _("Loading {name}") if self.link.ready else \
            _("{name} added. It will load when the audio engine runs.")
        # Translators: the name of an undo step.
        return self._done(_("Add plug-in"), text.format(name=f.name))

    def _fx_loaded(self, f, info):
        """From sync: a plug-in runs now."""
        self.changed()
        announce = f.id in self._announce
        self._announce.discard(f.id)
        if announce:
            # Translators: a plug-in finished loading.
            text = _("{name} loaded").format(name=f.name)
            if f.instrument and "plays" not in self._tuning_kind(info):
                text += ", " + self._tuning_text(f, info)
            self.say(text)
        if f.preset and not f.state and not self.sync.live.get(f.id, ("",))[0]:
            self._start_on_preset(f.id, f.preset)

    @staticmethod
    def _tuning_kind(info):
        if info.get("microtuning") == "none" or info.get("route") == "none":
            return "none"
        return "unsure" if info.get("verified") is False else "plays"

    def _presets_under_way(self):
        """Is any new plug-in not yet on the preset it was asked for?"""
        return self.link.ready and any(
            f.preset and not f.state and f.id not in self._sounding
            and f.id not in self.sync.failed and not self.sync.live.get(f.id, ("",))[0]
            for t in self.project.all_tracks() for f in t.fx)

    def _start_on_preset(self, fid, name):
        """A new plug-in that was asked for with a preset, like Oud."""
        def listed(ok, result):
            lower = [n.lower() for n in result.get("presets", [])] if ok else []
            found = [i for i, n in enumerate(lower) if n == name.lower()]
            program = lib("mqm").program_for_name(name)
            if not found and program is not None:
                # SoundFonts have names of their own: "040 violin, bank 0, program 40".
                ending = ", bank 0, program %d" % program
                found = [i for i, n in enumerate(lower) if n.endswith(ending)]
            if not found:
                self._sounding.add(fid)
            else:
                def chosen(ok, result):
                    self._sounding.add(fid)
                    _t, f = self.project.find_fx(fid)
                    # Values that came with the plug-in stand above its preset.
                    for pid, value in (f.params.items() if f is not None else ()):
                        self.sync.ask("fx.param", {"fx": fid, "param": pid, "value": value})
                    self.sync.stale(fid)
                    self.sync.refresh(only=[fid])
                self.sync.ask("fx.preset", {"fx": fid, "index": found[0]}, chosen)
        self.sync.ask("fx.presets", {"fx": fid}, listed)

    @speaks
    def remove_fx(self, fid):
        t, f = self._fx(fid)
        self._keep_states([f])
        t.fx.remove(f)
        t.automation = [a for a in t.automation
                        if not a["target"].startswith("fx:%s:" % fid)]
        # Translators: undo name, then what was removed.
        return self._done(_("Remove plug-in"), _("Removed {name}").format(name=f.name))

    @speaks
    def move_fx(self, fid, delta):
        t, f = self._fx(fid)
        index = t.fx.index(f)
        new = index + delta
        if not 0 <= new < len(t.fx):
            raise Cannot(_("It cannot move further."))
        t.fx.insert(new, t.fx.pop(index))
        # Translators: undo name, then the place in the chain.
        return self._done(_("Move plug-in"), _("{name} is number {n} of {total}").format(
            name=f.name, n=new + 1, total=len(t.fx)))

    @speaks
    def toggle_bypass(self, fid):
        _t, f = self._fx(fid)
        f.bypass = not f.bypass
        # Translators: undo name, then the two states of a plug-in.
        return self._done(_("Bypass"), _("bypassed") if f.bypass else _("active"))

    @speaks
    def copy_fx(self, fid=None):
        """One plug-in, or the whole chain of the track."""
        t = self._track()
        chain = [self._fx(fid)[1]] if fid else t.fx
        if not chain:
            # Translators: refusal.
            raise Cannot(_("There are no plug-ins on {name}.").format(name=t.name))
        self._keep_states(chain)
        self.clipboard = {"kind": "fx", "fx": [f.data() for f in chain]}
        # Translators: plug-ins went to the clipboard.
        return _("Copied {plugins}").format(plugins=", ".join(f.name for f in chain))

    def _append_chain(self, t, chain, name):
        names = []
        for data in chain:
            f = model.Fx.load(data).copy()
            if f.instrument:
                if t.kind != "track":
                    continue
                old = t.instrument
                if old is not None:
                    self._keep_states([old])
                    t.fx.remove(old)
                t.fx.insert(0, f)
            else:
                t.fx.append(f)
            names.append(f.name)
        if not names:
            raise Cannot(_("Instruments go on tracks, not on buses."))
        # Translators: plug-ins were added to a track.
        return self._done(name, _("Added {plugins}").format(plugins=", ".join(names)))

    @speaks
    def paste_fx(self):
        if not self.clipboard or self.clipboard["kind"] != "fx":
            # Translators: refusal.
            raise Cannot(_("There are no plug-ins on the clipboard."))
        t = self._track()
        if t.frozen:
            raise Cannot(self._frozen_text(t))
        # Translators: the name of an undo step.
        return self._append_chain(t, self.clipboard["fx"], _("Paste plug-ins"))

    @speaks
    def reload_fx(self, fid):
        _t, f = self._fx(fid)
        self._need_engine()
        self._announce.add(fid)
        self.sync.reload_fx(fid)
        return _("Loading {name}").format(name=f.name)

    @speaks
    def reload_crashed(self):
        """Every plug-in that is not running, with its last settings."""
        self._need_engine()
        gone = [f for t in self.project.all_tracks() for f in t.fx if f.id in self.sync.failed]
        if not gone:
            # Translators: refusal.
            raise Cannot(_("Every plug-in is running."))
        for f in gone:
            self._announce.add(f.id)
            self.sync.reload_fx(f.id)
        return _("Loading {name}").format(name=", ".join(f.name for f in gone))

    @speaks
    def toggle_isolated(self, fid):
        """Run the plug-in in a process of its own, so that only it is lost
        when it crashes."""
        _t, f = self._fx(fid)
        if f.desc.get("format") == "builtin":
            # Translators: refusal, for one of Maqamusic's own instruments or effects.
            raise Cannot(_("{name} is part of the audio engine and always runs inside it.").format(
                name=f.name))
        f.isolated = not f.isolated
        # Translators: undo name, then the two states.
        text = self._done(_("Separate process"), _("runs in its own process, which is safer")
                          if f.isolated else
                          _("runs inside the audio engine: faster, but less safe. If it crashes, "
                            "the whole engine stops"))
        if self.link.ready:
            self.sync.refresh(lambda: self.sync.reload_fx(fid), only=[fid])
        return text

    @speaks
    def open_editor(self, fid):
        _t, f = self._running(fid)
        if not self.sync.info[fid].get("hasEditor"):
            # Translators: refusal.
            raise Cannot(_("{name} has no window of its own.").format(name=f.name))
        opening = fid not in self.sync.editors
        self.sync.ask("fx.editor", {"fx": fid, "open": opening})
        if opening:
            self.sync.editors.add(fid)
        else:
            self.sync.refresh(only=[fid])
            self.sync.editors.discard(fid)
        # Translators: a plug-in's own window.
        return _("Opening the window of {name}").format(name=f.name) if opening else \
            _("Closed the window of {name}").format(name=f.name)

    TUNING_ROUTES = ("auto", "expression", "noteon", "bend", "mpe", "copies", "mono", "none")

    def tuning_route_text(self, route):
        return {
            # Translators: how quarter tones are sent to an instrument.
            "auto": _("automatic"),
            # Translators: how quarter tones are sent to an instrument.
            "expression": _("note expression"),
            # Translators: how quarter tones are sent to an instrument.
            "noteon": _("tuning in the note itself"),
            # Translators: how quarter tones are sent to an instrument.
            "bend": _("pitch bend, one channel per note"),
            # Translators: how quarter tones are sent to an instrument. MPE is the
            # name of a MIDI standard.
            "mpe": _("own bend for each note (MPE)"),
            # Translators: how quarter tones are sent to an instrument.
            "copies": _("chords play on several copies of the instrument"),
            # Translators: how quarter tones are sent to an instrument.
            "mono": _("quarter tones are right for one note at a time, not in chords"),
            # Translators: quarter tones are not sent to an instrument.
            "none": _("no quarter tones")}.get(route, route)

    @speaks
    def set_tuning(self, fid, route):
        _t, f = self._fx(fid)
        f.tuning = route
        # Translators: the name of an undo step.
        return self._done(_("Tuning method"), self.tuning_route_text(route))

    # ---- parameters ----
    def preset_text(self, fid, name, kind="plugin"):
        """A preset as it is said. The presets of our own plug-ins have names in
        Arabic too; those of others, and what the user saved, stay as they are."""
        _t, f = self.project.find_fx(fid)
        if f is None or not f.builtin or kind == "own" or name in self.catalogue.presets(f.desc):
            return name
        return lib("saynames").say(name, plugin=True)

    @staticmethod
    def _own_text(f, text):
        return lib("saynames").value(text) if f.builtin else text

    def fx_params(self, fid, done, find=""):
        """done(list of parameters, or None if it cannot be). Favourites come
        first; hidden ones and those nobody can change or read are left out."""
        _t, f = self.project.find_fx(fid)

        def answered(ok, result):
            if not ok:
                self.say(str(result))
                done(None)
                return
            rows = [p for p in result["params"] if not p.get("hidden") and p.get("name")]
            rows.sort(key=lambda p: p["id"] not in f.favourites)
            for p in rows:
                p["text"] = self._own_text(f, self.param_text(p))
                p["said"] = lib("saynames").say(p["name"], plugin=True) if f.builtin else p["name"]
                p["favourite"] = p["id"] in f.favourites
            done(rows)
        request = {"fx": fid}
        if find:
            request["find"] = find
        self.sync.ask("fx.params", request, answered)

    @staticmethod
    def param_text(p):
        """The plug-in's own words, with the unit if it left it out; percent if
        it says nothing or only repeats its internal number."""
        text = (p.get("text") or "").strip()
        unit = (p.get("unit") or "").strip()
        raw = False
        try:
            raw = not unit and abs(float(text) - p["value"]) < 0.006 and not p.get("steps")
        except ValueError:
            pass
        if not text or raw:
            # Translators: a parameter's value when the plug-in gives no better text.
            return _("{percent} percent").format(percent=number(p["value"] * 100, 0))
        if unit and unit.lower() not in text.lower():
            text = "%s %s" % (text, unit)
        return text

    def set_param(self, fid, p, value=None, text=None, done=None):
        """Change parameter p (a row of fx_params) to a value 0..1 or to text
        as the plug-in would write it. done(new text) hears what the plug-in
        made of it."""
        try:
            t, f = self._running(fid)
        except Cannot as reason:
            self.say(str(reason))
            return
        pid, old = p["id"], p["value"]
        request = {"fx": fid, "param": pid}
        if text is not None:
            request["text"] = lib("saynames").raw_value(text) if f.builtin else text
        else:
            request["value"] = value = max(0.0, min(1.0, value))

        def answered(ok, result):
            if not ok:
                self.say(str(result))
                return
            _t, f = self.project.find_fx(fid)
            if f is None:
                return
            new = result["value"]
            p.update(value=new, text=result.get("text", ""))
            p["text"] = spoken = self._own_text(f, self.param_text(p))
            if abs(new - old) > 1e-9:
                # What it was goes in first, so that undo has something to
                # return to even if nobody had touched it before.
                f.params[pid] = old
                self.history.amend()
                f.params[pid] = new
                self.sync.echo.add((fid, "params"))
                # Translators: undo step: a parameter of a plug-in was changed.
                self.history.commit(_("{parameter} of {plugin}").format(
                    parameter=p.get("said", p["name"]), plugin=f.name), merge=("param", fid, pid))
                self.sync.echo = set()
            elif value is None or abs(value - old) > 1e-6:
                # Translators: a plug-in refused a new value and kept the old one.
                spoken = _("It stays at {value}").format(value=spoken)
            lane = t.lane("fx:%s:%s" % (fid, pid))
            if lane and lane["points"]:
                spoken += ", " + _("but automation is in control")
            if done:
                done(spoken)
        self.sync.ask("fx.param", request, answered)

    @speaks
    def toggle_favourite_param(self, fid, pid):
        _t, f = self._fx(fid)
        if pid in f.favourites:
            f.favourites.remove(pid)
        else:
            f.favourites.append(pid)
        # Translators: undo name, then whether a parameter is kept at the top.
        return self._done(_("Favourite parameter"), _("favourite") if pid in f.favourites
                          else _("not a favourite"))

    # ---- presets and snapshots ----
    def fx_presets(self, fid, done):
        """done([(kind, index or name, name)]): the user's own first."""
        _t, f = self.project.find_fx(fid)
        own = [("own", n, n) for n in self.catalogue.presets(f.desc)]

        def answered(ok, result):
            names = result.get("presets", []) if ok else []
            done(own + [("plugin", i, n) for i, n in enumerate(names)])
        self.sync.ask("fx.presets", {"fx": fid}, answered)

    def _swap_state(self, fid, change, step, preset, sentence):
        """Fetch the settings as they are, make `change` happen in the engine,
        fetch the result, and make the difference one undo step."""
        def before():
            _t, f = self.project.find_fx(fid)
            if f is None:
                return
            self._keep_states([f])
            change(after)

        def after(ok, result):
            if not ok:
                self.say(str(result))
                return
            self.sync.ask("fx.state", {"fx": fid}, got)

        def got(ok, result):
            _t, f = self.project.find_fx(fid)
            if f is None:
                return
            if not ok:
                self.say(str(result))
                return
            f.state, f.params = result["data"], {}
            if preset is not None:
                f.preset = preset
            self.sync.echo |= {(fid, "state"), (fid, "params")}
            self.history.commit(step)
            self.sync.echo = set()      # left over if nothing had changed
            if sentence:
                self.say(sentence)
        self.sync.refresh(before, only=[fid])

    @speaks
    def load_preset(self, fid, kind, which, name):
        _t, f = self._running(fid)
        if kind == "own":
            try:
                state, params = self.catalogue.load_preset(f.desc, which)
            except (OSError, ValueError, KeyError):
                # Translators: refusal.
                raise Cannot(_("That preset cannot be read."))

            def change(then):
                self._send_state(fid, state, params, then)
        else:
            def change(then):
                self.sync.ask("fx.preset", {"fx": fid, "index": which}, then)
        # Translators: the name of an undo step.
        self._swap_state(fid, change, _("Load preset"), name,
                         self.preset_text(fid, name, kind))
        return ""

    def _send_state(self, fid, state, params, then):
        # `then` hears the first answer; by that time the values are on their
        # way too, and the engine takes everything in order.
        if state:
            self.sync.ask("fx.state", {"fx": fid, "data": state}, then)
        for pid, value in params.items():
            self.sync.ask("fx.param", {"fx": fid, "param": pid, "value": value})
        if not state:
            then(True, {})

    @speaks
    def save_preset(self, fid, name):
        _t, f = self._running(fid)
        if not name.strip():
            raise Cannot(_("The name is empty."))

        def fetched():
            state, params = self.sync.live.get(fid, ("", {}))
            try:
                self.catalogue.save_preset(f.desc, name, state, params)
            except OSError as error:
                # Translators: a preset, chain or template could not be written.
                self.say(_("It could not be saved: {reason}").format(
                    reason=error.strerror or error))
                return
            # Translators: a preset, chain or template was stored.
            self.say(_("Saved {name}").format(name=name.strip()))
        self.sync.refresh(fetched, only=[fid])
        return ""

    @speaks
    def switch_snapshot(self, fid):
        """A/B: put these settings aside and hear the other ones."""
        _t, f = self._running(fid)
        now = f.snapshots.get("on", "A")
        other = "B" if now == "A" else "A"
        first = other not in f.snapshots

        def fetched():
            _t, f = self.project.find_fx(fid)
            if f is None:
                return
            self._keep_states([f])
            f.snapshots[now] = [f.state, dict(f.params)]
            f.snapshots["on"] = other
            if first:
                f.snapshots[other] = [f.state, dict(f.params)]
                # Translators: undo name for switching between two versions A and B.
                self.history.commit(_("Compare settings"))
                # Translators: {other} and {now} are the letters A and B.
                self.say(_("{other}, so far the same as {now}. Change it, then compare.").format(
                    other=other, now=now))
                return
            f.state, f.params = f.snapshots[other][0], dict(f.snapshots[other][1])
            self.history.commit(_("Compare settings"))
            self.say(other)
        self.sync.refresh(fetched, only=[fid])
        return ""

    @speaks
    def save_chain(self, name):
        t = self._track()
        if not t.fx:
            raise Cannot(_("There are no plug-ins on {name}.").format(name=t.name))
        if not name.strip():
            raise Cannot(_("The name is empty."))
        tid = t.id

        def fetched():
            t = self.project.track(tid)
            self._keep_states(t.fx)
            try:
                self.catalogue.save_chain(name, [f.data() for f in t.fx])
            except OSError as error:
                self.say(_("It could not be saved: {reason}").format(
                    reason=error.strerror or error))
                return
            self.say(_("Saved {name}").format(name=name.strip()))
        self.sync.refresh(fetched, only=[f.id for f in t.fx])
        return ""

    @speaks
    def load_chain(self, name):
        t = self._track()
        if t.frozen:
            raise Cannot(self._frozen_text(t))
        try:
            chain = self.catalogue.load_chain(name)
        except (OSError, ValueError, KeyError):
            # Translators: refusal.
            raise Cannot(_("That chain cannot be read."))
        # Translators: the name of an undo step.
        return self._append_chain(t, chain, _("Load chain"))

    # ---- finding plug-ins ----
    @speaks
    def scan_plugins(self, rescan=False, progress=None, done=None):
        self._need_engine()

        def finished(ok, result):
            def handle():
                if ok:
                    self.catalogue.scanned(result)
                    n, bad = len(self.catalogue.found), len(self.catalogue.failed)
                    # Translators: the result of searching for plug-ins.
                    text = count_text(n, _("1 plug-in found"), _("{n} plug-ins found"))
                    if bad:
                        text += ", " + count_text(
                            # Translators: plug-ins that did not survive testing.
                            bad, _("1 does not work"), _("{n} do not work"))
                    self.say(text)
                else:
                    self.say(str(result))
                if done:
                    done()
            self.post(handle)

        def moved(data):
            if progress:
                self.post(lambda: progress(data.get("done", 0), data.get("total", 0),
                                           data.get("path", "")))
        request = {"rescan": bool(rescan)}
        if self.catalogue.paths:
            request["paths"] = self.catalogue.paths
        self.link.job("plugin.scan", request, moved, finished)
        # Translators: looking for plug-ins on the computer; takes a while.
        return _("Searching for plug-ins")

    # -----------------------------------------------------------------------
    # Automation
    # -----------------------------------------------------------------------

    def automation_targets(self, t=None):
        """[(target, name)] that can be automated, the plug-ins' own
        parameters only when they already have points."""
        t = t or self._track()
        out = [("vol", _("Volume")), ("pan", _("Pan")), ("mute", _("Mute"))]
        for s in t.sends:
            out.append(("send:" + s["to"], self.target_name(t, "send:" + s["to"])))
        out.extend((lane["target"], self.target_name(t, lane["target"]))
                   for lane in t.automation if lane["target"].startswith("fx:"))
        return out

    def param_name(self, target, name):
        """The name of a plug-in's parameter as it is said."""
        _t, f = self.project.find_fx(target.split(":")[1])
        return lib("saynames").say(name, plugin=True) if f is not None and f.builtin else name

    def target_name(self, t, target):
        kind, _sep, rest = target.partition(":")
        if kind == "send":
            bus = self.project.track(rest)
            # Translators: the level of a send, as something to automate.
            return _("Send to {name}").format(name=bus.name if bus else "?")
        if kind == "fx":
            fid, _sep, pid = rest.partition(":")
            _t, f = self.project.find_fx(fid)
            name = self.param_name(target, (t.lane(target) or {}).get("name") or pid)
            return _("{parameter} of {plugin}").format(
                parameter=name, plugin=f.name if f else "?")
        return {"vol": _("Volume"), "pan": _("Pan"), "mute": _("Mute")}[kind]

    @staticmethod
    def value_text(target, value):
        if target == "vol" or target.startswith("send:"):
            return db_text(value)
        if target == "pan":
            return pan_text(value)
        if target == "mute":
            return _("muted") if value >= 0.5 else _("unmuted")
        return _("{percent} percent").format(percent=number(value * 100, 1))

    @staticmethod
    def _limits(target, value):
        low, high = {"vol": (model.SILENCE, model.MAX_VOL), "pan": (-1.0, 1.0)}.get(
            target, (model.SILENCE, model.MAX_VOL) if target.startswith("send:") else (0.0, 1.0))
        return round(max(low, min(high, float(value))), 4)

    def automation_value(self, target, beat, t=None):
        """What the lane says at a place; without points, what the fader says."""
        t = t or self._track()
        lane = t.lane(target)
        points = lane["points"] if lane else []
        if not points:
            if target.startswith("send:"):
                return next((s["level"] for s in t.sends if s["to"] == target[5:]), 0.0)
            if target.startswith("fx:"):
                _fx, fid, pid = target.split(":", 2)
                return self.sync.live.get(fid, ("", {}))[1].get(pid, 0.0)
            return float(getattr(t, target))
        before = [p for p in points if p[0] <= beat + _TINY]
        if not before:
            return points[0][1]
        a = before[-1]
        later = points[len(before):]
        if not later or a[2] == "hold":
            return a[1]
        b = later[0]
        x = (beat - a[0]) / (b[0] - a[0])
        if a[2] == "smooth":
            x = x * x * (3 - 2 * x)
        return a[1] + (b[1] - a[1]) * x

    SHAPES = ("linear", "hold", "smooth")

    @staticmethod
    def shape_text(shape):
        return {
            # Translators: how automation goes from one point to the next.
            "linear": _("straight line"),
            # Translators: automation keeps its value until the next point.
            "hold": _("holds"),
            # Translators: how automation goes from one point to the next.
            "smooth": _("smooth curve")}[shape]

    def point_text(self, target, point):
        return ", ".join([self.value_text(target, point[1]), self._where(point[0]),
                          self.shape_text(point[2])])

    @staticmethod
    def _put_point(lane, beat, value, shape):
        lane["points"] = [p for p in lane["points"] if abs(p[0] - beat) > _TINY]
        lane["points"].append([clean(beat), value, shape])
        lane["points"].sort(key=lambda p: p[0])

    @speaks
    def add_point(self, target, value=None, beat=None, shape="linear", name=""):
        """A point at the cursor. name: what to call a plug-in parameter."""
        t = self._track()
        beat = self.cursor if beat is None else beat
        if value is None:
            value = self.automation_value(target, beat, t)
        lane = t.lane(target, create=True)
        if name:
            lane["name"] = name
        self._put_point(lane, beat, self._limits(target, value), shape)
        # Translators: undo name for one automation point.
        return self._done(_("Automation point"), "%s, %s" % (
            self.target_name(t, target), self.point_text(target, [beat, self._limits(target, value),
                                                                  shape])))

    def _need_lane(self, target):
        t = self._track()
        lane = t.lane(target)
        if lane is None or not lane["points"]:
            # Translators: refusal.
            raise Cannot(_("No automation yet."))
        return t, lane

    @speaks
    def step_point(self, target, delta):
        _t, lane = self._need_lane(target)
        found = [p for p in lane["points"] if (p[0] > self.cursor + _TINY if delta > 0
                                               else p[0] < self.cursor - _TINY)]
        if not found:
            # Translators: refusal: no automation point in that direction.
            raise Cannot(_("No more points."))
        p = found[0 if delta > 0 else -1]
        self.place_cursor(p[0])
        return self.point_text(target, p)

    def _point_here(self, target):
        _t, lane = self._need_lane(target)
        for p in lane["points"]:
            if abs(p[0] - self.cursor) < 1e-3:
                return lane, p
        # Translators: refusal.
        raise Cannot(_("There is no point here."))

    @speaks
    def change_point(self, target, value=None, delta=None, shape=None):
        _lane, p = self._point_here(target)
        if delta is not None:
            value = p[1] + delta
        if value is not None:
            p[1] = self._limits(target, value)
        if shape is not None:
            p[2] = shape
        # Translators: undo name for one automation point.
        return self._done(_("Automation point"), self.value_text(target, p[1]) if shape is None
                          else self.shape_text(shape), merge=("point", target, p[0]))

    @speaks
    def delete_points(self, target):
        """The point here, or all in the time selection."""
        t, lane = self._need_lane(target)
        if self.time_selection:
            start, end = self.time_selection
            kept = [p for p in lane["points"] if not start - _TINY <= p[0] <= end + _TINY]
        else:
            _lane, here = self._point_here(target)
            kept = [p for p in lane["points"] if p is not here]
        n = len(lane["points"]) - len(kept)
        if not n:
            raise Cannot(_("There is no point here."))
        lane["points"] = kept
        if not kept:
            t.automation.remove(lane)
        # Translators: undo name, then how many automation points were deleted.
        return self._done(_("Delete points"), count_text(
            n, _("Deleted 1 point"), _("Deleted {n} points")))

    @speaks
    def ramp(self, target, first, last, shape="linear", name=""):
        """From one value to another over the time selection. What lies outside
        it keeps its course."""
        start, end = self._need_time()
        t = self._track()
        first, last = self._limits(target, first), self._limits(target, last)
        lane = t.lane(target, create=True)
        if name:
            lane["name"] = name
        old = copy.deepcopy(lane["points"])
        before = self.automation_value(target, start - _GAP, t)
        after = self.automation_value(target, end + _GAP, t)
        lane["points"] = [p for p in old if not start - _GAP <= p[0] <= end + _GAP]
        if any(p[0] < start - _GAP for p in old):
            self._put_point(lane, start - _GAP, before, "linear")
        self._put_point(lane, start, first, shape)
        self._put_point(lane, end, last, "linear")
        if any(p[0] > end + _GAP for p in old):
            self._put_point(lane, end + _GAP, after, "linear")
        # Translators: undo name, then what the automation does.
        return self._done(_("Automation ramp"), _("{name} from {first} to {last}").format(
            name=self.target_name(t, target), first=self.value_text(target, first),
            last=self.value_text(target, last)))

    def read_automation(self, target):
        """The whole lane in words, one point after another."""
        try:
            t, lane = self._need_lane(target)
        except Cannot as reason:
            return str(reason)
        return "%s: %s" % (self.target_name(t, target),
                           "; ".join(self.point_text(target, p) for p in lane["points"]))

    # ---- writing automation by moving faders while the music plays ----
    def automation_mode_text(self):
        return {
            # Translators: faders only follow automation.
            "read": _("Automation: read"),
            # Translators: fader moves are written, then the old course returns.
            "touch": _("Automation: touch, fader moves are written"),
            # Translators: fader moves are written and hold until the music stops.
            "latch": _("Automation: latch, fader moves are written and held until you stop")}[
                self.automation_mode]

    def cycle_automation_mode(self):
        modes = ("read", "touch", "latch")
        self.automation_mode = modes[(modes.index(self.automation_mode) + 1) % 3]
        return self.automation_mode_text()

    def _ride(self, t, target, value):
        if self.automation_mode == "read" or self.transport not in ("playing", "recording"):
            return
        now = self.play_position()
        lane = t.lane(target, create=True)
        ride = self._rides.get((t.id, target))
        if ride is None:
            ride = {"start": now, "last": now, "old": copy.deepcopy(lane["points"])}
            self._rides[(t.id, target)] = ride
            if lane["points"]:
                self._put_point(lane, now - _GAP, self.automation_value(target, now - _GAP, t),
                                "linear")
        # Moving over a stretch wipes what was written there.
        lane["points"] = [p for p in lane["points"] if not ride["last"] < p[0] <= now]
        self._put_point(lane, now, value, "hold")
        ride["last"] = now

    def _end_ride(self):
        """The music stopped: finish what was written and go back to read, so
        that a forgotten mode cannot wipe work later."""
        stop = self.play_position() if self.play_from else self.cursor
        rides, self._rides = self._rides, {}
        for (tid, target), ride in rides.items():
            t = self.project.track(tid)
            lane = t.lane(target) if t else None
            if lane is None or not ride["old"]:
                continue
            end = max(ride["last"], stop) if self.automation_mode == "latch" else ride["last"]
            lane["points"] = [p for p in lane["points"] if not ride["last"] < p[0] <= end]
            now, lane["points"] = lane["points"], ride["old"]
            back = self.automation_value(target, end + _GAP, t)
            lane["points"] = now
            self._put_point(lane, end + _GAP, back, "linear")
        if rides:
            # Translators: the name of an undo step.
            self.history.commit(_("Write automation"))
        if self.automation_mode != "read":
            self.automation_mode = "read"
            self.say(self.automation_mode_text())
