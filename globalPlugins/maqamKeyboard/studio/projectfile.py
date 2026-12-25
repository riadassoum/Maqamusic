# -*- coding: UTF-8 -*-
"""Project files (.mqproj): saving that cannot lose work, autosave, recovery.

A project is one JSON file. Media inside the project's folder is stored with a
relative path, so the folder can be moved or copied to another computer; media
elsewhere keeps its full path until "collect files" copies it in.
"""

import json
import os
import shutil
import tempfile
import time

from . import model
from .i18n import _

EXTENSION = ".mqproj"
TEMPLATE_EXTENSION = ".mqtemplate"
FORMAT = 1
MEDIA = "media"


class ProjectFileError(Exception):
    pass


# ---- paths ----

def _is_absolute(path):
    # A project made on Windows may be opened elsewhere, and the reverse.
    return os.path.isabs(path) or path[1:2] == ":" or path.startswith("\\\\")


def _portable(path, folder):
    """How a media path is written in a file kept in `folder`."""
    if not path or not folder:
        return path
    try:
        relative = os.path.relpath(path, folder)
    except ValueError:                      # another drive
        return path
    if relative.startswith(os.pardir):
        return path
    return relative.replace(os.sep, "/")


def _resolve(path, folder):
    if not path:
        return path
    if not _is_absolute(path):
        return os.path.normpath(os.path.join(folder, *path.replace("\\", "/").split("/")))
    if not os.path.exists(path):
        # The project moved together with its media: look beside it by name.
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        for candidate in (os.path.join(folder, MEDIA, name), os.path.join(folder, name)):
            if os.path.exists(candidate):
                return candidate
    return path


def _each_take(data):
    """Every audio take in a project's plain data, frozen tracks included."""
    for track in data.get("tracks", ()):
        clips = list(track.get("clips", ()))
        if track.get("frozen"):
            clips.extend(track["frozen"].get("clips", ()))
        for clip in clips:
            for take in clip.get("takes", ()):
                if take.get("kind") == "audio":
                    yield take


# ---- writing ----

def atomic_write(path, text):
    """Write beside the target, flush to the disk, then swap. A power cut
    leaves either the old file or the new one, never half of one."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".mq", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fp:
            fp.write(text)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def dumps(project, folder, states=None, extra=None):
    """states: {fx id: (state, params)} fresher than the project's own, as
    collected from the engine."""
    data = project.data()
    for take in _each_take(data):
        take["file"] = _portable(take["file"], folder)
    if states:
        for track in data["tracks"] + [data["master"]]:
            for f in track["fx"]:
                if f["id"] in states:
                    f["state"], params = states[f["id"]]
                    f["params"] = dict(params)
    document = {"format": FORMAT, "program": "Maqamusic", "project": data}
    if extra:
        document.update(extra)
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"))


def save(project, path, states=None):
    write(path, dumps(project, os.path.dirname(os.path.abspath(path)), states))


def write(path, text):
    """The slow half of saving, fit for a background thread."""
    if os.path.exists(path):
        try:
            shutil.copy2(path, path + ".bak")
        except OSError:
            pass                    # a backup that fails must not stop the save
    try:
        atomic_write(path, text)
    except OSError as error:
        # Translators: spoken when a project file cannot be written.
        raise ProjectFileError(_("The project could not be saved: {reason}").format(
            reason=error.strerror or error))


# ---- reading ----

def _read(path):
    try:
        with open(path, encoding="utf-8") as fp:
            document = json.load(fp)
        if not isinstance(document["project"]["tracks"], list):
            raise ValueError("tracks")
    except OSError as error:
        # Translators: spoken when a project file cannot be opened.
        raise ProjectFileError(_("The project could not be opened: {reason}").format(
            reason=error.strerror or error))
    except (ValueError, KeyError, TypeError):
        # Translators: spoken when a file is damaged or something else entirely.
        raise ProjectFileError(_("That is not a readable Maqamusic project."))
    if document.get("format", 0) > FORMAT:
        # Translators: spoken when a project comes from a later version.
        raise ProjectFileError(_("This project was made by a newer version of Maqamusic."))
    return document


def load(path, folder=None):
    """Returns (project, missing media files, True if the backup was used)."""
    used_backup = False
    try:
        document = _read(path)
    except ProjectFileError:
        if not os.path.exists(path + ".bak"):
            raise
        document = _read(path + ".bak")
        used_backup = True
    folder = folder or os.path.dirname(os.path.abspath(path))
    missing = []
    for take in _each_take(document["project"]):
        take["file"] = _resolve(take.get("file", ""), folder)
        if take["file"] and not os.path.exists(take["file"]) and take["file"] not in missing:
            missing.append(take["file"])
    return model.Project.load(document["project"]), missing, used_backup


# ---- collecting ----
# Three steps, so that the copying can run in the background while only the
# studio's own thread touches the project.

def _media_places(project):
    """Every place in the project that names a media file: (get, set) pairs."""
    for t in project.tracks:
        for c in t.clips:
            for take in c.takes:
                if take.kind == "audio" and take.file:
                    yield (lambda take=take: take.file,
                           lambda path, take=take: setattr(take, "file", path))
        for c in (t.frozen or {}).get("clips", ()):
            for take in c.get("takes", ()):
                if take.get("kind") == "audio" and take.get("file"):
                    yield (lambda take=take: take["file"],
                           lambda path, take=take: take.__setitem__("file", path))


def media_files(project):
    return sorted({get() for get, _set in _media_places(project)})


def copy_media(files, folder, only=None):
    """Copy files (or just those inside the folder `only`) into folder/media.
    Returns ({old path: new path}, missing files)."""
    target = os.path.join(folder, MEDIA)
    where, missing = {}, []
    for path in files:
        where[path] = path
        if not _is_absolute(_portable(path, folder)):
            continue                                # already inside
        if only is not None and _is_absolute(_portable(path, only)):
            continue
        if not os.path.isfile(path):
            missing.append(path)
            continue
        os.makedirs(target, exist_ok=True)
        stem, extension = os.path.splitext(os.path.basename(path))
        name, n = stem + extension, 2
        while os.path.exists(os.path.join(target, name)):
            name = "%s %d%s" % (stem, n, extension)
            n += 1
        where[path] = os.path.join(target, name)
        shutil.copy2(path, where[path])
    return where, missing


def repoint(project, where):
    for get, put in _media_places(project):
        put(where.get(get(), get()))


# ---- autosave ----

class Autosave(object):
    """Copies of open projects, kept until the project is closed properly.
    A copy still there next time belongs to a session that crashed."""

    def __init__(self, folder):
        self.folder = folder

    def _path(self, project_id):
        return os.path.join(self.folder, project_id + EXTENSION)

    def text(self, project, original, states=None):
        return dumps(project, None, states, {"autosave": {
            "original": original or "", "time": time.time()}})

    def write_text(self, project_id, text):
        atomic_write(self._path(project_id), text)

    def discard(self, project):
        self.remove(self._path(project.id))

    def abandoned(self):
        """[(path, name, original path, time)] left by a crash, newest first."""
        found = []
        try:
            names = os.listdir(self.folder)
        except OSError:
            return found
        for name in names:
            if not name.endswith(EXTENSION):
                continue
            path = os.path.join(self.folder, name)
            try:
                document = _read(path)
            except ProjectFileError:
                continue
            info = document.get("autosave", {})
            found.append((path, document["project"].get("name", ""),
                          info.get("original", ""), info.get("time", 0)))
        found.sort(key=lambda item: -item[3])
        return found

    @staticmethod
    def remove(path):
        try:
            os.remove(path)
        except OSError:
            pass
