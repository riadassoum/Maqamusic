# -*- coding: UTF-8 -*-
"""Studio actions on files: projects, templates, import, export and rendering.

Disk work runs in the background (self.background); its outcome is spoken.
"""

import os
import time

from . import exports, imports, model, projectfile, templates
from .actions_notes import notes_text
from .actions_tracks import tracks_text
from .base import Actions, Cannot, speaks
from .i18n import _
from .model import count_text, number, seconds_text


class FileActions(Actions):

    # ---- the project ----
    def _adopt(self, project, path=None, clean=True):
        """Make another project the open one."""
        if self.transport != "stopped":
            self.stop()
        self.autosaver.discard(self.project)
        self.project = project
        self.path = path
        self._begin(project)
        if not clean:
            self.history._saved = -1        # it exists nowhere yet
        self.sync.replace_project(project)
        self.changed()

    def project_name(self):
        if self.path:
            return os.path.splitext(os.path.basename(self.path))[0]
        # Translators: a project that was never saved.
        return self.project.name or _("untitled project")

    @property
    def dirty(self):
        return self.history.dirty

    @speaks
    def new_project(self, template=None):
        """template: ("ready", id), ("own", name) or None for an empty one."""
        if template is None:
            self._adopt(model.Project())
            # Translators: an empty project was opened.
            return _("New project")
        kind, name = template
        if kind == "ready":
            made = {key: (text, make) for key, text, make in templates.ready_made()}
            text, make = made[name]
            project = make()
        else:
            text = name
            try:
                project = model.Project.load(self.templates.load("projects", name))
            except (OSError, ValueError, KeyError, TypeError):
                # Translators: refusal.
                raise Cannot(_("That template cannot be read."))
            project.id = model.new_id("p")
        self._adopt(project)
        # Translators: a project was made from a template named after it.
        return _("New project. {name}").format(name=text)

    @speaks
    def save_as_template(self, name):
        if not name.strip():
            raise Cannot(_("The name is empty."))

        def fetched():
            self._keep_states([f for t in self.project.all_tracks() for f in t.fx])
            data = self.project.data()
            for t in data["tracks"]:
                # A template is a set-up, not a song: only the notes and
                # recordings are left out.
                t["clips"] = []
                if t["frozen"]:
                    t["fx"], t["frozen"] = t["frozen"]["fx"], None
            self._store(lambda: self.templates.save("projects", name, data), name)
        self.sync.refresh(fetched)
        return ""

    @speaks
    def save_track_template(self, name):
        t = self._track()
        if not name.strip():
            raise Cannot(_("The name is empty."))
        tid = t.id

        def fetched():
            t = self.project.track(tid)
            self._keep_states(t.fx)
            data = t.data()
            data["clips"], data["sends"], data["output"] = [], [], model.MASTER
            data["automation"] = []
            if data["frozen"]:
                data["fx"], data["frozen"] = data["frozen"]["fx"], None
            self._store(lambda: self.templates.save("tracks", name, data), name)
        self.sync.refresh(fetched, only=[f.id for f in t.fx])
        return ""

    def _store(self, work, name):
        def done(ok, result):
            if ok:
                self.say(_("Saved {name}").format(name=name.strip()))
            else:
                self.say(_("It could not be saved: {reason}").format(reason=result))
        self.background(work, done)

    @speaks
    def add_track_from_template(self, name):
        try:
            t = self.copy_track(self.templates.load("tracks", name))
        except (OSError, ValueError, KeyError, TypeError):
            raise Cannot(_("That template cannot be read."))
        t.name = self._unique_name(t.name)
        self._insert_track(t)
        return self._done(_("Add track"), _("Added track {name}").format(name=t.name))

    def open_project(self, path, done=None):
        """Read in the background, then switch. done(ok)."""
        def finished(ok, result):
            if ok:
                project, missing, used_backup = result
                self._adopt(project, path)
                # Translators: a project was opened.
                text = [_("Opened {name}, {tracks}").format(
                    name=self.project_name(), tracks=tracks_text(len(project.tracks)))]
                if used_backup:
                    # Translators: the project file was damaged and its backup was used.
                    text.append(_("The file was damaged, so this is the copy from the save before"))
                if missing:
                    # Translators: media files of a project were not found.
                    text.append(count_text(len(missing), _("1 recording is missing"),
                                           _("{n} recordings are missing"))
                                + ": " + ", ".join(os.path.basename(m) for m in missing[:5]))
                self.say(". ".join(text))
            else:
                self.say(str(result))
            if done:
                done(ok)
        self.background(lambda: projectfile.load(path), finished)
        return ""

    def media_folder(self):
        """Where new recordings go: beside the project, or in our own folder
        until it is saved somewhere."""
        folder = os.path.join(os.path.dirname(os.path.abspath(self.path)), projectfile.MEDIA) \
            if self.path else os.path.join(self.folder, "recordings", self.project.id)
        os.makedirs(folder, exist_ok=True)
        return folder

    def save_project(self, path=None, done=None):
        """done(ok) when it is on the disk. The window asks for a path first
        if there is none."""
        path = path or self.path
        if not path.lower().endswith(projectfile.EXTENSION):
            path += projectfile.EXTENSION
        moved = path != self.path

        def fetched():
            folder = os.path.dirname(os.path.abspath(path))
            text, serial = [None], [0]

            def work():
                projectfile.write(path, text[0])

            def finished(ok, result):
                if ok:
                    unchanged = self.history.serial == serial[0]
                    self.path = path
                    self.project.name = self.project_name()
                    self.history.amend()
                    if unchanged:
                        self.history.mark_saved()
                    self.autosaver.discard(self.project)
                    self.say(_("Saved {name}").format(name=self.project_name()))
                else:
                    self.say(str(result))
                if done:
                    done(ok)

            def prepare():
                serial[0] = self.history.serial
                text[0] = projectfile.dumps(self.project, folder, self.sync.states())
                self.background(work, finished)
            if moved:
                # Recordings made before the project had a home move in.
                self._bring_media(folder, os.path.join(self.folder, "recordings"),
                                  lambda copied, missing: prepare())
            else:
                prepare()
        self.sync.refresh(fetched)
        return ""

    def _bring_media(self, folder, only, done):
        """Copy media in the background on a copy of the project's file list,
        then point the project at the copies."""
        files = projectfile.media_files(self.project)

        def finished(ok, result):
            if not ok:
                self.say(str(result))
                done(0, [])
                return
            where, missing = result
            projectfile.repoint(self.project, where)
            copied = sum(1 for a, b in where.items() if a != b)
            if copied:
                # Translators: the name of an undo step.
                self.history.commit(_("Collect files"))
            done(copied, missing)
        self.background(lambda: projectfile.copy_media(files, folder, only), finished)

    @speaks
    def collect_files(self):
        if not self.path:
            # Translators: refusal.
            raise Cannot(_("Save the project first."))

        def done(copied, missing):
            # Translators: media files were copied into the project's folder.
            text = count_text(copied, _("1 file copied into the project folder"),
                              _("{n} files copied into the project folder")) if copied else \
                _("Everything is already in the project folder")
            if missing:
                text += ", " + count_text(len(missing), _("1 recording is missing"),
                                          _("{n} recordings are missing"))
            self.say(text)
            if copied:
                self.save_project()
        self._bring_media(os.path.dirname(os.path.abspath(self.path)), None, done)
        # Translators: files are being copied.
        return _("Collecting files")

    # ---- autosave and recovery ----
    def autosave(self):
        """Called every minute or so. Quiet, and only if something changed."""
        if self.history.serial == self._autosaved and not self.sync.editors:
            return
        if not self.dirty or self.transport == "recording":
            return
        self._autosaved = self.history.serial

        def fetched():
            text = self.autosaver.text(self.project, self.path, self.sync.states())
            pid = self.project.id
            self.background(lambda: self.autosaver.write_text(pid, text),
                            lambda ok, result: None)
        self.sync.refresh(fetched)

    def abandoned(self):
        return self.autosaver.abandoned()

    def recover(self, path, original):
        """Open what a crashed session left behind, as unsaved work."""
        def finished(ok, result):
            if not ok:
                self.say(str(result))
                return
            project, _missing, _backup = result
            self._adopt(project, original or None, clean=False)
            # Translators: work from a session that ended badly was opened again.
            self.say(_("Recovered {name}. Save it to keep it.").format(name=self.project_name()))
        self.background(lambda: projectfile.load(path), finished)
        return ""

    # ---- import ----
    def import_file(self, path, done=None):
        """Notes become tracks at the cursor; sound becomes an item on this
        track (or a new one). done(ok)."""
        extension = os.path.splitext(path)[1].lower()

        def end(ok):
            if done:
                done(ok)
        if extension in imports.AUDIO:
            return self._import_audio(path, end)
        if extension not in imports.SCORES:
            # Translators: refusal.
            return _("That kind of file cannot be imported.")
        bpm = self.project.bpm_at(self.cursor)

        def finished(ok, score):
            if ok:
                self._import_score(score, os.path.splitext(os.path.basename(path))[0])
            else:
                self.say(str(score))
            end(ok)
        self.background(lambda: imports.read_score(path, bpm), finished)
        return ""

    def _import_score(self, score, name):
        empty = not any(t.clips for t in self.project.tracks)
        start = 0.0 if empty else self.cursor
        text = []
        if empty:
            # Nothing to disturb: the file brings its own tempo and metre.
            self.project.tempo, self.project.meter = imports.timeline(score)
            # Translators: the tempo, in beats per minute.
            text.append(_("tempo {bpm}").format(bpm=number(self.project.tempo[0][1])))
        tracks = imports.score_to_tracks(score, start)
        for t in tracks:
            t.name = self._unique_name(t.name)
            self._insert_track(t)
        self.track_id = tracks[0].id
        self.item_id = tracks[0].clips[0].id
        count = sum(len(t.clips[0].take.notes) for t in tracks)
        # Translators: undo name, then what came out of a file.
        self.say(self._done(_("Import"), ", ".join([_("Imported {name}").format(name=name),
                                                    tracks_text(len(tracks)),
                                                    notes_text(count)] + text)))

    def _import_audio(self, path, end):
        t = self.project.track(self.track_id)
        if t is None or t.kind != "track" or t.frozen or t.instrument is not None:
            t = None
        tid, beat = t.id if t else None, self.cursor

        def answered(ok, info):
            if not ok:
                self.say(str(info))
                end(False)
                return
            t = self.project.track(tid) if tid else None
            name = os.path.splitext(os.path.basename(path))[0]
            if t is None:
                t = model.Track(self._unique_name(name))
                t.input, t.monitor = {"kind": "audio", "channel": 0}, False
                self._insert_track(t)
            take = model.Take("audio", name)
            take.file, take.seconds = os.path.abspath(path), info["seconds"]
            c = model.Clip(take, beat, self.project.beats_after(beat, info["seconds"]))
            t.clips.append(c)
            t.sort()
            self.track_id, self.item_id, self.selected = t.id, c.id, {c.id}
            self.say(self._done(_("Import"), "%s, %s" % (
                _("Imported {name}").format(name=name), seconds_text(info["seconds"]))))
            end(True)
        self.sync.ask("file.info", {"file": path}, answered)
        return ""

    # ---- export ----
    @speaks
    def export_notes(self, path, selected_only=False):
        """MIDI, Maqamusic text, MusicXML or ABC, by the ending of the name."""
        tracks = None
        if selected_only:
            tracks = self.marked or {self._plain_track().id}
        start, end = self.time_selection or (0.0, None)
        score = exports.project_to_score(self.project, tracks, start, end)
        if not score.tracks:
            # Translators: refusal.
            raise Cannot(_("There are no notes to export."))
        self._store(lambda: exports.write_score(score, path), os.path.basename(path))
        return ""

    def render_job(self, request, finished, progress=None):
        """finished(ok, result) and progress(0..1) on the studio's thread."""
        def moved(data):
            if progress:
                self.post(lambda: progress(data.get("progress", 0.0)))

        def begin(tries=100):
            if tries and self._presets_under_way():
                # A new instrument is still changing to its sound; rendering
                # now would catch it half way.
                self.after(0.1, lambda: begin(tries - 1))
                return

            def ended(ok, result):
                self.sync.rendered()
                finished(ok, result)
            self._render = self.link.job("render.start", request, moved,
                                         lambda ok, result: self.post(lambda: ended(ok, result)))
        begin()

    def cancel_render(self):
        reply = self._render
        if reply is None:
            # Translators: the answer to cancelling when no sound file is being made.
            return _("Nothing is being rendered.")
        if reply.done and reply.result:
            self._render_queue = []
            self.sync.ask("render.cancel", {"job": reply.result.get("job")},
                          lambda ok, result: None)
        return ""

    def render_ranges(self, what):
        """[(name, start, end)] for "project", "selection" or "regions"."""
        if what == "selection":
            return [("",) + tuple(self._need_time())]
        if what == "regions":
            if not self.project.regions:
                # Translators: refusal.
                raise Cannot(_("There are no regions."))
            return [(r["name"], r["start"], r["end"]) for r in self.project.regions]
        end = self.project.end()
        if end <= 0:
            # Translators: refusal.
            raise Cannot(_("The project is empty."))
        return [("", 0.0, end)]

    @speaks
    def render(self, path, what="project", fmt="wav24", stems=False, normalise=None, rate=None,
               progress=None, done=None):
        """Turn the project into sound files. normalise: None, "peak" or a
        loudness in LUFS."""
        self._need_engine()
        ranges = self.render_ranges(what)
        stem, extension = os.path.splitext(path)
        extension = ".flac" if fmt == "flac" else ".wav"
        began, made = time.monotonic(), []
        queue = self._render_queue = list(ranges)
        total = len(queue)

        def following():
            if not queue:
                return
            name, start, end = queue.pop(0)
            file = stem + (" - " + "".join(c if c not in '<>:"/\\|?*' else "_" for c in name)
                           if name else "") + extension
            request = {"file": file, "from": start, "to": end, "format": fmt,
                       "normalise": normalise, "dither": fmt == "wav16"}
            if rate:
                request["rate"] = int(rate)
            if stems:
                request["stems"] = [t.id for t in self.project.tracks
                                    if t.kind == "track" and t.clips]
            index = total - len(queue) - 1
            self.render_job(request, finished,
                            progress and (lambda x: progress((index + x) / total)))

        def finished(ok, result):
            if not ok:
                self.say(str(result))
                if done:
                    done(False)
                return
            made.extend(result["files"])
            if queue:
                following()
                return
            parts = [count_text(len(made), _("1 file rendered"),
                                # Translators: how many sound files were made.
                                _("{n} files rendered")), seconds_text(result["seconds"])]
            if total == 1:
                if result.get("lufs") is not None and result["lufs"] > -100:
                    # Translators: how loud a recording is, in loudness units.
                    parts.append(_("{n} LUFS").format(n=number(result["lufs"], 1)))
                if result.get("truePeak") is not None:
                    # Translators: the highest peak of a recording.
                    parts.append(_("true peak {level}").format(
                        level=model.db_text(result["truePeak"])))
                    if result["truePeak"] > 0:
                        # Translators: a warning after rendering.
                        parts.append(_("it clips"))
            if result.get("limited"):
                # Translators: a loudness target could not be reached without clipping.
                parts.append(_("softer than asked for, because the peaks left no room"))
            # Translators: how long rendering took.
            parts.append(_("took {time}").format(time=seconds_text(time.monotonic() - began)))
            self.say(", ".join(parts))
            if done:
                done(True)
        following()
        # Translators: sound files are being made; takes a while.
        return _("Rendering")
