# -*- coding: UTF-8 -*-
"""A folder of WAV files as one instrument: the note of each comes from its name
("Oud A#3 v2.wav", "nay_061.wav") or from the note stored inside it."""

import os
import re

from .model import Data, Item, Layer, Program, Sample, SoundSetError, Zone, _, damaged

_NOTE = re.compile(r"(?<![A-Za-z0-9])([A-Ga-g])(#|b|s)?(-1|[0-9])(?![0-9])")
_NUMBER = re.compile(r"(?<![A-Za-z0-9])(0?[0-9]{2}|1[01][0-9]|12[0-7])(?![0-9])")
_VEL = re.compile(r"(?i)(?<![A-Za-z])v(?:el)?[ _-]?([0-9]{1,3})(?![0-9])")
_STEP = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}


def read_wav(path, name=None):
    """Sample of a WAV file of 8, 16 or 24 bits; .root if it states its note."""
    label = os.path.basename(path)
    with Data(path) as d:
        riff, _n, wave = d.unpack("<4sI4s", 0)
        if riff != b"RIFF" or wave != b"WAVE":
            raise damaged(label)
        pos, fmt, data, loop, root = 12, None, None, None, None
        while pos + 8 <= d.size:
            tag, n = d.unpack("<4sI", pos)
            pos += 8
            if tag == b"fmt " and n >= 16:
                fmt = d.unpack("<HHIIHH", pos)
                if fmt[0] == 0xFFFE and n >= 26:
                    fmt = d.unpack("<H", pos + 24) + fmt[1:]
            elif tag == b"data" and data is None:
                data = (pos, min(n, d.size - pos))
            elif tag == b"smpl" and n >= 36:
                root = d.unpack("<I", pos + 12)[0]
                if d.unpack("<I", pos + 28)[0] and n >= 60:
                    a, b = d.unpack("<II", pos + 44)
                    loop = (a, b + 1)
            pos += n + (n & 1)
        if fmt is None or data is None:
            raise damaged(label)
        kind, chans, rate, _r, _b, bits = fmt
        if kind != 1 or bits not in (8, 16, 24) or chans not in (1, 2):
            # Translators: a WAV file in an unusual encoding
            raise SoundSetError(_("{name} is a kind of WAV file that cannot be used here. "
                                  "Save it as 16 or 24 bit PCM.").format(name=label), "unsupported")
        return Sample(path, data[0], data[1] // (chans * bits // 8), rate,
                      {8: "u8", 16: "s16le", 24: "s24le"}[bits], chans,
                      name or os.path.splitext(label)[0], loop, root if root and root < 128 else None)


def note_of(stem):
    """MIDI key named in a file name, middle C being C4; None if there is none."""
    found = _NOTE.findall(stem)
    if found:
        s, acc, octave = found[-1]
        k = _STEP[s.lower()] + {"#": 1, "s": 1, "b": -1}.get(acc, 0) + 12 * (int(octave) + 1)
        return k if 0 <= k <= 127 else None
    found = [int(x) for x in _NUMBER.findall(stem) if 12 <= int(x) <= 127]
    return found[-1] if found else None


def spread(entries):
    """[(root, velocity mark, sample)] -> zones that share out the keyboard: each
    velocity layer covers every key, each key plays its nearest sample."""
    layers = {}
    for root, vel, s in entries:
        layers.setdefault(vel, {}).setdefault(root, s)
    marks = sorted(layers)
    zones = []
    for i, mark in enumerate(marks):
        if marks[-1] > len(marks) and marks[-1] <= 127:     # real velocities, each the top of its layer
            lo = marks[i - 1] + 1 if i else 1
            hi = 127 if i == len(marks) - 1 else mark
        else:                                               # numbered layers
            lo, hi = 1 + 127 * i // len(marks), 127 * (i + 1) // len(marks)
        roots = sorted(layers[mark])
        for n, r in enumerate(roots):
            a = (roots[n - 1] + r) // 2 + 1 if n else 0
            b = (r + roots[n + 1]) // 2 if n + 1 < len(roots) else 127
            zones.append(Zone(layers[mark][r], a, b, r, lovel=lo, hivel=hi))
    return zones


def items(ctx, path, files):
    by_folder = {}
    for f in files:
        if f.lower().endswith(".wav"):
            by_folder.setdefault(os.path.dirname(f), []).append(f)
    out = []
    for folder, wavs in sorted(by_folder.items()):
        name = os.path.basename(folder.rstrip("/\\")) or folder

        def load(wavs=wavs, name=name):
            entries, loose, notes = [], [], []
            for w in wavs:
                try:
                    s = read_wav(w)
                except SoundSetError as e:
                    notes.append(str(e))
                    continue
                stem = os.path.splitext(os.path.basename(w))[0]
                v = _VEL.search(stem)
                root = note_of(_VEL.sub(" ", stem))
                root = s.root if root is None else root
                if root is None:
                    loose.append(s)
                else:
                    entries.append((root, int(v.group(1)) if v else 0, s))
            if entries:
                if loose:
                    # Translators: some WAV files do not say which note they are
                    notes.append(_("{n} files do not say which note they are and were left "
                                   "out.").format(n=len(loose)))
                return Program(name, [Layer(spread(entries))], notes=notes)
            # no notes anywhere: a drum kit, one sound a key from C2 up
            zones = [Zone(s, 36 + n, 36 + n, 36 + n, loop="one_shot")
                     for n, s in enumerate(loose[:92])]
            return Program(name, [Layer(zones)], kit=True, notes=notes)
        named = any(note_of(_VEL.sub(" ", os.path.splitext(os.path.basename(w))[0])) is not None
                    for w in wavs)
        out.append(Item("program" if named else "kit", name, "wav:" + ctx.rel(folder), load,
                        details=_("{n} samples").format(n=len(wavs))))
    return out
