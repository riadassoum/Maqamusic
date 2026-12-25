#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build the Maqamusic NVDA add-on.

This is a dependency-free packager: it needs only Python 3's standard library —
no SCons, no compiler, no third-party modules — so anyone (or a CI runner) can
build the add-on with a single command:

    python3 build.py

It produces, in the project root:
    Maqamusic-<version>.nvda-addon   (the installable add-on: a renamed zip)
    Maqamusic-<version>-source.zip   (a source archive)

An .nvda-addon file is just a zip with a manifest.ini at its root and the
plugin under globalPlugins/. The whole plugin folder is packed. The build stops
with a message when a file the add-on needs is missing, when a file it does not
recognise is lying in the plugin folder, or when the version numbers disagree.
The same sources always give the same zip, byte for byte.

From version 4.0 the sound engine programs (engine/*.exe) and the studio are
required; they are packed as soon as they are there.
"""

import ast
import os
import re
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
ADDON_DIR = "globalPlugins/maqamKeyboard"

# Everything outside the plugin folder that goes into the add-on.
TOP_FILES = [
    "manifest.ini", "LICENSE", "THIRD_PARTY_LICENSES.txt",
    "locale/ar/manifest.ini",
    "locale/ar/LC_MESSAGES/nvda.po", "locale/ar/LC_MESSAGES/nvda.mo",
    "doc/en/readme.html", "doc/ar/readme.html",
    "doc/en/mqm-guide.html", "doc/ar/mqm-guide.html",
]

# Files inside the plugin folder that must be there. A missing Python module
# shows itself at once; a missing DLL only shows on a user's machine.
REQUIRED = [
    "__init__.py", "web/maqam.html", "soundfonts/maqam_gm.sf2",
    "vst/README.txt",
    "native/README.txt", "native/bass.dll", "native/bassmidi.dll",
    "native/bass_vst.dll", "native/libfluidsynth-3.dll", "native/SDL3.dll",
    "native/libglib-2.0-0.dll", "native/libgobject-2.0-0.dll",
    "native/libgthread-2.0-0.dll", "native/libintl-8.dll", "native/sndfile.dll",
    "native32/README.txt", "native32/bass.dll", "native32/bassmidi.dll",
    "native32/bass_vst.dll",
    "python32/python.exe", "python32/pythonw.exe", "python32/python3.dll",
    "python32/python313.dll", "python32/python313.zip",
    "python32/python313._pth", "python32/vcruntime140.dll",
    "python32/_ctypes.pyd", "python32/libffi-8.dll", "python32/LICENSE.txt",
]
REQUIRED_FROM_4 = [
    "enginelink.py", "engine/maqamengine.exe", "engine/maqamengine32.exe",
    "engine/violin/violin.flac", "engine/violin/violin.json",
    "studio/__init__.py", "studio/window.py",
]

# What may lie in the plugin folder; anything else is refused by name.
KNOWN_TYPES = (".py", ".html", ".sf2", ".txt", ".json", ".dll", ".exe", ".pyd",
               ".zip", ".cat", "._pth", ".flac")

IGNORED_DIRS = {"__pycache__", ".git", ".pytest_cache", "tests"}


def _path(rel):
    return os.path.join(ROOT, *rel.split("/"))


def _read(rel):
    with open(_path(rel), "r", encoding="utf-8") as f:
        return f.read()


def walk(rel_dir, ignored=IGNORED_DIRS):
    """Every file under rel_dir as a sorted list of '/'-separated paths."""
    found = []
    for dirpath, dirnames, filenames in os.walk(_path(rel_dir)):
        dirnames[:] = [d for d in dirnames if d not in ignored]
        for fn in filenames:
            if not fn.endswith((".pyc", ".pyo")):
                rel = os.path.relpath(os.path.join(dirpath, fn), ROOT)
                found.append(rel.replace(os.sep, "/"))
    return sorted(found)


def read_manifest(rel="manifest.ini"):
    """The key = value pairs of an NVDA manifest, as text."""
    out = {}
    pattern = r'^(\w+)[ \t]*=[ \t]*(?:"""(.*?)"""|"([^"\n]*)"|([^\n]*))'
    for m in re.finditer(pattern, _read(rel), re.M | re.S):
        out[m.group(1)] = next(g for g in m.groups()[1:] if g is not None).strip()
    return out


def read_manifest_version():
    """Read the add-on version from manifest.ini."""
    version = read_manifest().get("version")
    if not version:
        raise SystemExit("Could not find version in manifest.ini")
    return version


def read_build_vars():
    """addon_info from buildVars.py, without running the file."""
    for node in ast.parse(_read("buildVars.py")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "addon_info":
            return ast.literal_eval(node.value)
    raise SystemExit("Could not find addon_info in buildVars.py")


def check_metadata():
    """manifest.ini, buildVars.py and the Arabic manifest must tell one story."""
    manifest = read_manifest()
    info = read_build_vars()
    wrong = []
    for key, var in [
        ("name", "addon_name"), ("summary", "addon_summary"),
        ("description", "addon_description"), ("version", "addon_version"),
        ("author", "addon_author"), ("url", "addon_url"),
        ("docFileName", "addon_docFileName"),
        ("minimumNVDAVersion", "addon_minimumNVDAVersion"),
        ("lastTestedNVDAVersion", "addon_lastTestedNVDAVersion"),
        ("updateChannel", "addon_updateChannel"),
    ]:
        if manifest.get(key) != str(info.get(var)):
            wrong.append("%s: manifest.ini has %r, buildVars.py has %r"
                         % (key, manifest.get(key), info.get(var)))
    if not re.match(r"^\d+(\.\d+){1,2}$", manifest.get("version", "")):
        wrong.append("version %r is not a number like 4.0 or 4.0.1"
                     % manifest.get("version"))
    for key in ("minimumNVDAVersion", "lastTestedNVDAVersion"):
        if not re.match(r"^\d{4}\.\d(\.\d+)?$", manifest.get(key, "")):
            wrong.append("%s %r is not an NVDA version" % (key, manifest.get(key)))
    # NVDA takes only the summary and description from a translated manifest; a
    # version there is unusual, but must not be a stale one
    arabic = read_manifest("locale/ar/manifest.ini")
    for key in ("summary", "description"):
        if not arabic.get(key):
            wrong.append("locale/ar/manifest.ini has no %s" % key)
    if arabic.get("version", manifest.get("version")) != manifest.get("version"):
        wrong.append("locale/ar/manifest.ini has version %r" % arabic["version"])
    if wrong:
        raise SystemExit("The add-on's details disagree:\n  " + "\n  ".join(wrong))
    return manifest["version"]


def gather_files(version=None):
    """The exact list of files that go into the add-on, in a stable order."""
    version = version or read_manifest_version()
    required = list(REQUIRED)
    if int(version.split(".")[0]) >= 4:
        required += REQUIRED_FROM_4
    needed = TOP_FILES + [ADDON_DIR + "/" + r for r in required]
    missing = [f for f in needed if not os.path.isfile(_path(f))
               or os.path.getsize(_path(f)) == 0 and not f.endswith("__init__.py")]
    if missing:
        raise SystemExit("Missing or empty files:\n  " + "\n  ".join(missing))

    plugin = walk(ADDON_DIR)
    strange = [f for f in plugin if not f.endswith(KNOWN_TYPES)
               or os.path.basename(f).startswith(".")]
    if strange:
        raise SystemExit("Files that do not belong in the add-on (remove them, or "
                         "add their type to KNOWN_TYPES):\n  " + "\n  ".join(strange))
    return TOP_FILES + plugin


def check_engine():
    """The engine programs must come from the sources they are released with."""
    if not os.path.isfile(_path("engine/CMakeLists.txt")):
        return
    sys.path.insert(0, _path("tools"))
    try:
        import engine_source
    finally:
        sys.path.pop(0)
    wrong = engine_source.stale(ROOT)
    if wrong:
        raise SystemExit("The engine programs are older than their sources; run "
                         "engine/build.sh:\n  " + "\n  ".join(wrong))


def validate(files):
    """Compile every Python file."""
    for f in files:
        if f.endswith(".py"):
            try:
                ast.parse(_read(f))
            except SyntaxError as e:
                raise SystemExit("Syntax error in %s: %s" % (f, e))


def write_zip(out, files):
    """Write files into a zip that depends on their contents only: fixed order,
    dates and permissions, whatever machine it is built on."""
    # SOURCE_DATE_EPOCH is the usual way to give a build a date; a zip cannot
    # hold one before 1980
    epoch = max(int(os.environ.get("SOURCE_DATE_EPOCH", 0)), 315532800)
    date = time.gmtime(epoch)[:6]
    tmp = out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            info = zipfile.ZipInfo(f, date)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(_path(f), "rb") as fh:
                z.writestr(info, fh.read())
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() is not None or z.namelist() != list(files):
            raise SystemExit("Built archive is corrupt: %s" % out)
    # only a finished archive ever carries the real name
    os.replace(tmp, out)
    return out


def build_addon(version, files):
    """Write the .nvda-addon (a zip with manifest.ini at the root)."""
    return write_zip(os.path.join(ROOT, "Maqamusic-%s.nvda-addon" % version), files)


def build_source_zip(version):
    """Write a source archive: everything needed to build the add-on again."""
    files = [f for f in ["manifest.ini", "LICENSE", "THIRD_PARTY_LICENSES.txt",
                         "README.md", "CHANGELOG.md", "buildVars.py", "build.py",
                         ".gitignore"] if os.path.isfile(_path(f))]
    ignored = IGNORED_DIRS - {"tests"}
    for sub in ["globalPlugins", "locale", "doc", "engine", "tools", "tests"]:
        # compiled leftovers of the engine live in engine/build*
        files += [f for f in walk(sub, ignored)
                  if not re.match(r"engine/build[^/]*/", f)]
    return write_zip(os.path.join(ROOT, "Maqamusic-%s-source.zip" % version), files)


def main():
    version = check_metadata()
    files = gather_files(version)
    check_engine()
    validate(files)
    addon = build_addon(version, files)
    src = build_source_zip(version)

    n_py = sum(1 for f in files if f.endswith(".py"))
    size_mb = os.path.getsize(addon) / 1_000_000.0
    print("Built %s" % os.path.basename(addon))
    print("  %d files (%d Python modules), %.2f MB" % (len(files), n_py, size_mb))
    if not any("/engine/" in f for f in files):
        print("  NOTE: the sound engine programs (engine/*.exe) are not in this build.")
    print("Built %s" % os.path.basename(src))
    print("\nInstall the .nvda-addon in NVDA (Tools -> Add-on store -> "
          "Install from external source), then restart NVDA.")


if __name__ == "__main__":
    main()
