# -*- coding: UTF-8 -*-
"""Export a maqam as Scala tuning files (.scl and .kbm).

Scala is the de-facto standard for exchanging microtonal scales between synths
and DAWs (Surge XT, Vital, Pianoteq, Zynaddsubfx and many more read it). Exporting
a maqam this way lets a player take the exact quarter-tone tuning they use in
Maqamusic into any other tool.

.scl  — the scale: a count of notes, then one pitch per line as CENTS above the
        tonic, ending on the octave (1200.0).
.kbm  — the keyboard map: which MIDI key is the tonic, its reference frequency,
        and how the scale degrees map onto the keys.

Both are plain text, so this needs no external library. The format is defined by
Manuel Op de Coul's Scala; we follow it exactly.
"""


def scale_cents(active_degrees):
    """Given a maqam's degree cents (e.g. [0,200,350,500,700,900,1050]), return
    the Scala pitch list: each degree after the tonic, then the octave. Scala
    lists pitches ABOVE 1/1, so the opening 0 is dropped and 1200 is appended."""
    degs = [float(c) for c in active_degrees]
    # drop a leading 0 (the 1/1 tonic is implicit in Scala) and ensure the
    # octave is present exactly once at the end
    out = [c for c in degs if c > 0.0]
    if not out or abs(out[-1] - 1200.0) > 0.01:
        out.append(1200.0)
    return out


def build_scl(name, active_degrees, description=""):
    """Return the text of a .scl file for a maqam."""
    pitches = scale_cents(active_degrees)
    lines = []
    # Scala comment lines start with '!'
    lines.append("! %s.scl" % _safe(name))
    lines.append("!")
    desc = description or ("Maqam %s - exported from Maqamusic" % name)
    lines.append(desc)
    lines.append("%d" % len(pitches))
    lines.append("!")
    for c in pitches:
        # cents are written with a decimal point so Scala reads them as cents,
        # not as a ratio
        lines.append("%.4f" % c)
    return "\n".join(lines) + "\n"


def build_kbm(tonic_midi=60, ref_midi=60, ref_hz=261.626, scale_size=7,
              first_midi=0, last_midi=127):
    """Return the text of a .kbm keyboard map. Maps the scale so the tonic sits on
    `tonic_midi`, with `ref_hz` at `ref_midi` as the tuning reference. A linear
    map (degree i -> key i) is written, which is what almost every synth expects
    for a scale of this size."""
    lines = []
    lines.append("! Keyboard map exported from Maqamusic")
    lines.append("!")
    lines.append("! Size of map:")
    lines.append("%d" % scale_size)
    lines.append("! First MIDI note to retune:")
    lines.append("%d" % first_midi)
    lines.append("! Last MIDI note to retune:")
    lines.append("%d" % last_midi)
    lines.append("! Middle note (where the scale's 1/1 is placed):")
    lines.append("%d" % tonic_midi)
    lines.append("! Reference note for the frequency below:")
    lines.append("%d" % ref_midi)
    lines.append("! Reference frequency (Hz) for that note:")
    lines.append("%.6f" % ref_hz)
    lines.append("! Scale degree to consider as formal octave:")
    lines.append("%d" % scale_size)
    lines.append("! Mapping (one scale degree per line):")
    for i in range(scale_size):
        lines.append("%d" % i)
    return "\n".join(lines) + "\n"


def _safe(s):
    return "".join(c for c in s if c.isalnum() or c in " -_") .strip() or "maqam"


def export_maqam(path_scl, path_kbm, name, active_degrees, tonic_hz,
                 tonic_midi=60, description=""):
    """Write both files. Returns (ok, error)."""
    try:
        scl = build_scl(name, active_degrees, description)
        deg = [c for c in active_degrees]
        size = len([c for c in deg if c > 0.0]) + (0 if abs(deg[-1] - 1200.0) < 0.01 else 1)
        # scale_size counts the notes per octave in the .scl (which is what kbm
        # 'size' and 'octave degree' should match)
        size = len(scale_cents(active_degrees))
        kbm = build_kbm(tonic_midi=tonic_midi, ref_midi=tonic_midi,
                        ref_hz=float(tonic_hz), scale_size=size)
        with open(path_scl, "w", encoding="utf-8", newline="\n") as f:
            f.write(scl)
        with open(path_kbm, "w", encoding="utf-8", newline="\n") as f:
            f.write(kbm)
        return True, ""
    except Exception as e:
        return False, str(e)
