# -*- coding: utf-8 -*-
"""SoundFont library: manage the list of .sf2 files the user has added, remember
them across sessions, and offer a small catalogue of well-known free soundfonts
the user can download in their browser.

The list is stored in one config string as newline-separated "path\tname" rows.
The bundled General MIDI soundfont is always present as an undeletable first
entry (it is represented by an empty path, which the engine reads as "bundled").

This module is pure data/string handling so it is easy to test without NVDA.
"""

import os

# A newline can't appear in a path we store; tab separates path from display name.
_ROW_SEP = "\n"
_FIELD_SEP = "\t"

# The bundled default is represented by an empty path everywhere.
BUNDLED_PATH = ""


def _bundled_name():
    return "Bundled General MIDI (Maqamusic)"


def parse_list(stored):
    """Turn the stored config string into a list of (path, name) pairs, always
    beginning with the undeletable bundled entry. Duplicate and missing-file
    rows are kept as-is here (the UI decides how to show them); only blank rows
    are dropped."""
    items = [(BUNDLED_PATH, _bundled_name())]
    seen = {BUNDLED_PATH}
    if stored:
        for row in stored.split(_ROW_SEP):
            row = row.strip("\r")
            if not row:
                continue
            if _FIELD_SEP in row:
                path, name = row.split(_FIELD_SEP, 1)
            else:
                path, name = row, os.path.basename(row)
            path = path.strip()
            name = name.strip() or os.path.basename(path) or path
            if not path or path in seen:
                continue
            seen.add(path)
            items.append((path, name))
    return items


def serialize_list(items):
    """Turn a list of (path, name) pairs back into the stored config string,
    skipping the bundled entry (it is implicit and always re-added on parse)."""
    rows = []
    for path, name in items:
        if not path:  # bundled / empty => implicit, not stored
            continue
        rows.append("%s%s%s" % (path, _FIELD_SEP, name))
    return _ROW_SEP.join(rows)


def add_soundfont(stored, path, name=None):
    """Add a soundfont path to the stored list (if not already present) and
    return the new stored string. The display name defaults to the file's base
    name without extension."""
    items = parse_list(stored)
    path = (path or "").strip()
    if not path:
        return stored
    for p, _n in items:
        if p == path:
            return stored  # already there
    if not name:
        base = os.path.basename(path)
        name = os.path.splitext(base)[0] or base
    items.append((path, name))
    return serialize_list(items)


def remove_soundfont(stored, path):
    """Remove a soundfont from the list by path. The bundled entry (empty path)
    can never be removed. Returns the new stored string. This only forgets the
    file from the list; it never deletes anything from disk."""
    if not path:
        return stored  # can't remove the bundled default
    items = parse_list(stored)
    items = [(p, n) for (p, n) in items if p != path]
    return serialize_list(items)


def display_label(path, name):
    """A friendly label for a list entry, marking missing files so the user
    knows why one might not load."""
    if not path:
        return name  # bundled
    if not os.path.exists(path):
        return "%s  [missing]" % name
    return name


# ---------------------------------------------------------------------------
# A small catalogue of well-known, freely-distributed General MIDI soundfonts.
# We do not bundle or auto-download these (licences and sizes vary); we give the
# user a description and a link they can copy and open in their own browser. The
# URLs are the projects' own well-known distribution pages/files. If a link ever
# breaks, the user can still search for the soundfont by name.
# ---------------------------------------------------------------------------
CATALOG = [
    {
        "name": "GeneralUser GS",
        "size": "~30 MB",
        "desc": ("A very popular, well-balanced free General MIDI bank by S. "
                 "Christian Collins. Small, clean, and a great everyday choice."),
        "url": "https://schristiancollins.com/generaluser.php",
        "license": "Free to use (see the author's page).",
    },
    {
        "name": "FluidR3 GM",
        "size": "~140 MB",
        "desc": ("A large, full-sounding General MIDI set used by many players "
                 "(the FluidSynth default). Richer tone at a bigger download."),
        "url": "https://member.keymusician.com/Member/FluidR3_GM/index.html",
        "license": "MIT-style (free).",
    },
    {
        "name": "MuseScore General",
        "size": "~200 MB",
        "desc": ("The high-quality General MIDI bank shipped with MuseScore. "
                 "Detailed instruments; a larger download."),
        "url": "https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/",
        "license": "Free (see MuseScore).",
    },
    {
        "name": "Timbres of Heaven",
        "size": "~400 MB",
        "desc": ("A big, lush General MIDI bank by Don Allen, favoured for its "
                 "orchestral tone. Large download, very full sound."),
        "url": "https://midkar.com/soundfonts/",
        "license": "Free for personal use (see source).",
    },
    {
        "name": "Arachno SoundFont",
        "size": "~150 MB",
        "desc": ("A polished General MIDI bank by Maxime Abbey with a warm, "
                 "game-music character."),
        "url": "https://www.arachnosoft.com/main/soundfont.php",
        "license": "Free (see the author's page).",
    },
]


def catalog_entries():
    """Return the download catalogue (a list of dicts) for the settings UI."""
    return list(CATALOG)
