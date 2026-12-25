# -*- coding: UTF-8 -*-
"""
automation.py — parameter automation over time (V3 BACKBONE, dormant).

Automation is what "breathes life into a static mix": a parameter (a track's
volume, its pan, a send level, a filter cutoff, the master) is given a curve of
values across the timeline, so it can swell, fade, sweep and pulse as the music
plays. This module models those curves and evaluates them at any moment.

Pure standard library and deterministic — fully unit-testable without audio.
Gated behind V3, not user-reachable yet.

Design:
  * AutomationPoint — a (time_seconds, value) breakpoint with a curve shape that
    governs how it approaches the NEXT point (linear, hold/step, or a smooth
    ease).
  * AutomationLane — an ordered list of points for one target parameter, with
    value_at(t) interpolation. Targets are addressed by a small descriptor
    (what, track index, extra) so a lane can point at "track 2 volume" or
    "master pan" or "bus reverb return".
  * AutomationData — all lanes for a project, with sampling helpers to turn the
    lanes into the value streams an engine applies while rendering.
"""

import math


# curve shapes for the segment leaving a point
LINEAR = "linear"
HOLD = "hold"        # step: keep this value until the next point
EASE = "ease"        # smooth S-curve (ease in/out)


def _ease(t):
    """Smoothstep 0..1 -> 0..1, zero slope at both ends."""
    return t * t * (3.0 - 2.0 * t)


class AutomationPoint(object):
    def __init__(self, time, value, shape=LINEAR):
        self.time = float(time)       # seconds
        self.value = float(value)
        self.shape = shape

    def copy(self):
        return AutomationPoint(self.time, self.value, self.shape)


class AutomationLane(object):
    """Automation for a single parameter.

    target is a dict like {"what": "volume", "track": 2} or
    {"what": "pan", "track": 0} or {"what": "send", "track": 1, "bus": "reverb"}
    or {"what": "master_gain"}. The lane itself does not interpret the target;
    it just carries it so the engine knows what to drive."""

    def __init__(self, target, default=0.0, name=""):
        self.target = dict(target)
        self.default = float(default)
        self.name = name
        self.points = []              # sorted by time

    # -- editing ---------------------------------------------------------
    def add(self, time, value, shape=LINEAR):
        p = AutomationPoint(time, value, shape)
        self.points.append(p)
        self.points.sort(key=lambda q: q.time)
        return p

    def clear(self):
        self.points = []

    def remove_near(self, time, tol=1e-3):
        """Remove the first point within tol seconds of time. Returns True if
        one was removed."""
        for i, p in enumerate(self.points):
            if abs(p.time - time) <= tol:
                del self.points[i]
                return True
        return False

    # -- evaluation ------------------------------------------------------
    def value_at(self, t):
        """The parameter's value at time t (seconds), interpolating between
        breakpoints according to each segment's shape. Before the first point we
        hold the first value; after the last, we hold the last."""
        pts = self.points
        if not pts:
            return self.default
        if t < pts[0].time:
            return pts[0].value
        if t >= pts[-1].time:
            return pts[-1].value
        # find the segment [a, b] containing t
        lo, hi = 0, len(pts) - 1
        # linear scan is fine for typical lane sizes; binary search for big ones
        for i in range(len(pts) - 1):
            a = pts[i]
            b = pts[i + 1]
            # the end belongs to the next point, so a held value steps on time
            if a.time <= t < b.time:
                if a.shape == HOLD:
                    return a.value
                frac = (t - a.time) / (b.time - a.time)
                if a.shape == EASE:
                    frac = _ease(frac)
                return a.value + (b.value - a.value) * frac
        return pts[-1].value

    def sample(self, start, end, step):
        """Return a list of (t, value) from start to end every `step` seconds —
        the stream an engine applies. Inclusive of start, exclusive of end+."""
        out = []
        t = start
        # guard against zero/negative step
        if step <= 0:
            return [(start, self.value_at(start))]
        n = int(math.ceil((end - start) / step))
        for i in range(n + 1):
            tt = start + i * step
            out.append((tt, self.value_at(tt)))
        return out


class AutomationData(object):
    """All automation lanes for a project."""

    def __init__(self):
        self.lanes = []               # list[AutomationLane]

    def add_lane(self, target, default=0.0, name=""):
        lane = AutomationLane(target, default, name)
        self.lanes.append(lane)
        return lane

    def lane_for(self, what, track=None, **extra):
        """Find an existing lane matching a target, or None."""
        for lane in self.lanes:
            tgt = lane.target
            if tgt.get("what") != what:
                continue
            if track is not None and tgt.get("track") != track:
                continue
            if all(tgt.get(k) == v for k, v in extra.items()):
                return lane
        return None

    def values_at(self, t):
        """A dict mapping each lane's target (as a tuple key) to its value at
        time t — a full snapshot of every automated parameter at that moment."""
        out = {}
        for lane in self.lanes:
            key = (lane.target.get("what"), lane.target.get("track"),
                   lane.target.get("bus"))
            out[key] = lane.value_at(t)
        return out

    def is_empty(self):
        return not any(lane.points for lane in self.lanes)
