# -*- coding: UTF-8 -*-
"""Bringing music into a project: MIDI, Maqamusic text, MusicXML, ABC and the
recordings made with the live keyboard. Everything passes through the add-on's
Score, which already reads all of them with their quarter tones."""

import json
import os
import zipfile

from . import model, plugins
from .i18n import _, lib

SCORES = (".mid", ".midi", ".mqm", ".musicxml", ".xml", ".mxl", ".abc", ".json")
AUDIO = (".wav", ".flac", ".mp3", ".ogg", ".aif", ".aiff")


class ImportFailed(Exception):
    pass


def read_score(path, bpm=120.0):
    """Any notation file -> Score."""
    extension = os.path.splitext(path)[1].lower()
    try:
        if extension in (".mid", ".midi"):
            score = lib("midifile").read_midi(path)
        elif extension in (".musicxml", ".xml"):
            score = lib("musicxml").read_musicxml(path)
        elif extension == ".mxl":
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if n.lower().endswith((".xml", ".musicxml"))
                         and not n.upper().startswith("META-INF")]
                score = lib("musicxml").read_musicxml(z.read(names[0]))
        elif extension == ".json":
            with open(path, encoding="utf-8") as fp:
                data = json.load(fp)
            score = lib("score").recording_to_score(
                [(float(t), int(i), float(f)) for t, i, f in data["notes"]], tempo_bpm=bpm)
        else:
            with open(path, encoding="utf-8-sig") as fp:
                text = fp.read()
            score = lib("mqm").loads(text) if extension == ".mqm" else \
                lib("abcnotation").read_abc(text)
        score.validate_and_repair()
    except OSError as error:
        # Translators: spoken when a music file cannot be opened.
        raise ImportFailed(_("The file could not be opened: {reason}").format(
            reason=error.strerror or error))
    except Exception:
        # The readers meet files from anywhere; whatever trips them up means
        # the same to the user.
        # Translators: spoken when a music file is damaged or of another kind.
        raise ImportFailed(_("That file could not be understood."))
    if not any(t.notes for t in score.tracks):
        # Translators: spoken when an imported file holds no notes.
        raise ImportFailed(_("There are no notes in that file."))
    return score


def instrument_for(program, percussion):
    """The built-in instrument, on the right preset, for a General MIDI part."""
    if percussion:
        f = model.Fx(plugins.builtin("percussion"))
        f.preset = "Drum kit"
    else:
        f = model.Fx(plugins.soundfont())
        f.preset = lib("mqm").gm_name(program)
    return f


def score_to_tracks(score, start=0.0):
    """One track with one item for every part of the score that has notes."""
    tpq = float(score.ticks_per_quarter)
    tracks = []
    for part in score.tracks:
        if not part.notes:
            continue
        percussion = part.is_percussion or part.channel == 9
        made = "" if part.name else ("Percussion" if percussion
                                     else lib("mqm").gm_name(part.program))
        name = part.name or lib("saynames").say(made)
        t = model.Track(name, made=made)
        t.pan = round(max(-1.0, min(1.0, part.pan)), 3)
        if part.sound:              # a sampled instrument, from another keyboard's set
            t.fx = [model.Fx(dict(plugins.builtin("sampler"), path=part.sound))]
        else:
            t.fx = [instrument_for(part.program, percussion)]
        take = model.Take("midi", name)
        take.notes = [model.Note(n.start / tpq, n.duration / tpq, n.pitch_midi, n.cents,
                                 n.velocity / 127.0) for n in part.notes]
        take.sort()
        # Whole beats, so that items line up; the music itself is untouched.
        length = max(n.end for n in take.notes)
        t.clips = [model.Clip(take, start, float(int(length + 0.999)) or 1.0)]
        tracks.append(t)
    return tracks


def timeline(score):
    """(tempo, meter) as the project keeps them."""
    tpq = float(score.ticks_per_quarter)
    tempo = {model.clean(e.tick / tpq): round(e.bpm, 3) for e in score.tempos}
    meter = {model.clean(e.tick / tpq): (e.numerator, e.denominator)
             for e in score.time_signatures}
    tempo.setdefault(0.0, 120.0)
    meter.setdefault(0.0, (4, 4))
    return ([[b, tempo[b]] for b in sorted(tempo)],
            [[b, meter[b][0], meter[b][1]] for b in sorted(meter)])
