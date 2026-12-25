# -*- coding: UTF-8 -*-
"""Writing a project's notes as MIDI, Maqamusic text, MusicXML or ABC, with
their quarter tones. Sound is rendered by the engine, see actions_files.py."""

import os

from . import model
from .i18n import _, lib
from .projectfile import atomic_write
from .sync import midi_events

_TPQ = 960
FORMATS = (".mid", ".mqm", ".musicxml", ".abc")


def project_to_score(project, tracks=None, start=0.0, end=None):
    """What is heard: muted tracks and items stay out, loops are written out."""
    end = project.end() if end is None else end
    score = lib("score").Score(_TPQ)
    score.title = project.name
    score.maqam = project.maqam_at(start)[0]
    S = lib("score")

    def tick(beat):
        return int(round((beat - start) * _TPQ))
    score.tempos = [S.TempoEvent(0, project.bpm_at(start))] + [
        S.TempoEvent(tick(b), bpm) for b, bpm in project.tempo if start < b < end]
    _b, _bar, num, den = project.meter_at(start)
    score.time_signatures = [S.TimeSignature(0, num, den)] + [
        S.TimeSignature(tick(b), n, d) for b, n, d in project.meter if start < b < end]
    solo = any(t.solo for t in project.tracks)
    for t in project.tracks:
        if t.kind != "track" or (tracks is not None and t.id not in tracks):
            continue
        if tracks is None and (t.mute or (solo and not t.solo)):
            continue
        clips = [model.Clip.load(c) for c in t.frozen["clips"]] if t.frozen else t.clips
        instrument = t.instrument
        if t.frozen and instrument is None:
            instrument = next((f for f in map(model.Fx.load, t.frozen["fx"]) if f.instrument),
                              None)
        percussion = instrument is not None and instrument.desc.get("uid") == "percussion"
        program = lib("mqm").program_for_name(instrument.preset) if instrument else None
        notes = []
        for c in clips:
            if c.mute or c.kind != "midi":
                continue
            for e in midi_events(c)[0]:
                at = c.pos + e["p"]
                stop = min(at + e["len"], end)
                at = max(at, start)
                if stop - at < model.MIN_LEN / 2:
                    continue
                n = model.Note(at, stop - at, e["key"], e["cents"], e["vel"])
                if c.take.transpose:
                    n.set_pitch(n.pitch + c.take.transpose * 100.0)
                notes.append(n)
        if not notes:
            continue
        # Channel 10 is percussion in General MIDI, so melodies skip it.
        melodic = [ch for ch in range(16) if ch != 9]
        channel = 9 if percussion else melodic[
            len([x for x in score.tracks if not x.is_percussion]) % 15]
        part = S.Track(t.name, program or 0, channel, percussion)
        part.pan = t.pan
        for n in notes:
            part.add(S.Note(n.key, tick(n.p), max(1, int(round(n.len * _TPQ))),
                            max(1, int(round(n.vel * 127))), n.cents, channel))
        part.sort()
        score.add_track(part)
    return score


def write_score(score, path):
    extension = os.path.splitext(path)[1].lower()
    if extension in (".mid", ".midi"):
        lib("midifile").write_midi(score, path)
    elif extension == ".mqm":
        atomic_write(path, lib("mqm").dumps(score))
    elif extension in (".musicxml", ".xml"):
        lib("musicxml").write_musicxml(score, path)
    elif extension == ".abc":
        atomic_write(path, lib("abcnotation").write_abc(score))
    else:
        # Translators: an export file name with an unknown ending.
        raise ValueError(_("Unknown kind of file: {ending}").format(ending=extension))
