# -*- coding: UTF-8 -*-
"""The studio without a face: one open project and everything that can be done
to it. Each action is a method that does its work and returns the sentence to
speak ("" for nothing); what comes later is spoken through `say`.

    studio = Studio(link, config_dir, say=..., post=..., after=..., background=...)

say(text)               speak something that nobody is waiting for
post(fn)                run fn on the studio's thread (engine answers arrive on another)
after(seconds, fn)      run fn later on the studio's thread
background(work, done)  run work() elsewhere, then done(ok, result or error text)

The actions are grouped by subject in actions_*.py and meters.py.
"""

import json
import os
import threading
import time

from . import history, model, plugins, projectfile, sync, templates
from .actions_files import FileActions
from .actions_fx import FxActions
from .actions_items import ItemActions
from .actions_notes import NoteActions
from .actions_time import TimeActions
from .actions_tracks import TrackActions
from .base import speaks
from .i18n import _, lib
from .meters import MeterActions

# How long the sound may stay in exclusive mode before the user must confirm
# again. Exclusive mode silences the screen reader, so nobody may get stuck in it.
EXCLUSIVE_TRIAL = 8.0


def _now(fn):
    fn()


def _thread(post):
    def background(work, done):
        def run():
            try:
                result, ok = work(), True
            except Exception as error:
                result = str(getattr(error, "strerror", None) or error)
                ok = False
            post(lambda: done(ok, result))
        threading.Thread(target=run, daemon=True, name="maqamStudioWork").start()
    return background


def _timer(post):
    def after(seconds, fn):
        timer = threading.Timer(seconds, lambda: post(fn))
        timer.daemon = True
        timer.start()
    return after


class Studio(TrackActions, ItemActions, TimeActions, NoteActions, FxActions, FileActions,
             MeterActions):

    def __init__(self, link, config_dir, say=None, post=None, after=None, background=None,
                 changed=None):
        self.link = link
        self.folder = os.path.join(config_dir, "studio")
        self.say = say or (lambda text: None)
        self.post = post or _now
        self.after = after or _timer(self.post)
        self.background = background or _thread(self.post)
        self.changed = changed or (lambda: None)       # the window redraws
        self.catalogue = plugins.Catalogue(self.folder)
        self.templates = templates.Store(self.folder)
        self.autosaver = projectfile.Autosave(os.path.join(self.folder, "autosave"))
        self.settings = self._read_settings()
        self.preview = self.settings.get("preview", True)
        self.watch_peaks = self.settings.get("watch_peaks", True)
        self.record_mode = self.settings.get("record_mode", "overdub")
        self.clipboard = None
        self.path = None
        self.project = model.Project()
        self._announce = set()
        self._sounding = set()              # plug-ins whose first preset is settled
        self._render = None
        self._render_queue = []
        self._exclusive = None
        self._last_key = 0.0
        self.announce_markers = False
        self._passed = None
        self._begin(self.project)
        self.sync = sync.Sync(link, self.project, self.post, self._say_later)
        self.sync.device = dict(self.settings.get("device", {}))
        self.sync.after = self.after
        self.sync.on_loaded = self._fx_loaded
        self.sync.on_failed = self._fx_failed
        link.add_listener(self._heard)

    def _say_later(self, text):
        self.say(text)              # `say` may be replaced after construction

    def _begin(self, project):
        """Everything that belongs to one open project."""
        self.history = history.History(project, self._changed)
        self.track_id = project.tracks[0].id if project.tracks else model.MASTER
        self.link.live_track = self.track_id if project.tracks else None
        self.item_id = None
        self.selected = set()               # item ids
        self.marked = set()                 # track ids
        self.cursor = 0.0
        self.time_selection = None
        self._pending_edge = None
        self.note_index = 0
        self.note_selection = set()
        self.transport = "stopped"
        self.play_from = None               # (beat, clock) when the music moved last
        self._driving = 0
        self._recording_group = None
        self.automation_mode = "read"
        self._rides = {}
        self._taps = []
        self.step_input = False
        self._step_beat = None
        self._autosaved = 0
        self.reset_meters()

    # ---- life ----
    def start(self, done=None):
        """Start the engine and give it the project. Returns at once."""
        def started(ok, message):
            def handle():
                if not ok:
                    self.say(message)
                if done:
                    done(ok)
            self.post(handle)
        if self.link.ready:
            self.sync.push()
        self.link.ensure_started(started)

    def close(self, keep=False):
        """The window closed. The user has decided about unsaved work, or with
        `keep` nobody could be asked, so it stays as a recovery copy."""
        self.stop()
        self._write_settings()
        if keep and self.dirty:
            try:
                self.autosaver.write_text(self.project.id, self.autosaver.text(
                    self.project, self.path, self.sync.states()))
            except OSError:
                pass
        else:
            self.autosaver.discard(self.project)
        self.link.remove_listener(self._heard)
        self.link.live_track = None
        self.sync.close()

    def _read_settings(self):
        try:
            with open(os.path.join(self.folder, "settings.json"), encoding="utf-8") as fp:
                data = json.load(fp)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_settings(self):
        self.settings.update(preview=self.preview, watch_peaks=self.watch_peaks,
                             record_mode=self.record_mode)
        try:
            projectfile.atomic_write(os.path.join(self.folder, "settings.json"),
                                     json.dumps(self.settings))
        except OSError:
            pass

    # ---- after every change ----
    def _changed(self, changes):
        self.sync.apply(changes)
        self.changed()

    def _track_changed(self, forget=True):
        if forget:
            self.item_id = None
            self.note_index, self.note_selection = 0, set()
        t = self.project.track(self.track_id)
        self.link.live_track = t.id if t is not None and t.kind == "track" else None

    def _revalidate(self):
        """Drop references to what no longer exists."""
        if self.project.track(self.track_id) is None:
            self.track_id = self.project.tracks[0].id if self.project.tracks else model.MASTER
            self._track_changed()
        alive = {c.id for t in self.project.tracks for c in t.clips}
        self.selected &= alive
        if self.item_id not in alive:
            self.item_id = None
        self.marked &= {t.id for t in self.project.tracks}

    @speaks
    def undo(self):
        name = self.history.undo()
        self.note_selection = set()
        self._revalidate()
        # Translators: spoken after undo; {name} is what was undone.
        return _("Undone: {name}").format(name=name) if name else _("Nothing to undo")

    @speaks
    def redo(self):
        name = self.history.redo()
        self.note_selection = set()
        self._revalidate()
        # Translators: spoken after redo; {name} is what was done again.
        return _("Redone: {name}").format(name=name) if name else _("Nothing to redo")

    # ---- what the engine tells ----
    def _heard(self, name, data):
        handler = getattr(self, "_on_" + name.replace(".", "_"), None)
        if handler is not None:
            self.post(lambda: handler(data))

    def _on_record_midi(self, data):
        self.recorded_midi(data)

    def _on_record_audio(self, data):
        self.recorded_audio(data)

    def _on_transport_state(self, data):
        self.transport_event(data.get("state"), data.get("beat", 0.0))

    def _on_engine_up(self, data):
        if data.get("restarted"):
            # Translators: the audio program is back after a crash.
            self.say(_("The audio engine is back and the project is restored."))

    def _on_engine_down(self, data):
        self._driving = 0
        self._metering = False
        self._rides = {}
        self.transport, self.play_from = "stopped", None
        # A restarted engine opens the device again, always in shared mode.
        self.sync.device.pop("exclusive", None)
        self._exclusive = None
        if not data.get("expected"):
            # Translators: the audio program crashed.
            self.say(_("The audio engine stopped. Your project is safe."))

    def _on_engine_failed(self, data):
        # Translators: the audio program keeps crashing.
        self.say(_("The audio engine does not stay running. You can go on editing and saving. "
                   "Remove the last plug-in you added, then start the engine again from the "
                   "Options menu."))

    def _on_fx_crashed(self, data):
        fid = data.get("fx")
        _t, f = self.project.find_fx(fid)
        if f is None:
            return
        # Translators: why a plug-in is not running.
        self.sync.failed[fid] = _("It crashed.")
        self.sync.info.pop(fid, None)
        self.changed()
        # Translators: a plug-in crashed and can be loaded again.
        self.say(_("{name} crashed. The rest goes on. Control Shift P loads it again.").format(
            name=f.name))

    def _fx_failed(self, f):
        self._announce.discard(f.id)
        self.changed()

    def _on_device_lost(self, data):
        # Translators: the sound card was unplugged or taken away.
        self.say(_("The sound device is gone. Choose another one in the audio settings."))
        self.transport, self.play_from = "stopped", None

    def _on_device_recovered(self, data):
        # Translators: the sound card works again.
        self.say(_("The sound device is back: {device}").format(device=self.device_text(data)))

    def _on_device_changed(self, data):
        # Translators: the system switched to another sound device.
        self.say(_("The sound now goes to {name}").format(name=data.get("name", "")))

    def _on_fx_dirty(self, data):
        self.sync.stale(data.get("fx"))

    def _on_fx_editor(self, data):
        if not data.get("open"):
            fid = data.get("fx")
            self.sync.stale(fid)
            self.sync.refresh(only=[fid])
            self.sync.editors.discard(fid)

    def _on_render_stalled(self, data):
        # Translators: a plug-in does not answer while a sound file is made.
        self.say(_("Rendering is held up. {reason} You can cancel it in the File menu.").format(
            reason=lib("sayreasons").reason(data.get("e", ""))))

    def _on_live_played(self, data):
        if self.step_input and data.get("track") == self.track_id:
            # Keys pressed within a moment of each other are a chord.
            now = time.monotonic()
            together = now - self._last_key < 0.06
            self._last_key = now
            self.say(self.stepped(data["key"], data["cents"], data["vel"], together))

    # ---- the sound device ----
    def devices(self, done):
        """done(types) with the engine's list, or done(None)."""
        def answered(ok, result):
            if not ok:
                self.say(str(result))
            done(result.get("types") if ok else None)
        self.sync.ask("device.list", {}, answered)

    @staticmethod
    def exclusive_warning():
        # Translators: read before switching the sound device to exclusive mode.
        return _("Exclusive mode lowers the delay, but it silences every other program on this "
                 "sound device, and that includes your screen reader. After you say yes you have "
                 "{seconds} seconds to press Control Shift Enter to keep it. Otherwise the sound "
                 "goes back to normal by itself. Do you want to try it?").format(
                     seconds=int(EXCLUSIVE_TRIAL))

    def set_device(self, choice, exclusive_confirmed=False):
        """choice: type, output, input, rate, block, exclusive. The last only
        counts if the user has just agreed to it, and it is never remembered."""
        choice = {k: v for k, v in choice.items() if v not in (None, "")}
        exclusive = bool(choice.pop("exclusive", False)) and exclusive_confirmed
        self.settings["device"] = dict(choice)
        self._write_settings()
        self.sync.device = dict(choice, exclusive=True) if exclusive else dict(choice)
        self._exclusive = token = object() if exclusive else None

        def opened(ok, result):
            if not ok:
                self.say(str(result))
                if exclusive:
                    self._leave_exclusive()
            elif not exclusive:
                self.say(self.device_text(result))
        if exclusive:
            # The clock runs from the request, not from the answer: a driver
            # that hangs half way must not keep the user in silence.
            self.after(EXCLUSIVE_TRIAL,
                       lambda: self._exclusive is token and self._leave_exclusive())
        self.sync.open_device(opened)
        return ""

    def keep_exclusive(self):
        if self._exclusive is None:
            # Translators: refusal.
            return _("Exclusive mode is not being tried.")
        self._exclusive = None
        # Translators: exclusive mode stays on until the studio closes.
        return _("Exclusive mode stays on until you close the studio.")

    def _leave_exclusive(self):
        self._exclusive = None
        self.sync.device.pop("exclusive", None)
        self.sync.open_device(lambda ok, result: self.say(
            # Translators: other programs can be heard again.
            _("Back in shared mode. Your screen reader can be heard again.")
            if ok else str(result)))

    @staticmethod
    def device_text(d):
        # Translators: the open sound device, its sample rate and delay.
        return _("{name}, {rate} hertz, {latency} milliseconds").format(
            name=d.get("name", ""), rate=d.get("rate", 0),
            latency=model.number(d.get("latencyMs", 0), 1))

    def engine_text(self):
        """Processor load and dropouts, asked for and spoken."""
        def answered(ok, d):
            if not ok:
                self.say(str(d))
            elif not d.get("open"):
                # Translators: no sound device is in use.
                self.say(_("No sound device is open."))
            else:
                # Translators: how busy the audio engine is.
                load = _("processor {cpu} percent, {n} dropouts").format(
                    cpu=int(round(d.get("cpu", 0) * 100)), n=d.get("xruns", 0))
                self.say("%s, %s" % (self.device_text(d), load))
        self.sync.ask("device.status", {}, answered)
        return ""
