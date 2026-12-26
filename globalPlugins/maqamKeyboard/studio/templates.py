# -*- coding: UTF-8 -*-
"""Ready-made projects, and the user's own project and track templates."""

import json
import os

from . import model, plugins
from .i18n import _
from .projectfile import TEMPLATE_EXTENSION, atomic_write


def _track(name, uid, preset, pan=0.0, vol=0.0, output=model.MASTER):
    t = model.Track(name, made=preset)
    f = model.Fx(plugins.builtin(uid))
    f.preset = preset
    t.fx = [f]
    t.pan, t.vol, t.output = pan, vol, output
    return t


def _room(p, *tracks):
    # Translators: the name of a bus that adds a small room to every instrument.
    room = model.Track(_("Room"), "bus", "Room")
    reverb = model.Fx(plugins.builtin("reverb"))
    reverb.preset = "Room"
    reverb.params = {"mix": 1.0}        # a send adds only the room, not the player again
    room.fx = [reverb]
    room.vol = -6.0
    p.tracks = list(tracks) + [room]
    for t in tracks:
        t.sends = [{"to": room.id, "level": -14.0, "pre": False, "sidechain": False}]
    p.master.fx = [model.Fx(plugins.builtin("limiter"))]


def takht():
    """The small classical ensemble. Players share one melody, so they are
    placed apart from each other in the stereo picture."""
    p = model.Project()
    _room(p,
          # Translators: an instrument of the takht.
          _track(_("Oud"), "pluck", "Oud", -0.1),
          # Translators: an instrument of the takht.
          _track(_("Qanun"), "pluck", "Qanun", -0.35),
          # Translators: an instrument of the takht.
          _track(_("Ney"), "analog", "Ney", 0.15),
          # Translators: an instrument of the takht.
          _track(_("Violin"), "analog", "Violin", 0.35),
          # Translators: an instrument of the takht.
          _track(_("Riqq"), "percussion", "Riqq", 0.25, -2.0),
          # Translators: an instrument of the takht.
          _track(_("Darbuka"), "percussion", "Darbuka", 0.0, -2.0))
    return p


def solo_and_drone():
    p = model.Project()
    _room(p, _track(_("Oud"), "pluck", "Oud"),
          _track(_("Drone"), "analog", "Drone", 0.0, -10.0))
    return p


def song():
    """Voice or another microphone over a rhythm and an accompaniment."""
    p = model.Project()
    # Translators: a track for singing.
    voice = model.Track(_("Voice"), made="Voice")
    voice.input = {"kind": "audio", "channel": 1}
    voice.monitor = False
    voice.fx = [model.Fx(plugins.builtin(u)) for u in ("eq", "compressor")]
    _room(p, voice, _track(_("Oud"), "pluck", "Oud", -0.2, -4.0),
          _track(_("Qanun"), "pluck", "Qanun", 0.3, -4.0),
          _track(_("Darbuka"), "percussion", "Darbuka", 0.0, -4.0))
    return p


def ready_made():
    return [
        # Translators: a project template.
        ("takht", _("Takht: oud, qanun, ney, violin, riqq and darbuka"), takht),
        # Translators: a project template.
        ("solo", _("Taqsim: oud over a drone"), solo_and_drone),
        # Translators: a project template.
        ("song", _("Song: voice, oud, qanun and darbuka"), song)]


class Store(object):
    """The user's own: whole projects ("projects") and tracks ("tracks")."""

    def __init__(self, folder):
        self.folder = os.path.join(folder, "templates")

    def names(self, kind):
        return plugins.Catalogue._names(os.path.join(self.folder, kind), TEMPLATE_EXTENSION)

    def _path(self, kind, name):
        return os.path.join(self.folder, kind, plugins.safe_name(name) + TEMPLATE_EXTENSION)

    def save(self, kind, name, data):
        atomic_write(self._path(kind, name), json.dumps(data, ensure_ascii=False))

    def load(self, kind, name):
        with open(self._path(kind, name), encoding="utf-8") as fp:
            return json.load(fp)
