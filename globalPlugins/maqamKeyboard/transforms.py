# -*- coding: utf-8 -*-
"""
transforms.py — musical operations on a Score (V3 BACKBONE, dormant).

A toolkit of transformations the version 3.0 editor and player will offer:
transpose, retune a performance onto a maqam, quantize timing, humanise, scale
tempo, build harmonies, and so on. Each works on the Score model (score.py) and
keeps quarter tones intact, so they apply equally to music from a MIDI file, a
live recording, or imported notation.

These are pure, well-defined functions — easy to test and combine — and they are
the building blocks a friendly editing UI sits on top of. None is exposed to the
user yet; this is groundwork for 3.0.

Highlights:
  * retune_to_maqam: snap every note to the nearest degree of a chosen maqam at a
    chosen tonic — turning an out-of-tune or equal-tempered line into a properly
    intoned maqam performance, quarter tones and all. This is something no
    ordinary MIDI tool can do.
  * transpose / transpose_diatonic: move music by semitones, or within a maqam's
    scale so it stays in the mode.
  * quantize / humanize / swing: clean up or loosen timing.
  * harmonize: add a drone or parallel line, idiomatic for maqam music.

Pure standard library; depends on score.py and maqamat.py.
"""

import random

try:
    import score as _score
    import maqamat as _maq
except Exception:                       # pragma: no cover
    from . import score as _score
    from . import maqamat as _maq


# ---------------------------------------------------------------------------
# Pitch transforms
# ---------------------------------------------------------------------------

def transpose(score, semitones, tracks=None):
    """Move every note (or only the given track indices) by a number of
    semitones. Quarter-tone offsets ride along unchanged."""
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            n.pitch_midi = max(0, min(127, n.pitch_midi + semitones))
    return score


def _maqam_degrees_cents(maqam):
    """The maqam's scale degrees as a sorted list of cents within one octave."""
    degs = _maq.active_degrees(maqam) if hasattr(_maq, "active_degrees") else maqam["deg"]
    return sorted(set(d % 1200 for d in degs))


def _nearest_scale_pitch(abs_cents, tonic_cents, degrees):
    """Given an absolute pitch in cents, the maqam tonic in cents, and the
    maqam's degree list, return the nearest in-scale absolute pitch in cents."""
    rel = (abs_cents - tonic_cents)
    octave = int(rel // 1200)
    within = rel - octave * 1200
    # candidate degrees in this octave and the neighbours, to handle wrap-around
    best = None
    best_d = None
    for oct_off in (-1, 0, 1):
        for deg in degrees:
            cand = (octave + oct_off) * 1200 + deg
            d = abs(cand - rel)
            if best is None or d < best_d:
                best = cand
                best_d = d
    return tonic_cents + best


def retune_to_maqam(score, maqam_name, tonic_midi, tracks=None):
    """Snap every note onto the nearest degree of `maqam_name` placed with its
    tonic at `tonic_midi`. Turns an equal-tempered or loosely-tuned line into a
    correctly intoned maqam performance — including the quarter tones.

    Returns the number of notes that were moved.
    """
    maqam = None
    for m in _maq.MAQAMS:
        if m["n"] == maqam_name:
            maqam = m
            break
    if maqam is None:
        return 0
    degrees = _maqam_degrees_cents(maqam)
    tonic_cents = tonic_midi * 100.0
    moved = 0
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            cur = n.pitch_midi * 100.0 + n.cents
            target = _nearest_scale_pitch(cur, tonic_cents, degrees)
            # Choose a key+cents spelling for this pitch that lands cents in
            # [-50, +50) so a quarter tone reads as "<natural> half-flat" (key on
            # the natural, minus 50) rather than "<flat> half-sharp". The pitch
            # is identical either way.
            new_key = int(round(target / 100.0))
            new_cents = target - new_key * 100.0
            if new_cents >= 50.0:
                new_key += 1
                new_cents -= 100.0
            elif new_cents < -50.0:
                new_key -= 1
                new_cents += 100.0
            if new_key != n.pitch_midi or abs(new_cents - n.cents) > 1:
                moved += 1
            n.pitch_midi = max(0, min(127, new_key))
            n.cents = new_cents
    return moved


def invert(score, axis_midi, tracks=None):
    """Mirror pitches around an axis (melodic inversion): a note `d` semitones
    above the axis becomes `d` below."""
    axis = axis_midi * 100.0
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            cur = n.pitch_midi * 100.0 + n.cents
            mirrored = 2 * axis - cur
            new_key = int(round(mirrored / 100.0))
            n.pitch_midi = max(0, min(127, new_key))
            n.cents = mirrored - new_key * 100.0
    return score


# ---------------------------------------------------------------------------
# Time transforms
# ---------------------------------------------------------------------------

def quantize(score, grid_ticks, strength=1.0, tracks=None):
    """Snap note starts toward a grid. strength 1.0 snaps fully; 0.5 moves them
    halfway (gentler, keeps some feel)."""
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            snapped = int(round(n.start / float(grid_ticks))) * grid_ticks
            n.start = int(n.start + (snapped - n.start) * strength)
        tr.sort()
    return score


def humanize(score, time_ticks=10, velocity=6, tracks=None, seed=None):
    """Add small random variations to timing and velocity so a mechanical
    sequence feels played by a person. Amounts are maxima in ticks / velocity."""
    rng = random.Random(seed)
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            n.start = max(0, n.start + rng.randint(-time_ticks, time_ticks))
            n.velocity = max(1, min(127, n.velocity + rng.randint(-velocity, velocity)))
        tr.sort()
    return score


def swing(score, grid_ticks, amount=0.33, tracks=None):
    """Apply a swing feel: delay the off-beat subdivisions. amount 0.33 is a
    typical light swing; 0.5 is a hard triplet swing."""
    delay = int(grid_ticks * amount)
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            # is this note on an off-beat (odd grid position)?
            pos = int(round(n.start / float(grid_ticks)))
            if pos % 2 == 1:
                n.start += delay
        tr.sort()
    return score


def scale_time(score, factor):
    """Stretch or compress the whole piece in time by a factor (2.0 = half
    speed, 0.5 = double speed). Tempo is unchanged; the notes themselves move."""
    for tr in score.tracks:
        for n in tr.notes:
            n.start = int(round(n.start * factor))
            n.duration = max(1, int(round(n.duration * factor)))
        tr.sort()
    return score


# ---------------------------------------------------------------------------
# Generative / harmony
# ---------------------------------------------------------------------------

def _remove_tracks_named(score, name):
    """Remove every track whose name matches (used so re-applying an effect that
    adds a labelled track — drone, harmony, echo — replaces the old one instead
    of stacking another on top)."""
    removed = 0
    kept = []
    for tr in score.tracks:
        if getattr(tr, "name", "") == name:
            removed += 1
        else:
            kept.append(tr)
    score.tracks = kept
    return removed


def add_drone(score, tonic_midi, also_fifth=True, velocity=55):
    """Add a held drone (ison) on the tonic — and optionally the fifth — under
    the whole piece, the way a tanbura or vocal drone underpins maqam music.
    Re-applying replaces any existing drone rather than stacking a new one.
    Returns the new drone track."""
    length = score.length_ticks()
    if length <= 0:
        return None
    _remove_tracks_named(score, "Drone")     # don't stack drones
    drone = score.new_track(name="Drone", program=48)  # string ensemble
    drone.add(_score.Note(tonic_midi, 0, length, velocity))
    if also_fifth:
        drone.add(_score.Note(tonic_midi + 7, 0, length, max(1, velocity - 10)))
    return drone


def harmonize_parallel(score, interval_semitones, track_index=0, velocity_scale=0.8):
    """Duplicate a track a fixed interval away to make a simple parallel harmony
    (e.g. parallel fourths or octaves). Adds the harmony as a new track."""
    if track_index >= len(score.tracks):
        return None
    src = score.tracks[track_index]
    harm = score.new_track(name=src.name + " (harmony)", program=src.program)
    for n in src.notes:
        c = n.copy()
        c.pitch_midi = max(0, min(127, c.pitch_midi + interval_semitones))
        c.velocity = max(1, int(c.velocity * velocity_scale))
        harm.add(c)
    harm.sort()
    return harm


def echo_track(score, track_index, delay_ticks, repeats=3, decay=0.6):
    """Add delayed, fading copies of a track's notes — a melodic echo. Useful for
    atmosphere; each repeat is quieter by `decay`."""
    if track_index >= len(score.tracks):
        return None
    src = score.tracks[track_index]
    ech = score.new_track(name=src.name + " (echo)", program=src.program)
    for r in range(1, repeats + 1):
        vscale = decay ** r
        for n in src.notes:
            c = n.copy()
            c.start = n.start + delay_ticks * r
            c.velocity = max(1, int(n.velocity * vscale))
            ech.add(c)
    ech.sort()
    return ech


# ---------------------------------------------------------------------------
# Articulation and dynamics
# ---------------------------------------------------------------------------

def legato(score, overlap=0.05, tracks=None):
    """Make notes flow smoothly into one another (legato): stretch each note's
    duration so it reaches (slightly past) the next note's start in the same
    track. `overlap` is a small fraction of the gap to overlap, for a connected
    feel. Returns the score (edited in place)."""
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        notes = sorted(tr.notes, key=lambda n: n.start)
        for i in range(len(notes) - 1):
            gap_end = notes[i + 1].start
            if gap_end > notes[i].start:
                extra = int((gap_end - notes[i].start) * overlap)
                notes[i].duration = max(1, gap_end - notes[i].start + extra)
    return score


def staccato(score, fraction=0.5, tracks=None):
    """Shorten every note to a fraction of its length (staccato), leaving space
    between notes. fraction 0.5 = half as long. Returns the score in place."""
    f = max(0.1, min(1.0, fraction))
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            n.duration = max(1, int(round(n.duration * f)))
    return score


def reverse(score, tracks=None):
    """Reverse the piece in time — the last note becomes the first. A retrograde,
    a classic compositional device. Returns the score in place."""
    total = score.length_ticks()
    if total <= 0:
        return score
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            n.start = max(0, total - (n.start + n.duration))
        tr.sort()
    return score


def compress_dynamics(score, amount=0.5, target=80, tracks=None):
    """Even out loud and soft notes (dynamic compression): move every velocity a
    fraction `amount` of the way toward `target`. amount 1.0 makes them all equal;
    0.0 changes nothing. Good for taming an uneven performance. In place."""
    a = max(0.0, min(1.0, amount))
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            n.velocity = max(1, min(127, int(round(n.velocity + (target - n.velocity) * a))))
    return score


def crescendo(score, start_vel=40, end_vel=110, tracks=None):
    """Apply a smooth crescendo (or, if start>end, a diminuendo) across the whole
    piece, scaling each note's velocity by its position in time. In place."""
    total = score.length_ticks()
    if total <= 0:
        return score
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            frac = n.start / float(total)
            v = start_vel + (end_vel - start_vel) * frac
            n.velocity = max(1, min(127, int(round(v))))
    return score


def stretch_to_tempo(score, from_bpm, to_bpm):
    """Re-time the piece as if it were played at a different tempo, by scaling all
    note positions and lengths. The score's stored tempo is updated too. Returns
    the score in place. (A musical 'play this faster/slower' that keeps pitch.)"""
    if from_bpm <= 0 or to_bpm <= 0:
        return score
    factor = float(from_bpm) / float(to_bpm)
    scale_time(score, factor)
    try:
        score.set_tempo(to_bpm)
    except Exception:
        pass
    return score


def clamp_all(score):
    """Clamp every note in the score into a valid range (after a transform that
    might have pushed pitches or velocities out of bounds). Returns the score."""
    for tr in score.tracks:
        for n in tr.notes:
            if hasattr(n, "clamp"):
                n.clamp()
    return score
