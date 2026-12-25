# -*- coding: UTF-8 -*-
"""Translation and access to the add-on's other modules, for the studio package.

Both have to work in two places: inside NVDA, where this package is
globalPlugins.maqamKeyboard.studio, and in tests, where it is just `studio`.
"""

import importlib

_translate = None


def set_translator(fn):
    """Give the studio the add-on's own gettext function."""
    global _translate
    _translate = fn


def lib(name):
    """A module of the add-on outside this package, e.g. lib("transforms")."""
    parent = __name__.rsplit(".", 2)
    if len(parent) == 3:                       # <add-on package>.studio.i18n
        return importlib.import_module(parent[0] + "." + name)
    return importlib.import_module(name)


try:
    import addonHandler as _handler
    _handler.initTranslation()                 # puts the real _ in this module
    set_translator(globals()["_"])
except Exception:
    pass


def _(text):
    return _translate(text) if _translate is not None else text
