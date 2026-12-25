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

import math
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

def _skip(track, index, tracks):
    """Should a pitch transform pass this track by? Percussion is only touched
    when asked for by index: its note numbers choose drums."""
    if tracks is not None:
        return index not in tracks
    return track.is_percussion or track.channel == 9


def _set_pitch(note, abs_cents):
    """Place a note at an absolute pitch in cents, spelled so that a quarter tone
    reads as the note above, half-flat. Out-of-range pitches move by octaves."""
    while abs_cents < 0:
        abs_cents += 1200.0
    while abs_cents > 12700:
        abs_cents -= 1200.0
    key = int(math.floor(abs_cents / 100.0 + 0.5))
    if key > 127:
        key = 127
    note.pitch_midi, note.cents = key, abs_cents - key * 100.0


def transpose(score, semitones, tracks=None):
    """Move every note (or only the given track indices) by a number of
    semitones. Quarter-tone offsets ride along unchanged. A fractional number
    moves by quarter tones or finer; notes pushed out of MIDI range fold back by
    octaves instead of piling up on the last key."""
    whole = int(math.floor(semitones + 0.5))
    fine = (semitones - whole) * 100.0
    for ti, tr in enumerate(score.tracks):
        if _skip(tr, ti, tracks):
            continue
        for n in tr.notes:
            key = n.pitch_midi + whole
            while key > 127:
                key -= 12
            while key < 0:
                key += 12
            n.pitch_midi = key
            if fine:
                _set_pitch(n, key * 100.0 + n.cents + fine)
    return score


def _maqam_degrees_cents(maqam, intonation=None):
    """The maqam's scale degrees as a sorted list of cents within one octave."""
    degs = _maq.tuned_degrees(maqam, intonation)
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


def retune_to_maqam(score, maqam_name, tonic_midi, tracks=None, intonation=None):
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
    degrees = _maqam_degrees_cents(maqam, intonation)
    tonic_cents = tonic_midi * 100.0
    moved = 0
    for ti, tr in enumerate(score.tracks):
        if _skip(tr, ti, tracks):
            continue
        for n in tr.notes:
            cur = n.pitch_midi * 100.0 + n.cents
            target = _nearest_scale_pitch(cur, tonic_cents, degrees)
            if abs(target - cur) > 1:
                moved += 1
            _set_pitch(n, target)
    return moved


def invert(score, axis_midi, tracks=None):
    """Mirror pitches around an axis (melodic inversion): a note `d` semitones
    above the axis becomes `d` below."""
    axis = axis_midi * 100.0
    for ti, tr in enumerate(score.tracks):
        if _skip(tr, ti, tracks):
            continue
        for n in tr.notes:
            cur = n.pitch_midi * 100.0 + n.cents
            _set_pitch(n, 2 * axis - cur)
    return score


# ---------------------------------------------------------------------------
# Time transforms
# ---------------------------------------------------------------------------

def quantize(score, grid_ticks, strength=1.0, tracks=None):
    """Snap note starts toward a grid. strength 1.0 snaps fully; 0.5 moves them
    halfway (gentler, keeps some feel)."""
    if grid_ticks <= 0:
        return score
    for ti, tr in enumerate(score.tracks):
        if tracks is not None and ti not in tracks:
            continue
        for n in tr.notes:
            snapped = int(round(n.start / float(grid_ticks))) * grid_ticks
            n.start = int(round(n.start + (snapped - n.start) * strength))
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
    if grid_ticks <= 0:
        return score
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
    speed, 0.5 = double speed). The tempo figures are unchanged; the notes move, and
    later tempo and time-signature changes move with them."""
    if factor <= 0:
        return score
    for ev in list(score.tempos) + list(score.time_signatures):
        ev.tick = int(round(ev.tick * factor))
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
    key = int(math.floor(tonic_midi + 0.5))
    cents = (tonic_midi - key) * 100.0       # E half-flat is 63.5
    _remove_tracks_named(score, "Drone")     # don't stack drones
    drone = score.new_track(name="Drone", program=48)  # string ensemble
    drone.add(_score.Note(key, 0, length, velocity, cents, drone.channel))
    if also_fifth:
        drone.add(_score.Note(key + 7, 0, length, max(1, velocity - 10),
                              cents, drone.channel))
    return drone


def harmonize_parallel(score, interval_semitones, track_index=0, velocity_scale=0.8):
    """Duplicate a track a fixed interval away to make a simple parallel harmony
    (e.g. parallel fourths or octaves). Adds the harmony as a new track."""
    if not 0 <= track_index < len(score.tracks):
        return None
    src = score.tracks[track_index]
    if _skip(src, track_index, None):
        return None                          # drums have no third above
    harm = score.new_track(name=src.name + " (harmony)", program=src.program)
    harm.bank, harm.pan = src.bank, src.pan
    for n in src.notes:
        c = n.copy()
        c.channel = harm.channel
        c.pitch_midi = max(0, min(127, c.pitch_midi + interval_semitones))
        c.velocity = max(1, int(c.velocity * velocity_scale))
        harm.add(c)
    harm.sort()
    return harm


def echo_track(score, track_index, delay_ticks, repeats=3, decay=0.6):
    """Add delayed, fading copies of a track's notes — a melodic echo. Useful for
    atmosphere; each repeat is quieter by `decay`."""
    if not 0 <= track_index < len(score.tracks):
        return None
    src = score.tracks[track_index]
    ech = score.new_track(name=src.name + " (echo)", program=src.program)
    ech.bank, ech.pan = src.bank, src.pan
    if _skip(src, track_index, None):        # an echoed drum is still a drum
        ech.channel, ech.is_percussion = 9, True
    for r in range(1, repeats + 1):
        vscale = decay ** r
        for n in src.notes:
            c = n.copy()
            c.channel = ech.channel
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
        starts = sorted(set(n.start for n in notes))
        following = dict(zip(starts, starts[1:]))
        for n in notes:
            # every note of a chord reaches the next onset, not just the last one
            gap = following.get(n.start, n.start) - n.start
            if gap:
                n.duration = max(1, gap + int(gap * overlap))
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
    """Play the piece at a different tempo: every tempo in its map is scaled by
    to_bpm / from_bpm. The notes keep their places in the bar. (Moving them as
    well, as this once did, applied the change twice.) Returns the score."""
    if from_bpm <= 0 or to_bpm <= 0:
        return score
    for te in score.tempos:
        te.bpm = te.bpm * float(to_bpm) / float(from_bpm)
    return score


def clamp_all(score):
    """Clamp every note in the score into a valid range (after a transform that
    might have pushed pitches or velocities out of bounds). Returns the score."""
    for tr in score.tracks:
        for n in tr.notes:
            if hasattr(n, "clamp"):
                n.clamp()
    return score
