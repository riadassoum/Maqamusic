# -*- coding: UTF-8 -*-
"""Undo and redo.

The project is flattened into small addressed pieces (one per track setting,
clip, plug-in setting). An undo step holds only the pieces that changed, with
their old and new contents. So undoing a rename touches the name and nothing
else, even if a plug-in was tweaked in its own window meanwhile, and the same
list of changed pieces tells sync.py what to send to the engine.
"""

import copy
import time

from . import model


class _Absent(object):
    """A piece that does not exist. Not None: some pieces hold None."""

    def __repr__(self):
        return "ABSENT"


ABSENT = _Absent()
LIMIT = 300
MERGE_SECONDS = 1.5


def flatten(project):
    flat = {}
    for field in model.Project.FIELDS:
        flat[("p", field)] = copy.deepcopy(getattr(project, field))
    flat[("p", "order")] = [t.id for t in project.tracks]
    for t in project.all_tracks():
        for field in model.Track.FIELDS:
            flat[("t", t.id, field)] = copy.deepcopy(getattr(t, field))
        flat[("t", t.id, "fxorder")] = [f.id for f in t.fx]
        for c in t.clips:
            flat[("c", t.id, c.id)] = c.data()
        for f in t.fx:
            data = f.data()
            for field in model.Fx.FIELDS:
                flat[("f", t.id, f.id, field)] = data[field]
    return flat


def rebuild(project, flat):
    """Put a flattened project back into `project`, in place."""
    for field in model.Project.FIELDS:
        setattr(project, field, copy.deepcopy(flat[("p", field)]))
    order = flat[("p", "order")]
    tracks = {}
    for tid in list(order) + [model.MASTER]:
        kind = flat[("t", tid, "kind")]
        t = model.Track("", kind)
        t.id = tid
        for field in model.Track.FIELDS:
            setattr(t, field, copy.deepcopy(flat[("t", tid, field)]))
        for fid in flat[("t", tid, "fxorder")]:
            if ("f", tid, fid, "desc") not in flat:
                continue
            data = {"id": fid}
            for field in model.Fx.FIELDS:
                data[field] = flat[("f", tid, fid, field)]
            t.fx.append(model.Fx.load(data))
        tracks[tid] = t
    for key, value in flat.items():
        if key[0] == "c" and key[1] in tracks:
            tracks[key[1]].clips.append(model.Clip.load(value))
    for t in tracks.values():
        t.sort()
    project.master = tracks.pop(model.MASTER)
    project.tracks = [tracks[tid] for tid in order]


def difference(old, new):
    """{key: (old value, new value)} for every piece that is not the same."""
    changes = {}
    for key, value in new.items():
        before = old.get(key, ABSENT)
        if before != value:
            changes[key] = (before, value)
    for key, value in old.items():
        if key not in new:
            changes[key] = (value, ABSENT)
    return changes


class Step(object):
    def __init__(self, name, changes, merge=None):
        self.name = name
        self.changes = changes
        self.merge = merge
        self.time = time.monotonic()


class History(object):
    """on_change(changes) is called after every commit, undo and redo."""

    def __init__(self, project, on_change=None):
        self.project = project
        self.on_change = on_change
        self._base = flatten(project)
        self._undo = []
        self._redo = []
        self._serial = 0
        self._saved = 0

    # ---- recording ----
    def commit(self, name, merge=None):
        """Turn whatever changed since the last commit into one undo step.
        Steps with the same `merge` made in quick succession become one, so
        holding down a volume key is undone in one go."""
        flat = flatten(self.project)
        changes = difference(self._base, flat)
        self._base = flat
        if not changes:
            return False
        self._serial += 1
        now = time.monotonic()
        last = self._undo[-1] if self._undo else None
        if (merge is not None and last is not None and last.merge == merge
                and now - last.time < MERGE_SECONDS and not self._redo):
            for key, (old, new) in changes.items():
                first = last.changes[key][0] if key in last.changes else old
                if first == new:
                    last.changes.pop(key, None)
                else:
                    last.changes[key] = (first, new)
            last.time = now
        else:
            self._undo.append(Step(name, dict(changes), merge))
            del self._undo[:-LIMIT]
        self._redo = []
        if self.on_change:
            self.on_change(changes)
        return True

    def amend(self):
        """Accept what changed without an undo step and without telling the
        engine: for facts that came from the engine in the first place."""
        flat = flatten(self.project)
        changed = bool(difference(self._base, flat))
        self._base = flat
        if changed:
            self._serial += 1
        return changed

    def rollback(self):
        """Forget uncommitted changes (an action failed half way)."""
        rebuild(self.project, self._base)

    # ---- going back and forth ----
    def undo(self):
        return self._move(self._undo, self._redo, 0)

    def redo(self):
        return self._move(self._redo, self._undo, 1)

    def _move(self, source, target, side):
        if not source:
            return None
        step = source.pop()
        flat = dict(self._base)
        changes = {}
        for key, pair in list(step.changes.items()):
            value = pair[side]
            changes[key] = (flat.get(key, ABSENT), value)
            if value is ABSENT:
                # Keep what it holds now, so that coming back brings along
                # what the engine reported in the meantime.
                current = flat.pop(key, ABSENT)
                step.changes[key] = (value, current) if side == 0 else (current, value)
            else:
                flat[key] = value
        # A track that vanishes takes along what was added to it outside undo.
        alive = set(flat[("p", "order")]) | {model.MASTER}
        flat = {k: v for k, v in flat.items() if k[0] == "p" or k[1] in alive}
        rebuild(self.project, flat)
        self._base = flat
        step.merge = None
        target.append(step)
        self._serial += 1
        if self.on_change:
            self.on_change(changes)
        return step.name

    @property
    def undo_name(self):
        return self._undo[-1].name if self._undo else None

    @property
    def redo_name(self):
        return self._redo[-1].name if self._redo else None

    def names(self):
        return [s.name for s in self._undo]

    # ---- saved or not ----
    @property
    def serial(self):
        return self._serial

    @property
    def dirty(self):
        return self._serial != self._saved

    def mark_saved(self):
        self._saved = self._serial
