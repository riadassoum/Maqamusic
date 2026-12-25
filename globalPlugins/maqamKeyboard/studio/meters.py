# -*- coding: UTF-8 -*-
"""Levels in words: peaks on request, a watcher that speaks up when something
clips, and the loudest moment of a playthrough."""

from . import model
from .base import Actions, Cannot, speaks
from .i18n import _
from .model import db_text, number


class MeterActions(Actions):

    def poll_meters(self):
        """Called about ten times a second while the music plays."""
        if self.transport not in ("playing", "recording") or self._metering:
            return
        self._metering = True

        def answered(ok, result):
            self._metering = False
            if ok:
                self.levels(result)
        self.sync.ask("meter.get", {}, answered)

    def reset_meters(self):
        """At every start, so that a level always belongs to this playthrough."""
        self._metering = False
        self.meters = {}
        self.loudest = {}           # track id -> (peak, beat)
        self.loudness = {}
        self.reduced = {}           # track id -> {fx id: most reduction so far, dB}
        self._clipped = set()

    def levels(self, result):
        beat = self.play_position()
        for tid, m in result.items():
            t = self.project.track(tid)
            if t is None or not isinstance(m, dict):
                continue
            self.meters[tid] = m
            most = self.reduced.setdefault(tid, {})
            for fid, db in (m.get("reduction") or {}).items():
                most[fid] = max(most.get(fid, 0.0), db)
            if tid == model.MASTER:
                self.loudness = {k: m[k] for k in ("lufsM", "lufsS", "lufsI", "truePeak")
                                 if m.get(k) is not None}
            peak = max(m.get("peakL", model.SILENCE), m.get("peakR", model.SILENCE))
            if peak > self.loudest.get(tid, (model.SILENCE, 0.0))[0]:
                self.loudest[tid] = (peak, beat)
            if (m.get("clip") or peak > 0.0) and tid not in self._clipped:
                # Once per track and playthrough; more would drown the music.
                self._clipped.add(tid)
                if self.watch_peaks:
                    # Translators: a warning that a track is too loud.
                    self.say(_("{name} clips: {level}, {where}").format(
                        name=t.name, level=db_text(peak), where=self._where(beat)))

    def toggle_peak_watch(self):
        self.watch_peaks = not self.watch_peaks
        # Translators: whether clipping is announced.
        return _("Clipping is announced") if self.watch_peaks else _("Clipping is not announced")

    def _need_levels(self, tid):
        if tid not in self.loudest:
            # Translators: refusal.
            raise Cannot(_("Nothing has been measured yet. Play first."))
        return self.loudest[tid]

    @speaks
    def peak_text(self, tid=None):
        """The level now while playing, and the highest since play began."""
        t = self._track(tid)
        peak, beat = self._need_levels(t.id)
        parts = []
        if self.transport in ("playing", "recording"):
            m = self.meters[t.id]
            parts.append(db_text(max(m.get("peakL", -150.0), m.get("peakR", -150.0))))
        # Translators: the highest level and where it was.
        parts.append(_("highest {level}, {where}").format(level=db_text(peak),
                                                          where=self._where(beat)))
        return ", ".join(parts)

    @speaks
    def reduction_text(self):
        """How much the dynamics effects of this track hold back now."""
        t = self._track()
        self._need_levels(t.id)
        now = self.meters.get(t.id, {}).get("reduction") or {}
        rows = [(f.name, now[f.id]) for f in t.fx if f.id in now]
        if not rows:
            # Translators: refusal. These are the names of built-in effects.
            raise Cannot(_("No built-in compressor, gate or limiter runs on this track."))
        most = self.reduced.get(t.id, {})
        text = []
        for (name, db), f in zip(rows, [f for f in t.fx if f.id in now]):
            if self.transport not in ("playing", "recording"):
                db = 0.0
            # Translators: how much an effect turns the sound down now, and at most
            # since play began.
            text.append(_("{name} {now} dB down, at most {most}").format(
                name=name, now=number(db, 1), most=number(most.get(f.id, 0.0), 1)))
        return ", ".join(text)

    @speaks
    def loudness_text(self):
        self._need_levels(model.MASTER)
        parts = []
        if self.loudness.get("lufsI", -150) > -100:
            # Translators: loudness of the whole playthrough, in LUFS.
            parts.append(_("{n} LUFS overall").format(n=number(self.loudness["lufsI"], 1)))
        if self.loudness.get("lufsS", -150) > -100:
            # Translators: loudness of the last three seconds, in LUFS.
            parts.append(_("{n} in the last 3 seconds").format(
                n=number(self.loudness["lufsS"], 1)))
        if "truePeak" in self.loudness:
            parts.append(_("true peak {level}").format(level=db_text(self.loudness["truePeak"])))
        return ", ".join(parts) or db_text(model.SILENCE)

    @speaks
    def go_loudest(self):
        """To the loudest moment of the playthrough on this track."""
        t = self._track()
        peak, beat = self._need_levels(t.id)
        self.place_cursor(beat)
        # Translators: where a track was loudest.
        return _("{name} was loudest here: {level}, {where}").format(
            name=t.name, level=db_text(peak), where=self._where())

    @speaks
    def compare_levels(self):
        """Every track by its highest peak, loudest first."""
        self._need_levels(model.MASTER)
        rows = sorted(((peak, tid) for tid, (peak, _b) in self.loudest.items()
                       if tid != model.MASTER), reverse=True)
        return ", ".join("%s %s" % (self.project.track(tid).name, db_text(peak))
                         for peak, tid in rows if self.project.track(tid)) \
            or db_text(model.SILENCE)
