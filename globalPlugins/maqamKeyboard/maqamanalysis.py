# -*- coding: utf-8 -*-
"""
maqamanalysis.py — detect the maqam(s) of a piece (V3 BACKBONE, dormant).

Given a Score (from a MIDI file, recording, or imported notation), this module
works out which Arabic maqam — or sequence of maqams, if the piece modulates —
the music is in, and for how long each. It is the engine behind the experimental
"what maqam is this?" report planned for version 3.0.

How it works, in plain terms:
  * Every note has a precise pitch including quarter tones (Score keeps a cents
    offset). We fold all pitches into one octave as a set of "scale degrees in
    cents" relative to a candidate tonic.
  * For each of the 12 possible tonics (and each microtonal shift), we compare
    the pitches actually used against every known maqam's scale, weighting by how
    long each pitch sounds. A maqam that explains the notes well — its tonic is
    emphasised, its scale degrees are present, and few foreign notes appear —
    scores high.
  * The best-scoring maqam is the answer. To catch modulation, the piece is also
    analysed in overlapping time windows, and adjacent windows with the same best
    maqam are merged into segments with start/end times.

This is heuristic — maqam identification is genuinely hard, even for musicians,
because maqams share scales and are distinguished by melodic behaviour (sayr) as
much as by pitch content. The report is explicitly experimental and gives its
confidence, alternatives, and the evidence, rather than a single bald answer.

Pure logic, no audio/NVDA. Depends on score.py and maqamat.py.
"""

try:
    import maqamat as _maq
except Exception:                       # pragma: no cover
    from . import maqamat as _maq


# tolerance (cents) for considering a played pitch to "match" a scale degree.
# 25 cents is half a quarter tone — tight enough to tell a half-flat from a flat.
_MATCH_TOLERANCE = 30.0


def _note_pitch_cents(note):
    """A note's pitch as absolute cents (MIDI key * 100 + its microtonal cents),
    so quarter tones are represented exactly."""
    return note.pitch_midi * 100.0 + note.cents


def _build_pitch_histogram(notes):
    """Map each pitch-class (folded into one octave, in cents 0..1200) to the
    total duration it sounds. The histogram is what we match maqams against."""
    hist = {}
    for n in notes:
        pc = _note_pitch_cents(n) % 1200.0
        # snap to the nearest 50-cent bucket (quarter-tone grid) so near-identical
        # pitches accumulate together
        bucket = round(pc / 50.0) * 50.0
        if bucket >= 1200.0:
            bucket -= 1200.0
        hist[bucket] = hist.get(bucket, 0.0) + max(1, n.duration)
    return hist


def _tonic_evidence(notes):
    """Weight each pitch-class by how strongly it behaves like a tonic.

    Maqam melodies overwhelmingly begin and (especially) end on the tonic, dwell
    on it, and approach it from the leading tone. We reward: the final note
    heavily, the first note, long notes, and the lowest note of the piece (the
    qarar). Returns a dict pitch-class(cents) -> tonic-likelihood weight."""
    if not notes:
        return {}
    ordered = sorted(notes, key=lambda n: n.start)
    weight = {}

    def add(pc, w):
        b = round((pc % 1200.0) / 50.0) * 50.0
        if b >= 1200.0:
            b -= 1200.0
        weight[b] = weight.get(b, 0.0) + w

    # the final note is the strongest tonic signal in maqam music
    add(_note_pitch_cents(ordered[-1]), 5.0)
    # the first note is a strong signal too
    add(_note_pitch_cents(ordered[0]), 3.0)
    # the last few notes (the cadence) matter
    for n in ordered[-4:]:
        add(_note_pitch_cents(n), 1.0)
    # long notes tend to be structural (tonic or ghammaz)
    if ordered:
        longest = max(n.duration for n in ordered)
        for n in ordered:
            if n.duration >= 0.6 * longest:
                add(_note_pitch_cents(n), 1.5 * (n.duration / max(1, longest)))
    # the lowest sounding pitch class (qarar) is often the tonic
    lowest = min(notes, key=lambda n: _note_pitch_cents(n))
    add(_note_pitch_cents(lowest), 1.0)
    return weight


def _maqam_scale_cents(maqam):
    """The maqam's scale degrees folded into one octave (cents 0..1200)."""
    degs = _maq.active_degrees(maqam) if hasattr(_maq, "active_degrees") else maqam["deg"]
    out = set()
    for d in degs:
        out.add(round((d % 1200) / 50.0) * 50.0)
    return out


def _score_maqam_at_tonic(hist, total_dur, maqam, tonic_cents, tonic_evidence=None):
    """How well does `maqam`, placed with its tonic at `tonic_cents`, explain the
    pitch histogram? Returns a score in roughly 0..1.

    Reward: duration sitting on the maqam's scale degrees, especially on the
    tonic and the ghammaz (the structural notes); and independent evidence that
    this tonic really is the tonic (the piece begins/ends on it). Penalise:
    duration on pitches foreign to the scale, and a foreign third degree (the
    third is the maqam's "colour" — getting it wrong means the wrong maqam even
    if the rest fits)."""
    scale = _maqam_scale_cents(maqam)
    join = maqam.get("join", 500) if isinstance(maqam, dict) else 500
    on_scale = 0.0
    off_scale = 0.0
    tonic_weight = 0.0
    ghammaz_weight = 0.0
    third_ok = 0.0
    third_bad = 0.0
    # the maqam's own third degree (its colour), folded
    third_cents = None
    degs = maqam.get("deg", []) if isinstance(maqam, dict) else []
    if len(degs) >= 3:
        third_cents = round((degs[2] % 1200) / 50.0) * 50.0
    for pc, dur in hist.items():
        rel = (pc - tonic_cents) % 1200.0
        rel_b = round(rel / 50.0) * 50.0
        if rel_b >= 1200.0:
            rel_b -= 1200.0
        matched = False
        for sd in scale:
            if abs(rel_b - sd) <= _MATCH_TOLERANCE or abs(rel_b - sd) >= 1200 - _MATCH_TOLERANCE:
                matched = True
                break
        if matched:
            on_scale += dur
            if rel_b <= _MATCH_TOLERANCE or rel_b >= 1200 - _MATCH_TOLERANCE:
                tonic_weight += dur
            elif abs(rel_b - join) <= _MATCH_TOLERANCE:
                ghammaz_weight += dur * 0.5
            if third_cents is not None and abs(rel_b - third_cents) <= _MATCH_TOLERANCE:
                third_ok += dur
        else:
            off_scale += dur
            # is this a "third-region" pitch (250..450) that doesn't match the
            # maqam's third? that strongly contradicts this maqam.
            if 250 - _MATCH_TOLERANCE <= rel_b <= 450 + _MATCH_TOLERANCE:
                third_bad += dur
    if total_dur <= 0:
        return 0.0
    coverage = on_scale / total_dur
    foreign = off_scale / total_dur
    tonic_emphasis = tonic_weight / total_dur
    ghammaz_emphasis = ghammaz_weight / total_dur
    third_emphasis = (third_ok - third_bad) / total_dur
    score = (coverage * 0.55 + tonic_emphasis * 0.30 + ghammaz_emphasis * 0.10
             + third_emphasis * 0.15 - foreign * 0.45)
    # fold in independent tonic evidence (the piece begins/ends here)
    if tonic_evidence:
        ev_total = sum(tonic_evidence.values()) or 1.0
        tb = round(tonic_cents / 50.0) * 50.0
        if tb >= 1200.0:
            tb -= 1200.0
        ev = tonic_evidence.get(tb, 0.0) / ev_total
        score += ev * 0.35
    return max(0.0, score)


def analyze_notes(notes):
    """Return a ranked list of (maqam_name, score, tonic_name) for a set of
    notes. The top entry is the most likely maqam.

    Robust tonic handling: rather than trying every pitch class blindly, the
    pitches that behave like a tonic (the piece begins/ends/dwells on them) are
    given independent weight, so a maqam is matched at a plausible tonic, not at
    whichever transposition happens to cover the most notes."""
    if not notes:
        return []
    hist = _build_pitch_histogram(notes)
    total = sum(hist.values())
    evidence = _tonic_evidence(notes)
    results = []
    note_names = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    pitch_class = {"C": 0, "D": 200, "E": 400, "F": 500, "G": 700, "A": 900,
                   "Bb": 1000, "B": 1100}
    for maqam in _maq.MAQAMS:
        best_for_maqam = None
        # try every tonic (every 100 cents) plus quarter-tone tonics (+50)
        for semitone in range(12):
            for micro in (0.0, 50.0):
                tonic_cents = semitone * 100.0 + micro
                s = _score_maqam_at_tonic(hist, total, maqam, tonic_cents,
                                          tonic_evidence=evidence)
                # Several maqamat are one scale on different notes (Suzidil, Shadd
                # Araban, Hijazkar): the one written on this tonic breaks the tie.
                home = pitch_class.get(maqam["tonic"], 0) + maqam.get("tonicCents", 0)
                if s > 0 and home == tonic_cents:
                    s += 0.005
                if best_for_maqam is None or s > best_for_maqam[0]:
                    tname = (note_names[(semitone + 1) % 12] + " half-flat"
                             if micro else note_names[semitone])
                    best_for_maqam = (s, tname)
        results.append((maqam["n"], best_for_maqam[0], best_for_maqam[1]))
    results.sort(key=lambda r: r[1], reverse=True)
    return results


def detect_maqam(score):
    """Top-level: the single most likely maqam for the whole Score, with its
    confidence and the runner-up alternatives."""
    notes = score.pitched_notes()
    ranked = analyze_notes(notes)
    if not ranked:
        return {"maqam": None, "confidence": 0.0, "alternatives": []}
    top = ranked[0]
    return {
        "maqam": top[0],
        "tonic": top[2],
        "confidence": round(min(1.0, top[1]), 3),
        "alternatives": [(r[0], round(min(1.0, r[1]), 3), r[2]) for r in ranked[1:4]],
    }


def detect_modulations(score, window_seconds=8.0, hop_seconds=4.0):
    """Analyse the piece in overlapping time windows and report the sequence of
    maqams with their time spans — so a piece that modulates from, say, Rast to
    Nahawand and back is described as such, with durations.

    Returns a list of segments: {maqam, tonic, start, end, confidence}.
    """
    notes = score.pitched_notes()
    if not notes:
        return []
    total_seconds = score.ticks_to_seconds(score.length_ticks())
    if total_seconds <= window_seconds:
        d = detect_maqam(score)
        return [{"maqam": d["maqam"], "tonic": d.get("tonic"),
                 "start": 0.0, "end": total_seconds,
                 "confidence": d["confidence"]}]

    # map each note to its onset time in seconds once
    timed = [(score.ticks_to_seconds(n.start), n) for n in notes]

    windows = []
    t = 0.0
    while t < total_seconds:
        w_notes = [n for (ts, n) in timed if t <= ts < t + window_seconds]
        if w_notes:
            ranked = analyze_notes(w_notes)
            if ranked:
                windows.append((t, min(t + window_seconds, total_seconds),
                               ranked[0][0], ranked[0][2], ranked[0][1]))
        t += hop_seconds

    # Smooth the window sequence before merging: a maqam must persist for at
    # least two consecutive windows to count as a real section, otherwise it is
    # treated as part of the surrounding section. This suppresses the rapid
    # flip-flopping between maqams that share a scale (e.g. Hijaz/Nikriz), which
    # is noise rather than true modulation.
    raw = [(w[2], w) for w in windows]  # (maqam, window)
    smoothed = []
    i = 0
    while i < len(raw):
        maqam, w = raw[i]
        # how many in a row share this maqam?
        run = 1
        while i + run < len(raw) and raw[i + run][0] == maqam:
            run += 1
        if run >= 2 or not smoothed:
            for k in range(run):
                smoothed.append(raw[i + k][1])
        else:
            # singleton: fold into the previous section's maqam
            prev_maqam = smoothed[-1][2] if smoothed else maqam
            w = (w[0], w[1], prev_maqam, w[3], w[4])
            smoothed.append(w)
        i += run

    # merge adjacent windows that share the same maqam into segments, cutting
    # each segment cleanly at the next section's start.
    segments = []
    for (start, end, maqam, tonic, conf) in smoothed:
        if segments and segments[-1]["maqam"] == maqam:
            segments[-1]["_raw_end"] = end
            segments[-1]["confidence"] = max(segments[-1]["confidence"], round(conf, 3))
        else:
            if segments:
                segments[-1]["end"] = round(min(start, segments[-1]["_raw_end"]), 1)
            segments.append({"maqam": maqam, "tonic": tonic,
                            "start": round(start, 1), "end": round(end, 1),
                            "_raw_end": end, "confidence": round(conf, 3)})
    cleaned = []
    for i, seg in enumerate(segments):
        raw_end = seg.pop("_raw_end")
        if i == len(segments) - 1:       # the others were cut at the next start
            seg["end"] = round(raw_end, 1)
        if seg["end"] - seg["start"] >= 1.0:
            cleaned.append(seg)
    return cleaned


def _report_in_arabic(score, overall):
    try:
        from . import saynames, maqamtheory
    except ImportError:
        import saynames
        import maqamtheory
    if not overall["maqam"]:
        return u"لا نغمات لتحليلها."
    say = saynames.say
    lines = [u"المقام الأرجح: %s على %s (نسبة الثقة نحو %d بالمئة)." % (
        say(overall["maqam"]), saynames.note(overall.get("tonic", "?")),
        int(overall["confidence"] * 100))]
    for m in _maq.MAQAMS:
        if m["n"] == overall["maqam"]:
            lines.append(maqamtheory.describe_maqam(m, True))
    others = [u"%s (%d بالمئة)" % (say(a[0]), int(a[1] * 100))
              for a in overall["alternatives"] if a[1] > 0.05]
    if others:
        lines.append(u"احتمالات أخرى: %s." % u"، ".join(others))
    segments = detect_modulations(score)
    if len(segments) > 1:
        lines.append(u"يبدو أن القطعة تنتقل بين عدّة مقامات:")
        for seg in segments:
            lines.append(u"  %s من الثانية %.0f إلى الثانية %.0f." % (
                say(seg["maqam"]), seg["start"], seg["end"]))
    lines.append(u"تنبيه: تمييز المقام تجريبي. فالمقامات التي يجمعها سلّم واحد يصعب التفريق بينها "
                 u"من النغمات وحدها، لأن الفرق بينها في سير اللحن بقدر ما هو في النغمات.")
    return "\n".join(lines)


def format_report(score, arabic=False):
    """A human-readable, screen-reader-friendly report of the maqam analysis —
    the text the 'analyse this' command speaks or shows. Includes the overall
    guess, its confidence, the alternatives, the maqam's structure (its ajnas),
    and any modulations."""
    overall = detect_maqam(score)
    if arabic:
        return _report_in_arabic(score, overall)
    lines = []
    if not overall["maqam"]:
        return "No notes to analyse."
    conf_pct = int(overall["confidence"] * 100)
    lines.append("Most likely maqam: %s, on %s (confidence about %d%%)." % (
        overall["maqam"], overall.get("tonic", "?"), conf_pct))

    # describe the maqam's structure using the theory engine
    try:
        import maqamtheory as _theory
        maqam = None
        for m in _maq.MAQAMS:
            if m["n"] == overall["maqam"]:
                maqam = m
                break
        if maqam is not None:
            desc = _theory.describe_maqam(maqam)
            if desc:
                lines.append(desc)
    except Exception:
        pass

    if overall["alternatives"]:
        alts = ", ".join("%s (%d%%)" % (a[0], int(a[1] * 100))
                         for a in overall["alternatives"] if a[1] > 0.05)
        if alts:
            lines.append("Other possibilities: %s." % alts)

    segments = detect_modulations(score)
    if len(segments) > 1:
        lines.append("The piece appears to move through several maqams:")
        for seg in segments:
            dur = seg["end"] - seg["start"]
            lines.append("  %s from %.0f to %.0f seconds (about %.0f seconds)." % (
                seg["maqam"], seg["start"], seg["end"], dur))
    lines.append("")
    lines.append("Note: maqam detection is experimental. Maqams that share a "
                 "scale can be hard to tell apart from notes alone, since they "
                 "differ in melodic movement as much as in pitch.")
    return "\n".join(lines)
