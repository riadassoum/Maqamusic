# -*- coding: UTF-8 -*-
"""The list of plug-ins the studio knows: what the last scan found, favourites
and recently used ones, kept between sessions; and the user's own presets and
plug-in chains, which are small files that can be shared."""

import hashlib
import json
import os

from .i18n import _
from .projectfile import atomic_write


def _builtin(uid, name, instrument):
    return {"format": "builtin", "path": "", "uid": uid, "name": name, "vendor": "Maqamusic",
            "version": "", "category": "", "instrument": instrument, "effect": not instrument,
            "bits": 64}


def builtins():
    """What the engine always has, so that a track can be made before it runs."""
    return [
        # Translators: a built-in instrument.
        _builtin("pluck", _("Plucked strings"), True),
        # Translators: a built-in instrument.
        _builtin("analog", _("Synthesizer"), True),
        # Translators: a built-in instrument.
        _builtin("percussion", _("Percussion"), True),
        # Translators: a built-in instrument.
        _builtin("soundfont", _("SoundFont player"), True),
        # Translators: a built-in instrument.
        _builtin("sampler", _("Sampler"), True),
        # Translators: a built-in effect.
        _builtin("eq", _("Equaliser"), False),
        # Translators: a built-in effect.
        _builtin("compressor", _("Compressor"), False),
        # Translators: a built-in effect.
        _builtin("gate", _("Gate"), False),
        # Translators: a built-in effect.
        _builtin("limiter", _("Limiter"), False),
        # Translators: a built-in effect.
        _builtin("reverb", _("Reverb"), False),
        # Translators: a built-in effect.
        _builtin("delay", _("Delay"), False),
        # Translators: a built-in effect.
        _builtin("chorus", _("Chorus"), False),
        # Translators: a built-in effect.
        _builtin("flanger", _("Flanger"), False),
        # Translators: a built-in effect.
        _builtin("phaser", _("Phaser"), False),
        # Translators: a built-in effect.
        _builtin("saturator", _("Saturator"), False),
        # Translators: a built-in effect.
        _builtin("stereo", _("Stereo tool"), False),
        # Translators: a built-in effect.
        _builtin("pitchshift", _("Pitch shifter"), False),
        # Translators: a built-in effect.
        _builtin("tuner", _("Tuner"), False),
    ]


def builtin(uid):
    for d in builtins():
        if d["uid"] == uid:
            return d
    raise KeyError(uid)


# The add-on's folder changes with every update, so projects name the SoundFont
# that comes with it by this word instead of its path.
BUNDLED = "bundled"


def soundfont(path=BUNDLED):
    return dict(builtin("soundfont"), path=path)


def resolved(desc):
    """The plug-in as the engine must be asked for it."""
    if desc.get("path") == BUNDLED:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return dict(desc, path=os.path.join(here, "soundfonts", "maqam_gm.sf2"))
    return desc


def key_of(desc):
    """The same plug-in after a new scan or on another computer. The path is
    left out on purpose."""
    return "%s:%s" % (desc.get("format", ""), desc.get("uid") or desc.get("name", ""))


def safe_name(name):
    text = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip()
    return text or "_"


class Catalogue(object):
    def __init__(self, folder):
        self.folder = folder
        self._file = os.path.join(folder, "plugins.json")
        self.found, self.failed, self.favourites, self.recent, self.paths = [], [], [], [], []
        try:
            with open(self._file, encoding="utf-8") as fp:
                data = json.load(fp)
            self.found = [d for d in data.get("found", ()) if isinstance(d, dict)]
            self.failed = list(data.get("failed", ()))
            self.favourites = list(data.get("favourites", ()))
            self.recent = list(data.get("recent", ()))
            self.paths = list(data.get("paths", ()))
        except (OSError, ValueError, AttributeError):
            pass            # never scanned, or a damaged list: a scan rebuilds it

    def save(self):
        try:
            atomic_write(self._file, json.dumps({
                "found": self.found, "failed": self.failed, "favourites": self.favourites,
                "recent": self.recent, "paths": self.paths}, ensure_ascii=False))
        except OSError:
            pass

    def scanned(self, result):
        self.found = [d for d in result.get("plugins", ()) if d.get("format") != "builtin"]
        self.failed = result.get("failed", [])
        self.save()

    def all(self):
        return builtins() + self.found

    def search(self, words="", kind=None):
        """kind: "instrument", "effect" or None. Favourites first, then recent
        ones, then by name."""
        words = words.lower().split()
        out = []
        for d in self.all():
            if kind and not d.get(kind):
                continue
            text = " ".join(str(d.get(k, "")) for k in
                            ("name", "vendor", "category", "format")).lower()
            if all(w in text for w in words):
                out.append(d)

        def rank(d):
            key = key_of(d)
            return (key not in self.favourites,
                    self.recent.index(key) if key in self.recent else len(self.recent),
                    d["name"].lower())
        return sorted(out, key=rank)

    def toggle_favourite(self, desc):
        key = key_of(desc)
        if key in self.favourites:
            self.favourites.remove(key)
        else:
            self.favourites.append(key)
        self.save()
        return key in self.favourites

    def used(self, desc):
        key = key_of(desc)
        self.recent = [key] + [k for k in self.recent if k != key][:19]
        self.save()

    # ---- the user's own presets and chains ----
    def _preset_folder(self, desc):
        # The hash keeps two plug-ins of one name apart.
        # Our own go by their identifier, because their name changes with the language.
        code = hashlib.sha1(key_of(desc).encode("utf-8")).hexdigest()[:8]
        return os.path.join(self.folder, "presets",
                            "%s %s" % (safe_name(
                                desc.get("uid" if desc.get("format") == "builtin" else "name", "")), code))

    @staticmethod
    def _names(folder, extension):
        try:
            files = os.listdir(folder)
        except OSError:
            return []
        return sorted((f[:-len(extension)] for f in files if f.endswith(extension)),
                      key=str.lower)

    def presets(self, desc):
        return self._names(self._preset_folder(desc), ".mqpreset")

    def save_preset(self, desc, name, state, params):
        atomic_write(os.path.join(self._preset_folder(desc), safe_name(name) + ".mqpreset"),
                     json.dumps({"plugin": key_of(desc), "state": state, "params": params}))

    def load_preset(self, desc, name):
        with open(os.path.join(self._preset_folder(desc), safe_name(name) + ".mqpreset"),
                  encoding="utf-8") as fp:
            data = json.load(fp)
        return data["state"], data.get("params", {})

    def chains(self):
        return self._names(os.path.join(self.folder, "chains"), ".mqchain")

    def save_chain(self, name, plugins):
        atomic_write(os.path.join(self.folder, "chains", safe_name(name) + ".mqchain"),
                     json.dumps({"fx": plugins}, ensure_ascii=False))

    def load_chain(self, name):
        with open(os.path.join(self.folder, "chains", safe_name(name) + ".mqchain"),
                  encoding="utf-8") as fp:
            return json.load(fp)["fx"]
