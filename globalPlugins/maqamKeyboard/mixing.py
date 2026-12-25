# -*- coding: UTF-8 -*-
"""
mixing.py — a mixing console model (V3 BACKBONE, dormant).

A professional producer thinks in terms of a mixer: every track has a channel
strip with a fader (volume), a pan, mute and solo, an EQ, and sends to shared
effect busses (reverb, delay). This module is a headless, fully-tested model of
that console. It does not itself make sound; it computes the per-track gain/pan
and the routing that a future audio engine (or the existing mixer.py realtime
mixer) will read when rendering a Score.

Everything here is pure standard library and deterministic, so it can be unit
tested without audio hardware. It is gated behind V3 and not user-reachable yet.

Design:
  * ChannelStrip — one track's controls: gain (dB), pan (-1..+1), mute, solo,
    a 3-band EQ, and send levels to named busses.
  * Bus — a shared effect return (e.g. "reverb"), with its own return gain.
  * MixerModel — holds the strips and busses, resolves solo logic, and produces
    a flat "mix snapshot" (effective gain + pan per track, plus send amounts)
    that an engine can apply. Also supports a simple master strip.

dB and pan use the standard equal-power conventions so the numbers match what a
producer expects.
"""

import math


def db_to_gain(db):
    """Convert decibels to a linear amplitude factor. 0 dB = 1.0, -6 dB ~ 0.5."""
    return 10.0 ** (db / 20.0)


def gain_to_db(g):
    """Inverse of db_to_gain. Guards against log(0)."""
    if g <= 1e-6:
        return -120.0
    return 20.0 * math.log10(g)


def pan_gains(pan):
    """Equal-power pan law. pan -1 = hard left, 0 = centre, +1 = hard right.
    Returns (left_gain, right_gain), each 0..1, with constant perceived power."""
    p = max(-1.0, min(1.0, pan))
    # map -1..+1 to 0..pi/2
    angle = (p + 1.0) * (math.pi / 4.0)
    return (math.cos(angle), math.sin(angle))


class EQBand(object):
    """One parametric EQ band: a centre frequency, a gain in dB, and a Q (width).
    This is a description the audio engine will realise as a biquad filter; here
    it is just stored and validated."""

    def __init__(self, freq=1000.0, gain_db=0.0, q=1.0, kind="peak"):
        self.freq = float(freq)
        self.gain_db = float(gain_db)
        self.q = float(q)
        self.kind = kind          # "low_shelf", "peak", "high_shelf"

    def to_dict(self):
        return {"freq": self.freq, "gain_db": self.gain_db, "q": self.q, "kind": self.kind}


class ChannelStrip(object):
    """The controls for one track."""

    def __init__(self, name="", track_index=None):
        self.name = name
        self.track_index = track_index
        self.gain_db = 0.0        # fader, in dB
        self.pan = 0.0            # -1..+1
        self.mute = False
        self.solo = False
        # a simple, useful 3-band EQ (low shelf, mid peak, high shelf)
        self.eq = [EQBand(120.0, 0.0, 0.7, "low_shelf"),
                   EQBand(1000.0, 0.0, 1.0, "peak"),
                   EQBand(6000.0, 0.0, 0.7, "high_shelf")]
        self.sends = {}           # bus name -> send level (0..1)

    def set_send(self, bus_name, level):
        self.sends[bus_name] = max(0.0, min(1.0, level))

    def linear_gain(self):
        return db_to_gain(self.gain_db)


class Bus(object):
    """A shared effect return (reverb, delay, ...)."""

    def __init__(self, name, kind="reverb"):
        self.name = name
        self.kind = kind          # "reverb", "delay", "chorus", ...
        self.return_db = 0.0      # gain applied to the bus's output
        self.params = {}          # effect-specific parameters

    def linear_return(self):
        return db_to_gain(self.return_db)


class MixerModel(object):
    """The whole console: a strip per track, some shared busses, and a master."""

    def __init__(self):
        self.strips = []          # list[ChannelStrip]
        self.busses = {}          # name -> Bus
        self.master_gain_db = 0.0
        self.master_pan = 0.0

    # -- strips ----------------------------------------------------------
    def add_strip(self, name="", track_index=None):
        s = ChannelStrip(name, track_index)
        self.strips.append(s)
        return s

    def strip_for_track(self, track_index):
        for s in self.strips:
            if s.track_index == track_index:
                return s
        return None

    def ensure_strips_for_score(self, score):
        """Create a strip for every track in a Score that doesn't have one."""
        for ti, tr in enumerate(score.tracks):
            if self.strip_for_track(ti) is None:
                self.add_strip(name=getattr(tr, "name", "") or ("Track %d" % (ti + 1)),
                               track_index=ti)
        return self.strips

    # -- busses ----------------------------------------------------------
    def add_bus(self, name, kind="reverb"):
        b = Bus(name, kind)
        self.busses[name] = b
        return b

    # -- solo logic ------------------------------------------------------
    def any_solo(self):
        return any(s.solo for s in self.strips)

    def is_audible(self, strip):
        """A strip is heard if it is not muted and either nothing is soloed or it
        is itself soloed (standard solo-in-place behaviour)."""
        if strip.mute:
            return False
        if self.any_solo():
            return strip.solo
        return True

    # -- snapshot --------------------------------------------------------
    def snapshot(self):
        """Resolve the whole console into a flat, engine-ready description: for
        each audible track its left/right gain (fader * pan * master), its EQ
        bands, and its send amounts; plus the bus returns. This is what a render
        pass reads. Returns a plain dict so it is easy to test and serialise."""
        master = db_to_gain(self.master_gain_db)
        ml, mr = pan_gains(self.master_pan)
        tracks = {}
        for s in self.strips:
            if not self.is_audible(s):
                continue
            g = s.linear_gain()
            l, r = pan_gains(s.pan)
            tracks[s.track_index] = {
                "name": s.name,
                "gain": g,
                "left": g * l * master * ml,
                "right": g * r * master * mr,
                "eq": [b.to_dict() for b in s.eq],
                "sends": dict(s.sends),
            }
        busses = {name: {"kind": b.kind, "return": b.linear_return(),
                         "params": dict(b.params)}
                  for name, b in self.busses.items()}
        return {"tracks": tracks, "busses": busses,
                "master": {"gain": master, "pan": self.master_pan}}


def apply_to_score(score, mixer, automation=None, score_module=None):
    """Render a mixer (and optional automation) into a NEW Score whose note
    velocities reflect the mix — so the dormant console becomes audible through
    the ordinary note-velocity path of any engine, without a custom audio mixer.

    For each track:
      * muted/soloed-out tracks are dropped entirely;
      * every note's velocity is scaled by the channel's linear gain (and the
        master gain), so faders are heard;
      * the channel's pan is written onto the output track, so it is heard in
        stereo through the engine's normal per-note pan (the built-in engine and
        the SoundFont engine both render panned notes into the stereo image);
      * if automation is supplied, a volume lane for that track multiplies the
        velocity at each note's start time, so fades and swells are heard.

    EQ and sends are represented in the mix snapshot but are not applied here (they
    need per-band filtering that the velocity/pan path can't express); they remain
    preserved in the model. Returns the new Score (the input is left untouched).

    score_module is the score module to build with (passed in to avoid an import
    cycle); if None we try to import it.
    """
    if score_module is None:
        try:
            import score as score_module
        except Exception:
            from . import score as score_module

    snap = mixer.snapshot()
    master_gain = snap["master"]["gain"]
    master_pan = snap["master"].get("pan", 0.0)

    new = score_module.Score(ticks_per_quarter=getattr(score, "ticks_per_quarter", 480))
    try:
        tempos = getattr(score, "tempos", None)
        if tempos:
            new.tempos = [score_module.TempoEvent(t.tick, t.bpm) for t in tempos]
        if score.time_signatures:
            new.time_signatures = [
                score_module.TimeSignature(t.tick, t.numerator, t.denominator)
                for t in score.time_signatures]
        new.title, new.maqam = score.title, score.maqam
    except Exception:
        pass

    def _vol_lane_for(track_index):
        if automation is None:
            return None
        try:
            return automation.lane_for("volume", track=track_index)
        except Exception:
            return None

    for ti, tr in enumerate(score.tracks):
        tinfo = snap["tracks"].get(ti)
        if tinfo is None:
            # muted or soloed out — skip the whole track
            continue
        chan_gain = tinfo["gain"] * master_gain
        lane = _vol_lane_for(ti)
        nt = new.new_track(name=getattr(tr, "name", ""),
                           program=getattr(tr, "program", 0),
                           channel=getattr(tr, "channel", 0))
        nt.is_percussion = getattr(tr, "is_percussion", False)
        nt.bank = getattr(tr, "bank", 0)
        # carry the channel's stereo position onto the track so it is actually
        # heard. The strip stores pan as -1..+1; combine it with the master pan
        # (also -1..+1) and clamp. This is what makes panning audible now.
        try:
            strip_pan = 0.0
            for s in mixer.strips:
                if getattr(s, "track_index", None) == ti:
                    strip_pan = float(getattr(s, "pan", 0.0))
                    break
            combined = float(getattr(tr, "pan", 0.0)) + strip_pan + float(master_pan)
            nt.pan = -1.0 if combined < -1.0 else (1.0 if combined > 1.0 else combined)
        except Exception:
            pass
        for n in tr.notes:
            c = n.copy()
            g = chan_gain
            if lane is not None:
                try:
                    t_sec = score.ticks_to_seconds(n.start)
                    g *= max(0.0, lane.value_at(t_sec))
                except Exception:
                    pass
            c.velocity = max(1, min(127, int(round(c.velocity * g))))
            nt.add(c)
        nt.sort()
    return new
