# -*- coding: UTF-8 -*-
"""A simple algorithmic taqsim (improvisation) outline generator.

A taqsim is a free-rhythm melodic improvisation that reveals a maqam by moving
through its characteristic regions in the traditional order: it settles on the
tonic (qarar), rises through the lower jins, pauses on the resting notes
(marakiz) and the ghammaz (the dominant, usually the 5th), explores the upper
jins, and descends back to rest on the tonic.

This module does NOT try to compose great music — it produces a sound, idiomatic
OUTLINE the player can hear and build on: a sequence of scale degrees with the
right emphasis and shape. It is deterministic given a seed so a player can replay
the same outline, and it only uses the maqam's own degrees, so every note is in
tune by construction.

It returns a list of (degree_index, duration_beats) steps. The caller turns
degree indices into frequencies with the maqam it already has, so this stays
pure data with no audio dependency.
"""

import random


def generate(num_degrees, seed=None, length=24, ghammaz=4):
    """Build a taqsim outline over a scale of `num_degrees` notes per octave.

    Returns a list of (degree, dur) where `degree` is an index into the maqam's
    degrees (0 = tonic; may exceed num_degrees-1 to reach into the next octave,
    or go negative for the octave below), and `dur` is a rough duration weight.

    The shape follows the classic sayr (path):
      1. establish the tonic,
      2. ascend through the lower jins to the ghammaz (the resting note, usually
         the 5th degree), lingering there,
      3. reach up into the upper octave and touch the peak,
      4. descend, pausing on resting notes,
      5. return and settle on the tonic.
    """
    rnd = random.Random(seed)
    n = max(3, int(num_degrees))
    gh = max(2, min(n - 1, int(ghammaz)))
    steps = []

    def add(deg, dur):
        steps.append((int(deg), float(dur)))

    # 1) establish the tonic with a little lower-neighbour turn
    add(0, 1.5)
    add(1, 0.5)
    add(0, 1.0)

    # 2) ascend to the ghammaz, resting notes get longer values
    cur = 0
    while cur < gh:
        cur += 1
        # occasional expressive step back down before continuing up
        if cur > 1 and rnd.random() < 0.3:
            add(cur, 0.5)
            add(cur - 1, 0.5)
        add(cur, 1.0 if cur not in (2, gh) else 1.5)
    add(gh, 2.0)   # linger on the ghammaz (the pivot / dominant)

    # 3) reach into the upper octave and touch a peak, then fall back to ghammaz
    peak = n + rnd.choice([0, 1, 2])
    step = gh
    while step < peak:
        step += 1
        add(step, 0.75)
    add(peak, 1.5)
    while step > gh:
        step -= 1
        if rnd.random() < 0.5:
            add(step, 0.5)
    add(gh, 1.5)

    # 4) descend from the ghammaz to the tonic, pausing on resting notes
    cur = gh
    while cur > 0:
        cur -= 1
        dur = 1.5 if cur in (0, 2) else (0.5 if rnd.random() < 0.5 else 1.0)
        # a small upper-neighbour sigh on the way down
        if cur > 0 and rnd.random() < 0.25:
            add(cur + 1, 0.4)
        add(cur, dur)

    # 5) final cadence: lower neighbour then settle on the tonic, held
    add(-1 if rnd.random() < 0.5 else 1, 0.5)
    add(0, 3.0)

    # trim/extend toward the requested length without breaking the cadence
    if length and len(steps) > length + 4:
        head = steps[:length - 2]
        steps = head + steps[-2:]
    return steps


def describe():
    return ("A taqsim outline moves from the tonic up through the lower jins to "
            "the ghammaz (usually the fifth), reaches into the upper octave, then "
            "descends and settles back on the tonic. This generates that path "
            "using only the current maqam's notes.")
