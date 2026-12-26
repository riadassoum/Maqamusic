#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The key tables of the manual, made from the add-on's own command tables.

    python3 tools/keytables.py            says which manuals are out of date
    python3 tools/keytables.py --write    writes the tables into them

A manual says where a table goes with a pair of comments:
    <!-- keys:live --> ... <!-- /keys:live -->        while the keyboard is on
    <!-- keys:studio --> ... <!-- /keys:studio -->    the studio window
What stands between them is replaced. A manual without the comments is left
alone. tests/test_keytables.py runs the check, so that a changed key cannot
leave the manual behind.
"""

import gettext
import html
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANUALS = {"en": "doc/en/readme.html", "ar": "doc/ar/readme.html"}
CATALOGUE = "locale/%s/LC_MESSAGES/nvda.mo"

# Words of the tables themselves, which are not strings of the add-on.
WORDS = {
    "en": {"command": "Command", "key": "Key", "does": "What it does", "none": "no key",
           "other": "Commands without a key of their own"},
    "ar": {"command": "الأمر", "key": "المفتاح", "does": "ما يفعله", "none": "بلا مفتاح",
           "other": "أوامر بلا مفتاح خاص بها"},
}
MODIFIERS = {"nvda": "NVDA", "control": "Ctrl", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift"}
# Key names in NVDA's gestures and in the studio's table -> how the manual writes them.
KEYS = {"rightarrow": "Right arrow", "leftarrow": "Left arrow", "uparrow": "Up arrow",
        "downarrow": "Down arrow", "right": "Right arrow", "left": "Left arrow",
        "up": "Up arrow", "down": "Down arrow", "pageup": "Page Up", "pagedown": "Page Down",
        "equal": "=", "minus": "-", "comma": ",", "period": "."}


def key_text(key):
    """'kb:NVDA+control+rightArrow' or 'Ctrl+Right' -> 'NVDA+Ctrl+Right arrow'."""
    key = key.split(":", 1)[-1]
    parts = [key[:-2], "+"] if key.endswith("++") else key.rsplit("+", 1)
    held = {MODIFIERS[m.lower()] for m in parts[0].split("+")} if len(parts) == 2 else set()
    last = KEYS.get(parts[-1].lower(), parts[-1][:1].upper() + parts[-1][1:])
    return "+".join([m for m in ("NVDA", "Ctrl", "Alt", "Shift") if m in held] + [last])


def _add_on():
    """(the plug-in object, the studio's commands module), in English."""
    for folder in ("tests", os.path.join("globalPlugins", "maqamKeyboard")):
        path = os.path.join(ROOT, folder)
        if path not in sys.path:
            sys.path.insert(0, path)
    import nvda_stubs
    _module, env = nvda_stubs.load_plugin(tempfile.mkdtemp(prefix="maqamusic-keys-"))
    from studio import commands
    return env.new_plugin(), commands


def live_groups(plugin):
    """[(heading, [(description, [keys])])] of the live keyboard."""
    keys = {}
    for gesture, script in plugin._FEATURE_GESTURES.items():
        keys.setdefault(script[len("script_"):], []).append(key_text(gesture))
    text = {n[len("script_"):]: getattr(plugin, n).__doc__
            for n in dir(plugin) if n.startswith("script_")}
    # The key that turns the keyboard on is in no group: it is the first line.
    toggle = [key_text(g) for g in plugin.script_togglePlayMode.gestures]
    groups, done = [], {"togglePlayMode"}
    for title, names in plugin._command_groups():
        rows = [(text[n], keys.get(n, [])) for n in names.split()]
        done.update(names.split())
        groups.append((title.rstrip(":"), rows))
    groups.insert(0, ("", [(text["togglePlayMode"], toggle)]))
    left = [n for n in text if n not in done]
    groups.append((None, sorted((text[n], keys.get(n, [])) for n in left)))
    return groups


def studio_groups(commands):
    """[(menu, [(name, key or "", explanation)])] of the studio window."""
    names, groups = commands.menu_names(), []
    for c in commands.table():
        if not groups or groups[-1][0] != names[c.menu]:
            groups.append((names[c.menu], []))
        groups[-1][1].append((c.name, key_text(c.key) if c.key else "", c.help))
    return groups


def _translator(lang):
    if lang == "en":
        return lambda text: text
    with open(os.path.join(ROOT, *(CATALOGUE % lang).split("/")), "rb") as fp:
        return gettext.GNUTranslations(fp).gettext


def _table(head, rows):
    """The first cell of a row is its heading, so that a screen reader names the
    command while one moves down the column of keys."""
    out = ["<table>", "<thead><tr>%s</tr></thead>" % "".join(
        '<th scope="col">%s</th>' % html.escape(h) for h in head), "<tbody>"]
    for row in rows:
        out.append('<tr><th scope="row">%s</th>%s</tr>' % (
            row[0], "".join("<td>%s</td>" % c for c in row[1:])))
    return out + ["</tbody>", "</table>"]


def _keys(keys, word):
    return " / ".join('<kbd dir="ltr">%s</kbd>' % html.escape(k) for k in keys) or word["none"]


def live_html(plugin, lang="en"):
    t, word, out = _translator(lang), WORDS[lang], []
    for title, rows in live_groups(plugin):
        if title is None:
            title = word["other"]
        elif title:
            title = t(title + ":").rstrip(":")
        if title:
            out.append("<h4>%s</h4>" % html.escape(title))
        out += _table((word["command"], word["key"]), [
            (html.escape(t(text), False), _keys(keys, word)) for text, keys in rows])
    return "\n".join(out)


def studio_html(commands, lang="en"):
    t, word, out = _translator(lang), WORDS[lang], []
    for menu, rows in studio_groups(commands):
        out.append("<h4>%s</h4>" % html.escape(re.sub(r"\(&\w\)|&", "", t(menu)).strip()))
        out += _table((word["command"], word["key"], word["does"]), [
            (html.escape(t(name), False), _keys([key] if key else [], word),
             html.escape(t(text), False)) for name, key, text in rows])
    return "\n".join(out)


def filled(text, plugin, commands, lang):
    """The manual's text with its tables up to date."""
    for name, made in (("live", lambda: live_html(plugin, lang)),
                       ("studio", lambda: studio_html(commands, lang))):
        begin, end = "<!-- keys:%s -->" % name, "<!-- /keys:%s -->" % name
        if begin in text and end in text:
            head, rest = text.split(begin, 1)
            text = "%s%s\n%s\n%s%s" % (head, begin, made(), end, rest.split(end, 1)[1])
    return text


def main(argv):
    plugin, commands = _add_on()
    stale = 0
    for lang, rel in sorted(MANUALS.items()):
        path = os.path.join(ROOT, *rel.split("/"))
        with open(path, encoding="utf-8", newline="") as fp:
            old = fp.read()
        new = filled(old, plugin, commands, lang)
        if new == old:
            continue
        stale += 1
        if "--write" in argv:
            with open(path, "w", encoding="utf-8", newline="") as fp:
                fp.write(new)
        print(rel, "written" if "--write" in argv else "is out of date")
    plugin.terminate()
    return 1 if stale and "--write" not in argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
