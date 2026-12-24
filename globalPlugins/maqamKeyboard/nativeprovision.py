# -*- coding: UTF-8 -*-
"""Provisioning for Maqamusic's optional native libraries.

Maqamusic can hand its heavy audio work to two mature native libraries when the
user chooses to install them:

  * FluidSynth (LGPL) — SoundFont playback with correct looping, real SF2
    envelopes/filters, and a master gain that takes effect everywhere. This is
    what makes the built-in SoundFont engine ROCK-SOLID: when it is present,
    Maqamusic routes SoundFont playback through it, and the faint loop-point
    click and the sluggish master-volume of the pure-Python path both disappear.

  * BASS + BASSMIDI + BASS_VST (proprietary, free for non-commercial use) — the
    engine behind the VST instrument support, so a blind musician can load and
    play real third-party instruments with their parameters exposed as readable
    text.

WHY WE DO NOT SHIP THESE INSIDE THE ADD-ON
------------------------------------------
It is tempting to just drop the DLLs into the package and be done. We do not,
for two reasons that are not negotiable:

  1. Licensing. Maqamusic is GPL-2. BASS is proprietary and must NOT be
     redistributed inside a GPL work. FluidSynth is LGPL, and its own licensing
     guidance is satisfied specifically by the user being able to replace the
     DLL independently — i.e. by our loading a separately-supplied DLL at run
     time, exactly as we do, rather than bundling it.

  2. Size and bitness. These are large binaries with their own dependency chains
     (glib for FluidSynth; the right 32/64-bit build for BASS). Shipping one
     fixed set would be wrong for half the users.

So instead this module makes INSTALLING them a one-step, fully accessible
operation: it tells the user exactly which files to fetch, from where, opens the
right page, and — once the files are in their Downloads folder — moves them into
place for them and verifies them. That is the closest thing to "shipping them
inside the add-on" that is both legal and correct, and from the user's chair it
feels like a single "set up better sound" button.

If a distributor legitimately can ship the binaries (their own build, their own
licence terms), dropping the DLLs into the package's ``native`` folder is all
that is needed: everything here and in fluidsynth.py / nativehost.py finds them
automatically. See PACKAGING_NATIVE below.
"""

import os
import shutil

try:
    from nativehost import dll_bitness
except Exception:
    from .nativehost import dll_bitness


# ---------------------------------------------------------------------------
# The files we care about, grouped by the capability they unlock
# ---------------------------------------------------------------------------

# FluidSynth: one primary DLL plus its dependency DLLs, which vary by build. We
# match the primary by prefix so any of libfluidsynth-3 / -2 counts, and we sweep
# every other .dll that ships beside it into native/ too (glib, intl, etc.).
FLUID_PRIMARY = ("libfluidsynth-3.dll", "libfluidsynth-2.dll",
                 "libfluidsynth.dll", "fluidsynth.dll")

# BASS stack: the core plus the two add-ons Maqamusic uses.
BASS_FILES = ("bass.dll", "bassmidi.dll", "bass_vst.dll")


CAPABILITIES = {
    "fluidsynth": {
        "title": "FluidSynth — better, rock-solid SoundFont sound",
        "primary": FLUID_PRIMARY,
        "page": "https://github.com/FluidSynth/fluidsynth/releases",
        "what": ("Download the newest Windows 64-bit archive (its name looks "
                 "like fluidsynth-2.x.x-win10-x64.zip). Open it and look in its "
                 "bin folder: copy libfluidsynth-3.dll AND every other .dll "
                 "beside it (they are FluidSynth's own dependencies) into your "
                 "Downloads folder, then let Maqamusic install them."),
        "licence": "LGPL-2.1 — free and open source.",
    },
    "bass": {
        "title": "BASS — VST instruments and ultra-low-latency playback",
        "primary": ("bass.dll",),
        "extra": ("bassmidi.dll", "bass_vst.dll"),
        "pages": (
            ("BASS core (bass.dll)", "https://www.un4seen.com/bass.html"),
            ("BASSMIDI add-on (bassmidi.dll)",
             "https://www.un4seen.com/"),
            ("BASS_VST (bass_vst.dll)",
             "https://github.com/Falcosoft/BASS_VST/releases"),
        ),
        "what": ("Download the 64-bit bass.dll, bassmidi.dll and bass_vst.dll "
                 "into your Downloads folder, then let Maqamusic install them. "
                 "BASS is free for non-commercial use."),
        "licence": ("BASS is proprietary and free for non-commercial use; "
                    "BASS_VST is open source."),
    },
}


def native_dir(base_dir=None, create=False, subdir="native"):
    """The add-on's DLL folder. subdir is "native" for the 64-bit set or
    "native32" for the 32-bit set (used by the 32-bit VST helper)."""
    here = base_dir or os.path.dirname(os.path.abspath(__file__))
    d = os.path.join(here, subdir)
    if create:
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
    return d


def _first_present(folder, names):
    for n in names:
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            return p
    return None


def status(base_dir=None, extra_dirs=None):
    """What is installed right now, as plain data a screen reader can read.

    Returns a dict:
        {
          "native_dir": <path>,
          "fluidsynth": {"present": bool, "path": <path or "">},
          "bass":       {"present": bool, "have": [names...], "missing": [...]},
        }
    """
    dirs = [native_dir(base_dir)]
    if extra_dirs:
        dirs.extend([d for d in extra_dirs if d])

    fl_path = ""
    for d in dirs:
        if not os.path.isdir(d):
            continue
        p = _first_present(d, FLUID_PRIMARY)
        if p:
            fl_path = p
            break

    have, missing = [], []
    for name in BASS_FILES:
        found = False
        for d in dirs:
            if os.path.isdir(d) and os.path.isfile(os.path.join(d, name)):
                found = True
                break
        (have if found else missing).append(name)

    return {
        "native_dir": native_dir(base_dir),
        "fluidsynth": {"present": bool(fl_path), "path": fl_path},
        "bass": {"present": ("bass.dll" in have), "have": have,
                 "missing": missing},
    }


def _downloads_dirs():
    """Best guesses for where a browser drops downloads, most likely first."""
    out = []
    home = os.path.expanduser("~")
    for c in (os.path.join(home, "Downloads"),
              os.environ.get("USERPROFILE", "") and
              os.path.join(os.environ["USERPROFILE"], "Downloads")):
        # never the whole home folder: it holds other programs' DLLs of the same
        # names, and copying one of those breaks the sound
        if c and c not in out and os.path.isdir(c):
            out.append(c)
    return out


def _is_wanted_dll(filename):
    """True if this DLL is one we know how to place (a primary, a dependency of
    FluidSynth, or a BASS file). We accept every DLL that sits beside a
    FluidSynth build, because its dependency DLLs are named unpredictably."""
    low = filename.lower()
    if not low.endswith(".dll"):
        return False
    if low in {n.lower() for n in BASS_FILES}:
        return True
    if low in {n.lower() for n in FLUID_PRIMARY}:
        return True
    # FluidSynth dependency DLLs typically start with one of these
    for pref in ("libglib", "libgobject", "libgthread", "libintl", "libiconv",
                 "libwinpthread", "libgomp", "libsndfile", "libinstpatch",
                 "libgcc", "libstdc", "libgmodule", "libpcre", "libffi",
                 "zlib", "libspeex", "libogg", "libvorbis", "libflac",
                 "libmp3lame", "libopus", "libreadline", "libsystemd"):
        if low.startswith(pref):
            return True
    # A few FluidSynth dependencies don't use a "lib" prefix. Newer builds ship
    # SDL3 as the audio backend and sndfile for sample formats; older/other
    # builds may use these names too. Match them exactly.
    if low in {"sdl3.dll", "sdl2.dll", "sndfile.dll", "libsndfile-1.dll",
               "glib-2.0-0.dll", "intl.dll", "pthreadvc2.dll",
               "pthreadgc2.dll"}:
        return True
    return False


def install_from(folder, base_dir=None, want=None, subdir="native"):
    """Copy the native DLLs found in ``folder`` into the add-on's DLL folder.

    ``want`` may be "fluidsynth", "bass", or None (both). ``subdir`` is "native"
    (64-bit) or "native32" (32-bit BASS for the 32-bit VST helper). Returns:
        {"installed": [names], "skipped": [names], "error": str}
    """
    result = {"installed": [], "skipped": [], "error": ""}
    if not folder or not os.path.isdir(folder):
        result["error"] = "That folder does not exist."
        return result
    dest = native_dir(base_dir, create=True, subdir=subdir)
    if not os.path.isdir(dest):
        result["error"] = "Could not create the add-on's native folder."
        return result

    if want == "fluidsynth":
        allow = None  # accept any FluidSynth-ish DLL (handled by _is_wanted_dll)
        only = "fluid"
    elif want == "bass":
        allow = {n.lower() for n in BASS_FILES}
        only = "bass"
    else:
        allow = None
        only = None

    # a DLL of the wrong kind would replace a working one and stop the sound
    want_bits = 32 if subdir == "native32" else 64

    # Walk shallowly: users often extract into a nested "bin" folder.
    for root, dirs, files in os.walk(folder):
        if root[len(folder):].count(os.sep) > 3:
            dirs[:] = []
            continue
        for fn in files:
            if not _is_wanted_dll(fn):
                continue
            low = fn.lower()
            if only == "bass" and low not in allow:
                continue
            if only == "fluid" and low in {n.lower() for n in BASS_FILES}:
                continue
            if low not in {n.lower() for n in BASS_FILES} and \
                    _first_present(root, FLUID_PRIMARY) is None:
                continue        # another program's copy, not FluidSynth's
            src = os.path.join(root, fn)
            dst = os.path.join(dest, fn)
            if dll_bitness(src) != want_bits:
                result["skipped"].append("%s (not a %d-bit file)" % (fn, want_bits))
                continue
            try:
                # don't clobber a newer copy with an identical one needlessly,
                # but always refresh so a re-run repairs a broken file
                shutil.copy2(src, dst)
                result["installed"].append(fn)
            except Exception as e:
                result["skipped"].append("%s (%s)" % (fn, e))
    # de-duplicate while keeping order
    seen = set()
    result["installed"] = [x for x in result["installed"]
                           if not (x in seen or seen.add(x))]
    if not result["installed"] and not result["error"]:
        if result["skipped"]:
            result["error"] = "Nothing was installed. " + ", ".join(result["skipped"])
        else:
            result["error"] = ("No FluidSynth or BASS DLLs were found in that "
                                "folder. Make sure you extracted the downloaded "
                                "archive first.")
    return result


def auto_install(base_dir=None, want=None, subdir="native"):
    """Try to install straight from the user's Downloads folder without asking
    them to locate anything. Returns the same dict as install_from, plus a
    ``from`` key naming the folder we used."""
    for d in _downloads_dirs():
        r = install_from(d, base_dir=base_dir, want=want, subdir=subdir)
        if r.get("installed") or r.get("skipped"):
            r["from"] = d
            return r
    return {"installed": [], "skipped": [], "from": "",
            "error": ("Nothing to install was found in your Downloads folder. "
                      "Download the files first, or choose the folder yourself.")}


def status_lines(base_dir=None, extra_dirs=None):
    """A human-readable, screen-reader-friendly report of what's installed."""
    st = status(base_dir, extra_dirs)
    lines = ["Native audio libraries:", ""]
    fl = st["fluidsynth"]
    if fl["present"]:
        lines.append("FluidSynth: installed (%s)."
                     % os.path.basename(fl["path"]))
        lines.append("  SoundFont playback will use FluidSynth automatically, "
                     "which removes the loop-point click and makes the master "
                     "volume instant.")
    else:
        lines.append("FluidSynth: not installed.")
        lines.append("  " + CAPABILITIES["fluidsynth"]["what"])
        lines.append("  Get it from: " + CAPABILITIES["fluidsynth"]["page"])
    lines.append("")
    bs = st["bass"]
    if bs["have"]:
        lines.append("BASS: installed (%s)." % ", ".join(bs["have"]))
        if bs["missing"]:
            lines.append("  Still missing for full VST support: "
                         + ", ".join(bs["missing"]))
    else:
        lines.append("BASS (for VST instruments): not installed.")
        lines.append("  " + CAPABILITIES["bass"]["what"])
        for label, url in CAPABILITIES["bass"]["pages"]:
            lines.append("  %s: %s" % (label, url))
    lines.append("")
    lines.append("Everything in Maqamusic works without these; they are pure "
                 "upgrades. Maqamusic never downloads anything by itself. If a "
                 "library is missing, you supply the file and Maqamusic puts it "
                 "in place for you; if it is already installed, there is nothing "
                 "to do.")
    lines.append("")
    lines.append("Files live in: " + st["native_dir"])
    return lines


PACKAGING_NATIVE = """To ship the native libraries with Maqamusic (only if you
have the right to redistribute them):

  Create a folder called "native" inside globalPlugins/maqamKeyboard/ and place
  in it:
    - libfluidsynth-3.dll and all the .dll dependencies from its bin folder
    - bass.dll, bassmidi.dll, bass_vst.dll  (64-bit builds)

  Everything is discovered automatically at run time. The stock add-on ships an
  empty native/ folder with a README so the location is obvious.
"""
