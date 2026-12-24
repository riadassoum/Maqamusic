# -*- coding: UTF-8 -*-
"""A browsable library of free VST instruments for Maqamusic.

Loading a VST is handled by nativehost.py (out of process, via BASS_VST). This
module is about the step before that: helping a blind musician FIND good, free
instruments, understand what each is, open its download page, and keep them all
in one tidy folder that Maqamusic scans by default.

Maqamusic bundles no plug-ins. Every instrument here is chosen because it is
free to download and useful for maqam / oriental / general music, and each entry
says plainly what it is and what its licence is. The user decides what to
install; Maqamusic only points the way and then keeps the folder organised.

The whole point, for a screen-reader user, is that a VST's own window is drawn
graphics they usually cannot read. Maqamusic sidesteps that entirely: you browse
this list as text, download from a real page, and once loaded the plug-in's
parameters come back as readable name/value pairs (see nativehost.vst_params).
"""

import os


# Each entry: (name, url, note, tags). "tags" is just to help searching/filtering.
INSTRUMENTS = [
    # ---- directly useful for maqam / oriental colours ----
    ("Spitfire LABS",
     "https://labs.spitfireaudio.com/",
     "A whole shelf of free, high-quality instruments (strings, choir, "
     "peculiar textures). Free with an account; superb quality. Some patches "
     "suit oriental music beautifully. VST3.",
     "free strings choir pads oriental"),
    ("Decent Sampler",
     "https://www.decentsamples.com/product/decent-sampler-plugin/",
     "A free sample-player plug-in. On its own it plays free .dspreset "
     "instrument packs — many oud, ney, qanun and percussion packs exist. The "
     "single most useful free host for oriental sample libraries.",
     "free sampler oud ney qanun percussion oriental"),
    ("Sforzando (SFZ player)",
     "https://www.plogue.com/products/sforzando.html",
     "A free, rock-solid SFZ sample player. Loads the huge world of free SFZ "
     "instruments, including Middle-Eastern ones. Pairs well with free SFZ oud "
     "and qanun sets.",
     "free sfz sampler oud qanun oriental"),
    ("VSCO 2 Community Edition",
     "https://vis.versilstudios.com/vsco-community.html",
     "A free orchestral library with a free player. Solid strings, winds and "
     "percussion for arranging around a maqam line. Public-domain samples.",
     "free orchestra strings winds percussion"),

    # ---- excellent general free instruments ----
    ("Vital",
     "https://vital.audio/",
     "A superb free spectral-warping synthesizer. Deep, modern, and its free "
     "tier is very generous. Great for pads and basses under a maqam melody.",
     "free synth pads bass lead"),
    ("Surge XT",
     "https://surge-synthesizer.github.io/",
     "A powerful, fully free and open-source synthesizer with a big preset "
     "library. Open source (GPL). Reliable and CPU-friendly.",
     "free open-source synth"),
    ("Dexed",
     "https://asb2m10.github.io/dexed/",
     "A free, open-source FM synth (a DX7 in a plug-in). Bell, reed and metallic "
     "tones that sit interestingly against oriental scales. Open source.",
     "free open-source fm synth"),
    ("TAL-NoiseMaker",
     "https://tal-software.com/products/tal-noisemaker",
     "A free classic-style virtual-analogue synth. Easy, warm, dependable — a "
     "good first synth to try with Maqamusic.",
     "free synth analogue"),
    ("OB-Xd",
     "https://www.discodsp.com/obxd/",
     "A free emulation of a classic analogue polysynth. Lush and free. Good for "
     "warm chord beds.",
     "free synth analogue poly"),
    ("Piano: Neo-Piano / Keyzone Classic",
     "https://codex.pro/products/neo-piano/",
     "Free acoustic-piano instruments. A clean, free piano to accompany maqam "
     "lines. Free download.",
     "free piano keys"),
]


def library_lines():
    """The whole library as readable lines for a help/browse window."""
    out = ["Free VST instruments you can use with Maqamusic:", "",
           "Download any of these, put them in your Maqamusic VST folder, then "
           "load them from the native-audio menu. Maqamusic bundles none of "
           "them; each is free and you choose what to install.", ""]
    for name, url, note, _tags in INSTRUMENTS:
        out.append(name)
        out.append("  " + url)
        out.append("  " + note)
        out.append("")
    return out


def names():
    """Just the instrument names, for a selectable list dialog."""
    return [i[0] for i in INSTRUMENTS]


def entry(index):
    """(name, url, note, tags) for a chosen list row, or None."""
    if 0 <= index < len(INSTRUMENTS):
        return INSTRUMENTS[index]
    return None


def search(query):
    """Indices of instruments matching a free-text query over name/note/tags."""
    q = (query or "").strip().lower()
    if not q:
        return list(range(len(INSTRUMENTS)))
    hits = []
    for i, (name, _url, note, tags) in enumerate(INSTRUMENTS):
        hay = (name + " " + note + " " + tags).lower()
        if all(word in hay for word in q.split()):
            hits.append(i)
    return hits


# ---------------------------------------------------------------------------
# The user's own VST folder — where Maqamusic scans by default
# ---------------------------------------------------------------------------

def default_vst_dir(base_dir=None, create=False):
    """A stable, easy-to-find folder for the user's plug-ins, inside the add-on
    so it survives nowhere-else and is the default scan target.

    We deliberately keep it beside the add-on rather than in Program Files so a
    standard user account can always write to it."""
    here = base_dir or os.path.dirname(os.path.abspath(__file__))
    d = os.path.join(here, "vst")
    if create:
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
    return d


def install_plugins_from(folder, base_dir=None):
    """Copy any VST plug-in DLLs / .vst3 found in ``folder`` into the user's
    Maqamusic VST folder, so everything the user downloads ends up in one place
    that Maqamusic already scans.

    Returns {"installed": [names], "error": str}.
    """
    import shutil
    result = {"installed": [], "error": ""}
    if not folder or not os.path.isdir(folder):
        result["error"] = "That folder does not exist."
        return result
    dest = default_vst_dir(base_dir, create=True)
    for root, dirs, files in os.walk(folder):
        if root[len(folder):].count(os.sep) > 3:
            dirs[:] = []
            continue
        for fn in files:
            low = fn.lower()
            if low.endswith(".dll") or low.endswith(".vst3"):
                try:
                    shutil.copy2(os.path.join(root, fn),
                                 os.path.join(dest, fn))
                    result["installed"].append(fn)
                except Exception as e:
                    result["error"] = str(e)
    if not result["installed"] and not result["error"]:
        result["error"] = ("No plug-ins (.dll or .vst3) were found in that "
                            "folder.")
    return result
