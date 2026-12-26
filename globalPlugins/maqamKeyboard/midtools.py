# -*- coding: UTF-8 -*-
# MIDI manipulation tools for Maqamusic.
#
# These operate on Score objects (already parsed from MIDI by midifile.py) and
# give the add-on a richer MIDI toolbox than just play/transpose: inspect each
# track, isolate or mute tracks, change a track's instrument, merge tracks,
# split by channel, extract the tempo map, find the key/ambitus, and build a
# per-track text report. Everything is pure data manipulation (no audio, no GUI)
# so it is fully unit-testable.

try:
    import score as _score
except Exception:  # pragma: no cover
    _score = None

try:
    import maqamtheory as _theory
except Exception:
    _theory = None


# ---------------------------------------------------------------------------
# Per-track information
# ---------------------------------------------------------------------------

_GM_FAMILIES = [
    (0, 7, "Piano"), (8, 15, "Chromatic Percussion"), (16, 23, "Organ"),
    (24, 31, "Guitar"), (32, 39, "Bass"), (40, 47, "Strings"),
    (48, 55, "Ensemble"), (56, 63, "Brass"), (64, 71, "Reed"),
    (72, 79, "Pipe"), (80, 87, "Synth Lead"), (88, 95, "Synth Pad"),
    (96, 103, "Synth Effects"), (104, 111, "Ethnic"), (112, 119, "Percussive"),
    (120, 127, "Sound Effects"),
]


def gm_family(program):
    for lo, hi, name in _GM_FAMILIES:
        if lo <= program <= hi:
            return name
    return "Instrument"


def track_info(track, score):
    """A dictionary describing one track: its name, instrument, note count,
    pitch range, whether it is percussion, and its length in seconds."""
    notes = track.notes
    info = {
        "name": getattr(track, "name", "") or "",
        "program": getattr(track, "program", 0),
        "channel": getattr(track, "channel", 0),
        "is_percussion": getattr(track, "is_percussion", False) or getattr(track, "channel", 0) == 9,
        "notes": len(notes),
        "lowest": None,
        "highest": None,
        "family": gm_family(getattr(track, "program", 0)),
        "length_seconds": 0.0,
    }
    if notes:
        lo = min(notes, key=lambda n: n.pitch_midi * 100.0 + n.cents)
        hi = max(notes, key=lambda n: n.pitch_midi * 100.0 + n.cents)
        if _score is not None:
            info["lowest"] = _score.midi_to_name(lo.pitch_midi, lo.cents)
            info["highest"] = _score.midi_to_name(hi.pitch_midi, hi.cents)
        end_tick = max(n.start + n.duration for n in notes)
        info["length_seconds"] = score.ticks_to_seconds(end_tick)
    return info


def all_track_info(score):
    """A list of track_info dicts for every track in the score."""
    return [track_info(t, score) for t in score.tracks]


def _track_in_arabic(i, info):
    try:
        from . import saynames
    except ImportError:
        import saynames
    parts = [saynames.say(info["name"]) if info["name"] else u"بلا اسم",
             u"طبول" if info["is_percussion"] else saynames.say(info["family"]),
             u"عدد النغمات %d" % info["notes"]]
    if info["lowest"] and info["highest"]:
        parts.append(u"من %s إلى %s" % (saynames.note(info["lowest"]),
                                         saynames.note(info["highest"])))
    return u"المسار %d: %s." % (i + 1, u"، ".join(parts))


def describe_tracks(score, arabic=False):
    """A spoken-friendly multi-line description of each track."""
    infos = all_track_info(score)
    if not infos:
        return u"لا مسارات." if arabic else "No tracks."
    lines = []
    for i, info in enumerate(infos):
        kind = "drums" if info["is_percussion"] else info["family"]
        rng = ""
        if info["lowest"] and info["highest"]:
            rng = ", %s to %s" % (info["lowest"], info["highest"])
        if arabic:
            lines.append(_track_in_arabic(i, info))
            continue
        nm = info["name"] or ("track %d" % (i + 1))
        lines.append("Track %d: %s, %s, %d notes%s." % (
            i + 1, nm, kind, info["notes"], rng))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Track operations (all return a NEW score so the original is never mutated)
# ---------------------------------------------------------------------------

def _copy_header(score, new):
    """Carry over what belongs to the piece rather than to one track."""
    if getattr(score, "time_signatures", None):
        new.time_signatures = [_score.TimeSignature(t.tick, t.numerator, t.denominator)
                               for t in score.time_signatures]
    new.title = getattr(score, "title", "")
    new.maqam = getattr(score, "maqam", "")


def _is_drums(track):
    return getattr(track, "is_percussion", False) or getattr(track, "channel", 0) == 9


def _clone_score(score):
    new = _score.Score(ticks_per_quarter=getattr(score, "ticks_per_quarter", 480))
    try:
        tempos = getattr(score, "tempos", None)
        if tempos:
            new.tempos = [_score.TempoEvent(te.tick, te.bpm) for te in tempos]
    except Exception:
        pass
    _copy_header(score, new)
    for tr in score.tracks:
        nt = new.new_track(name=getattr(tr, "name", ""),
                           program=getattr(tr, "program", 0),
                           channel=getattr(tr, "channel", 0))
        nt.is_percussion = getattr(tr, "is_percussion", False)
        nt.pan = getattr(tr, "pan", 0.0)
        nt.bank = getattr(tr, "bank", 0)
        for n in tr.notes:
            nt.add(n.copy())
        nt.sort()
    return new


def isolate_track(score, index):
    """Return a new score containing only the given track (solo it)."""
    new = _clone_score(score)
    if 0 <= index < len(new.tracks):
        keep = new.tracks[index]
        new.tracks = [keep]
    return new


def mute_track(score, index):
    """Return a new score with the given track removed."""
    new = _clone_score(score)
    if 0 <= index < len(new.tracks):
        del new.tracks[index]
    return new


def set_track_program(score, index, program):
    """Return a new score with one track's instrument changed."""
    new = _clone_score(score)
    if 0 <= index < len(new.tracks):
        new.tracks[index].program = max(0, min(127, int(program)))
    return new


def transpose_track(score, index, semitones):
    """Return a new score with one track transposed by semitones."""
    new = _clone_score(score)
    if 0 <= index < len(new.tracks):
        for n in new.tracks[index].notes:
            n.pitch_midi = max(0, min(127, n.pitch_midi + semitones))
    return new


def merge_tracks(score, indices=None, name="Merged"):
    """Return a new score with the given tracks merged into one (or all tracks
    if indices is None). Useful for flattening a multi-track file to one part."""
    new = _score.Score(ticks_per_quarter=getattr(score, "ticks_per_quarter", 480))
    try:
        tempos = getattr(score, "tempos", None)
        if tempos:
            new.tempos = [_score.TempoEvent(te.tick, te.bpm) for te in tempos]
    except Exception:
        pass
    _copy_header(score, new)
    drums = []
    if indices is None:
        # Drum numbers are not pitches: merged into a melody they would sound as
        # low notes, so the drums stay together on a track of their own.
        drums = [i for i, t in enumerate(score.tracks) if _is_drums(t)]
        indices = [i for i in range(len(score.tracks)) if i not in drums]
        if not indices:
            indices, drums = drums, []
    prog = 0
    if indices and 0 <= indices[0] < len(score.tracks):
        prog = score.tracks[indices[0]].program
    merged = new.new_track(name=name, program=prog)
    if indices and all(0 <= i < len(score.tracks) and _is_drums(score.tracks[i])
                       for i in indices):
        merged.channel, merged.is_percussion = 9, True
    for i in indices:
        if 0 <= i < len(score.tracks):
            for n in score.tracks[i].notes:
                merged.add(n.copy())
    merged.sort()
    if drums:
        kit = new.new_track(name="Drums", program=score.tracks[drums[0]].program, channel=9)
        kit.is_percussion = True
        for i in drums:
            for n in score.tracks[i].notes:
                kit.add(n.copy())
        kit.sort()
    return new


def split_by_channel(score):
    """Return a new score where notes are regrouped into one track per MIDI
    channel — useful when a file crams several instruments onto one track."""
    new = _score.Score(ticks_per_quarter=getattr(score, "ticks_per_quarter", 480))
    try:
        tempos = getattr(score, "tempos", None)
        if tempos:
            new.tempos = [_score.TempoEvent(te.tick, te.bpm) for te in tempos]
    except Exception:
        pass
    _copy_header(score, new)
    by_channel = {}
    for tr in score.tracks:
        for n in tr.notes:
            ch = getattr(n, "channel", 0)
            by_channel.setdefault(ch, []).append((n, getattr(tr, "program", 0)))
    for ch in sorted(by_channel.keys()):
        notes = by_channel[ch]
        prog = notes[0][1] if notes else 0
        t = new.new_track(name="Channel %d" % (ch + 1), program=prog, channel=ch)
        if ch == 9:
            t.is_percussion = True
        for n, _p in notes:
            t.add(n.copy())
        t.sort()
    return new


# ---------------------------------------------------------------------------
# Tempo and key analysis
# ---------------------------------------------------------------------------

def tempo_map(score):
    """Return the list of (tick, bpm, seconds) tempo changes in the score."""
    out = []
    try:
        for te in sorted(getattr(score, "tempos", []), key=lambda e: e.tick):
            out.append((te.tick, te.bpm, score.ticks_to_seconds(te.tick)))
    except Exception:
        pass
    return out


def describe_tempo(score):
    """A spoken summary of the tempo (and any tempo changes)."""
    tm = tempo_map(score)
    if not tm:
        return "No tempo information."
    if len(tm) == 1:
        return "Tempo: %d beats per minute." % int(round(tm[0][1]))
    parts = ["The tempo changes %d time%s:" % (len(tm) - 1, "" if len(tm) == 2 else "s")]
    for tick, bpm, secs in tm:
        parts.append("%d BPM at %.0f seconds" % (int(round(bpm)), secs))
    return " ".join(parts)


def ambitus(score):
    """The overall pitch range of the whole piece as (low_name, high_name,
    semitone_span)."""
    notes = score.pitched_notes()
    if not notes:
        return (None, None, 0)
    lo = min(notes, key=lambda n: n.pitch_midi)
    hi = max(notes, key=lambda n: n.pitch_midi)
    span = hi.pitch_midi - lo.pitch_midi
    if _score is not None:
        return (_score.midi_to_name(lo.pitch_midi, lo.cents),
                _score.midi_to_name(hi.pitch_midi, hi.cents), span)
    return (lo.pitch_midi, hi.pitch_midi, span)


def estimate_tonic(score):
    """A best-guess tonic for the whole piece: the most common pitch class by
    total duration, biased toward the final and lowest notes (which in maqam
    music usually mark the tonic). Returns (midi, name) or (None, None)."""
    notes = score.pitched_notes()
    if not notes:
        return (None, None)
    weight = {}
    for n in notes:
        pc = n.pitch_midi % 12
        weight[pc] = weight.get(pc, 0.0) + n.duration
    # bias toward the final note's pitch class
    ordered = sorted(notes, key=lambda n: n.start)
    final_pc = ordered[-1].pitch_midi % 12
    weight[final_pc] = weight.get(final_pc, 0.0) + max(n.duration for n in notes) * 2
    best_pc = max(weight.keys(), key=lambda k: weight[k])
    # find a representative octave (the lowest note in that pitch class)
    candidates = [n for n in notes if n.pitch_midi % 12 == best_pc]
    rep = min(candidates, key=lambda n: n.pitch_midi)
    if _score is not None:
        return (rep.pitch_midi, _score.midi_to_name(rep.pitch_midi, 0))
    return (rep.pitch_midi, best_pc)


def _tempo_in_arabic(score):
    tempos = getattr(score, "tempos", None) or []
    if len(tempos) > 1:
        bpms = [t.bpm for t in tempos]
        return u"السرعة من %d إلى %d نبضة في الدقيقة، عدد التغييرات %d." % (
            min(bpms), max(bpms), len(tempos) - 1)
    return u"السرعة %d." % round(score.tempo_at(0))


def _report_in_arabic(score):
    try:
        from . import saynames
    except ImportError:
        import saynames
    lines = [describe_tracks(score, True), _tempo_in_arabic(score)]
    lo, hi, span = ambitus(score)
    if lo and hi:
        lines.append(u"المدى الكامل من %s إلى %s (أنصاف النغمات %d)." % (
            saynames.note(lo), saynames.note(hi), span))
    tonic = estimate_tonic(score)[1]
    if tonic:
        lines.append(u"القرار المرجَّح: %s." % saynames.note(tonic))
    return "\n".join(lines)


def full_report(score, arabic=False):
    """A complete spoken report of a MIDI file: tracks, tempo, range, tonic."""
    if arabic:
        return _report_in_arabic(score)
    lines = []
    lines.append(describe_tracks(score))
    lines.append(describe_tempo(score))
    lo, hi, span = ambitus(score)
    if lo and hi:
        lines.append("Overall range: %s to %s (%d semitones)." % (lo, hi, span))
    tonic_midi, tonic_name = estimate_tonic(score)
    if tonic_name:
        lines.append("Likely tonic: %s." % tonic_name)
    return "\n".join(lines)
