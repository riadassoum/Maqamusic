# -*- coding: utf-8 -*-
"""
Rhythmic ornamentation (تزيين الإيقاع) for the iqa'at.

In Arabic percussion practice every rhythm exists at two levels: the bare
skeleton (الميزان / "wazn"), which is the pattern of strong Dum (دم) and Tak
(تك) strokes that defines the rhythm, and the ornamented or "filled" version
(الإيقاع المزيّن), in which the player fills the spaces between those strokes
with lighter strokes — soft finger taps, quick rolls, doubled taks and the
occasional extra Dum — to give the rhythm life and forward motion. The skeleton
is never changed; the ornaments sit *between* its strokes, so the listener still
hears the same rhythm, only richer.

This module provides, for each iqa', an ornamented pattern that keeps every
original Dum and Tak in place and only turns selected silent cells into light
strokes. A soft tak is written 't' (lower-case), which the rhythm engine already
plays more quietly than a strong 'T'. This mirrors how a riqq or tabla player
decorates the wazn.

Sources and method. The skeletal patterns themselves follow the widely used
descriptions of the Arabic/Near-Eastern usul as taught in the maqam world
(e.g. the rhythm catalogues maintained by the maqam-theory community such as
maqamworld.com, and standard riqq/tabla pedagogy). The ornaments here apply the
ornamentation principles those traditions describe — filling the weak parts of
the bar, doubling before a strong beat, and rolling into a Dum — rather than
copying any one performer's fixed variation, since ornamentation is by nature
improvised and varies from player to player. They are therefore conservative,
idiomatic fills, not a claim to a single "correct" embellishment.

Each ornamented pattern has exactly the same length as its skeleton, so the
engine can swap one for the other with no change to tempo or metre.
"""


# For each iqa' name, an ornamented pattern of the SAME length as its skeleton.
# 'D' = strong dum, 'T' = strong tak, 't' = soft (ornamental) tak, '-' = rest.
# Every 'D' and 'T' below is in the same position as in the plain pattern; only
# some '-' cells have become 't'.
ORNAMENTED = {
    # --- 2-beat rhythms -------------------------------------------------
    "Malfuf": list("D-tT-tT-"),
    # Ayyub   D--TD-T-  -> a soft tak fills the gap after the first dum
    "Ayyub":           ['D', '-', 't', 'T', 'D', '-', 'T', '-'],
    "Fallahi": list("DTtTDtTt"),
    # Wahda Saghira D---T--- -> gentle taks lead into each strong stroke
    "Wahda Saghira":   ['D', '-', '-', 't', 'T', '-', '-', 't'],
    "Karachi": list("T-ttT-Dt"),

    # --- 4-beat rhythms (res 16) ---------------------------------------
    # Maqsum  D-T---T-D---T--- -> classic maqsum fill: soft taks in the holes
    "Maqsum":          ['D', '-', 'T', '-', 't', '-', 'T', '-',
                        'D', '-', 't', '-', 'T', '-', 't', '-'],
    # Baladi  D-D---T-D---T--- -> fill before the taks and on the last off-beat
    "Baladi":          ['D', '-', 'D', '-', 't', '-', 'T', '-',
                        'D', '-', 't', '-', 'T', '-', 't', '-'],
    # Saidi   D-T---D-D---T--- -> taks colour the rests around the double dum
    "Saidi":           ['D', '-', 'T', '-', 't', '-', 'D', '-',
                        'D', '-', 't', '-', 'T', '-', 't', '-'],
    "Wahda": list("D--t--T--t--T-tt"),
    "Wahda wa Nuss": list("D-tT-tT-D-t-T-tt"),
    # Rumba   D--T--D---T-D-T- -> light taks fill the syncopations
    "Rumba":           ['D', '-', 't', 'T', '-', 't', 'D', '-',
                        '-', 't', 'T', '-', 'D', '-', 'T', '-'],
    "Zaffa": list("D-ttT-T-D-T-T-tt"),
    "Nawari": list("T-D-ttT-D-ttT-tt"),

    # --- odd and compound metres ---------------------------------------
    "Samai Darij": list("DtTTTt"),
    "Samai Saraband": list("DtT"),
    "Thurayya": list("DtTtT"),
    # Sudasi D-T-D-T-T--- (6-beat, res 8)
    "Sudasi":          ['D', '-', 'T', '-', 'D', '-', 'T', 't', 'T', '-', 't', '-'],
    "Yuruk Semai": list("DTTDTt"),
    "Dawr Hindi": list("DTTDtTt"),
    "Nawakht": list("DtTDtTT"),
    "Masmudi Kabir": list("D---D--t--t-T--tD--t--t-T-t-T-t-"),
    "Chiftetelli": list("D--tT-T--tT-T--tD--tD--tT---t-t-"),
    # Wahda Kabira D---T---D---T-T- (8-beat, res 8)
    "Wahda Kabira":    ['D', '-', '-', 't', 'T', '-', '-', 't',
                        'D', '-', '-', 't', 'T', '-', 'T', '-'],
    # Katakufti DT-TD-T- (8-beat, res 8) -> already busy; light fill at the end
    "Katakufti":       ['D', 'T', 't', 'T', 'D', '-', 'T', 't'],
    "Bambi": list("D-tT-tT-tT-tD-Dt"),
    "Aqsaq": list("DtT-DtTtT"),
    # Karsilama D-T-D-TT- (9-beat, res 8)
    "Karsilama":       ['D', '-', 'T', 't', 'D', '-', 'T', 'T', 't'],
    "Samai Thaqil": list("D-tT-DDTt-"),
    "Jurjina": list("DtTT-DtTt-"),
    "Mudawwar Shami": list("DtT-DDDtTt"),
    "Awis": list("DtTDtTTDDtT"),
    "Murabba": list("D-T-t-D-tT-tT-T-t-T-T-D-t-"),
    "Mukhammas": list("DtD-DtT-TtTTDtTT"),
    "Aksak Semai": list("DtTT-DtTtT"),
    "Zarafat": list("D-tT-tD-DDT-t"),
    "Muhajjar": list("D-D-D-t-T-t-D-tT-tT-T-t-T-T-"),
    "Shanbar Kabir": list("D-t-T-T-D-t-D-D-T-t-T-T-T-t-D-t-T-t-D-t-T-t-T-T-"),
}


def ornamented_pattern(iqa):
    """Return the ornamented pattern for an iqa' dict, or its plain pattern if no
    ornamented version is defined. The returned list is always the same length as
    iqa['pat'], so it is a drop-in replacement for playback. If a defined
    ornament somehow has the wrong length (it never should), the plain pattern is
    returned to stay safe."""
    plain = iqa.get("pat", [])
    orn = ORNAMENTED.get(iqa.get("n"))
    if orn is None or len(orn) != len(plain):
        return list(plain)
    # never drop a real stroke: if the skeleton has a D or T in a cell, keep it
    out = []
    for i, cell in enumerate(plain):
        if cell in ("D", "T"):
            out.append(cell)            # preserve every skeletal stroke
        else:
            out.append(orn[i])          # a rest may become a soft tak (or stay a rest)
    return out


def has_ornament(iqa):
    """True if a distinct ornamented pattern exists for this iqa'."""
    orn = ORNAMENTED.get(iqa.get("n"))
    return orn is not None and len(orn) == len(iqa.get("pat", []))


# --- realistic percussion voicing --------------------------------------------
# Voicing the abstract dum/tak pattern with the SAME palette of sounds heard in
# real Arabic MIDI recordings (analysed from a corpus of belly-dance / classical
# tracks): the frame drum's low "dum" as a bass drum, the sharp "tak" as a
# tabla/snare, and — crucially for the authentic feel — a steady closed hi-hat
# and tambourine (riqq) shimmer filling the sub-beats, which is what those tracks
# use most. Each stroke also gets subtle velocity variation so the loop breathes
# instead of sounding like a drum machine.
#
# GM drum numbers used (chosen to match the corpus's most-common percussion):
#   36 bass drum (dum)      38/40 snare/tak       42 closed hi-hat
#   54 tambourine (riqq)    82 shaker             44 pedal hi-hat
DRUM_DUM = 36
DRUM_TAK = 40
DRUM_TAK_SOFT = 38
DRUM_HAT = 42
DRUM_TAMB = 54
DRUM_SHAKER = 82


def voiced_percussion(iqa, ornamented=True, texture=True):
    """Return a list of (cell_index, midi_drum, velocity) events voicing one bar of
    an iqa' with a realistic Arabic percussion palette.

    * every dum/tak of the (optionally ornamented) skeleton becomes a real drum
      hit — dum on the bass drum, tak on the tabla/snare, soft tak lighter;
    * when texture is on, a closed hi-hat and a tambourine ride the sub-beats to
      give the groove the shimmer those recordings have, quieter than the main
      strokes so the dum/tak still lead;
    * velocities vary slightly per hit so the loop feels human, not mechanical.

    The pattern's own length (iqa['res'] cells per whole note, len(pat) cells per
    bar) is preserved, so callers place the events on the same grid as before.
    """
    pat = ornamented_pattern(iqa) if ornamented else list(iqa.get("pat", []))
    n = len(pat)
    if n == 0:
        return []
    res = iqa.get("res", 16)          # cells per whole note (grid resolution)
    events = []
    # a small deterministic wobble for velocity, so it's stable but not flat
    def vwob(i, base, span=8):
        return max(1, min(127, base + ((i * 37) % (2 * span)) - span))
    for i, sym in enumerate(pat):
        if sym == "D":
            events.append((i, DRUM_DUM, vwob(i, 108)))
        elif sym == "T":
            events.append((i, DRUM_TAK, vwob(i, 96)))
        elif sym == "t":
            events.append((i, DRUM_TAK_SOFT, vwob(i, 70)))
    if texture:
        # hi-hat on every half-beat (an eighth note): step = res/8 cells. Accent
        # the on-beats a touch. Tambourine rides with it but a little softer and
        # offset, the way a riqq answers the tabla.
        step = max(1, res // 8)
        for i in range(0, n, step):
            on_beat = (i % max(1, res // 4)) == 0
            events.append((i, DRUM_HAT, vwob(i, 58 if on_beat else 46, 5)))
        # tambourine on the off-eighths for the shimmer
        for i in range(step // 2 if step > 1 else 0, n, step):
            events.append((i, DRUM_TAMB, vwob(i, 44, 5)))
    return events
