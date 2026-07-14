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
plugin under globalPlugins/. This script assembles exactly that, after checking
that every Python file compiles and that the expected files are present.

The add-on metadata (name, version, author, tested NVDA versions) is read from
manifest.ini. buildVars.py carries the same values for the standard NVDA add-on
template; the two are kept in step by hand.
"""

import ast
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
ADDON_DIR = "globalPlugins/maqamKeyboard"


def read_manifest_version():
    """Read the add-on version from manifest.ini."""
    manifest = os.path.join(ROOT, "manifest.ini")
    with open(manifest, "r", encoding="utf-8") as f:
        text = f.read()
    m = re.search(r'version\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("Could not find version in manifest.ini")
    return m.group(1)


def gather_files():
    """The exact list of files that go into the add-on, in a stable order.

    Everything under globalPlugins/maqamKeyboard is included (all .py plus the
    web page and the bundled soundfont), together with the manifest, licence,
    the compiled+source translation, and the HTML documentation.
    """
    files = ["manifest.ini", "LICENSE"]

    # every python module in the plugin directory
    plugin_abs = os.path.join(ROOT, ADDON_DIR)
    py = sorted(
        ADDON_DIR + "/" + n
        for n in os.listdir(plugin_abs)
        if n.endswith(".py")
    )
    files.extend(py)

    # data files shipped inside the plugin
    for rel in [
        ADDON_DIR + "/web/maqam.html",
        ADDON_DIR + "/soundfonts/maqam_gm.sf2",
    ]:
        if os.path.exists(os.path.join(ROOT, rel)):
            files.append(rel)

    # translations: the compiled catalogue, its source, and the per-language
    # manifest that gives NVDA's add-on store a translated summary/description.
    for rel in [
        "locale/ar/LC_MESSAGES/nvda.po",
        "locale/ar/LC_MESSAGES/nvda.mo",
        "locale/ar/manifest.ini",
    ]:
        if os.path.exists(os.path.join(ROOT, rel)):
            files.append(rel)

    # documentation (both languages, manual + mqm guide)
    for rel in [
        "doc/en/readme.html",
        "doc/ar/readme.html",
        "doc/en/mqm-guide.html",
        "doc/ar/mqm-guide.html",
    ]:
        if os.path.exists(os.path.join(ROOT, rel)):
            files.append(rel)

    return files


def validate(files):
    """Compile every Python file and confirm each listed file exists."""
    missing = [f for f in files if not os.path.exists(os.path.join(ROOT, f))]
    if missing:
        raise SystemExit("Missing files:\n  " + "\n  ".join(missing))

    for f in files:
        if f.endswith(".py"):
            path = os.path.join(ROOT, f)
            with open(path, "r", encoding="utf-8") as fh:
                src = fh.read()
            try:
                ast.parse(src)
            except SyntaxError as e:
                raise SystemExit("Syntax error in %s: %s" % (f, e))


def build_addon(version, files):
    """Write the .nvda-addon (a zip with manifest.ini at the root)."""
    out = os.path.join(ROOT, "Maqamusic-%s.nvda-addon" % version)
    if os.path.exists(out):
        os.remove(out)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(os.path.join(ROOT, f), f)
    # verify the archive
    with zipfile.ZipFile(out) as z:
        if z.testzip() is not None:
            raise SystemExit("Built archive is corrupt")
        for n in z.namelist():
            if n.endswith(".py"):
                ast.parse(z.read(n).decode("utf-8"))
    return out


def build_source_zip(version):
    """Write a source archive of the tracked project files."""
    out = os.path.join(ROOT, "Maqamusic-%s-source.zip" % version)
    if os.path.exists(out):
        os.remove(out)
    include_top = [
        "manifest.ini", "LICENSE", "README.md", "buildVars.py",
        "build.py", ".gitignore",
    ]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in include_top:
            p = os.path.join(ROOT, name)
            if os.path.exists(p):
                z.write(p, name)
        for sub in ["globalPlugins", "locale", "doc"]:
            base = os.path.join(ROOT, sub)
            for dirpath, dirnames, filenames in os.walk(base):
                if "__pycache__" in dirpath:
                    continue
                for fn in filenames:
                    if fn.endswith(".pyc"):
                        continue
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, ROOT)
                    z.write(full, rel)
    return out


def main():
    version = read_manifest_version()
    files = gather_files()
    validate(files)
    addon = build_addon(version, files)
    src = build_source_zip(version)

    n_py = sum(1 for f in files if f.endswith(".py"))
    size_mb = os.path.getsize(addon) / 1_000_000.0
    print("Built %s" % os.path.basename(addon))
    print("  %d files (%d Python modules), %.2f MB" % (len(files), n_py, size_mb))
    print("Built %s" % os.path.basename(src))
    print("\nInstall the .nvda-addon in NVDA (Tools -> Add-on store -> "
          "Install from external source), then restart NVDA.")


if __name__ == "__main__":
    main()
