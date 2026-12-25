# -*- coding: UTF-8 -*-
"""Real audio effects for Maqamusic — a studio-grade rack in pure Python.

Everything here is honest DSP, not a fake label on a volume knob: the filters
are proper biquads built from the standard Audio-EQ-Cookbook formulas, the
compressor is a real envelope follower with attack/release and a soft knee, and
the modulated effects use an interpolated delay line so they sweep smoothly
instead of stepping.

This module has NO dependencies beyond the standard library, so it works inside
NVDA's frozen Python exactly as the rest of the add-on does.

Design notes
------------
* Everything processes a *block* of samples in place, so effects can be chained
  into a rack without allocating a new list per stage.
* Every effect is a small class with .process(buf) and .reset(). An effect that
  is bypassed costs almost nothing (a single flag test per block).
* Stereo is handled by running two instances (one per channel) where the effect
  is channel-independent, and by dedicated stereo classes where it is not
  (auto-pan, stereo widener).
* Sample rate is passed in, never assumed.
"""

import math

SAMPLE_RATE = 44100


# ---------------------------------------------------------------------------
# Biquad — the workhorse behind every filter and the parametric EQ
# ---------------------------------------------------------------------------

class Biquad(object):
    """A second-order IIR section, Direct Form I.

    Coefficients follow Robert Bristow-Johnson's Audio EQ Cookbook, which is the
    same maths every DAW's EQ is built on. Design once with one of the make_*
    methods, then call process() per block."""

    __slots__ = ("b0", "b1", "b2", "a1", "a2", "x1", "x2", "y1", "y2")

    def __init__(self):
        self.b0 = 1.0
        self.b1 = self.b2 = self.a1 = self.a2 = 0.0
        self.reset()

    def reset(self):
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0

    def _set(self, b0, b1, b2, a0, a1, a2):
        """Normalise by a0 so the difference equation needs no division."""
        if a0 == 0:
            a0 = 1e-12
        self.b0 = b0 / a0
        self.b1 = b1 / a0
        self.b2 = b2 / a0
        self.a1 = a1 / a0
        self.a2 = a2 / a0

    # -- designs ---------------------------------------------------------
    def _w0_alpha(self, freq, sr, q):
        # keep the corner safely inside the Nyquist limit, or the filter blows up
        freq = max(10.0, min(freq, sr * 0.45))
        q = max(0.05, q)
        w0 = 2.0 * math.pi * freq / sr
        return w0, math.sin(w0) / (2.0 * q), math.cos(w0)

    def make_lowpass(self, freq, sr=SAMPLE_RATE, q=0.7071):
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        self._set((1 - cw) / 2, 1 - cw, (1 - cw) / 2,
                  1 + alpha, -2 * cw, 1 - alpha)
        return self

    def make_highpass(self, freq, sr=SAMPLE_RATE, q=0.7071):
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        self._set((1 + cw) / 2, -(1 + cw), (1 + cw) / 2,
                  1 + alpha, -2 * cw, 1 - alpha)
        return self

    def make_bandpass(self, freq, sr=SAMPLE_RATE, q=1.0):
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        self._set(alpha, 0.0, -alpha, 1 + alpha, -2 * cw, 1 - alpha)
        return self

    def make_notch(self, freq, sr=SAMPLE_RATE, q=1.0):
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        self._set(1.0, -2 * cw, 1.0, 1 + alpha, -2 * cw, 1 - alpha)
        return self

    def make_peaking(self, freq, gain_db, sr=SAMPLE_RATE, q=1.0):
        """A bell: boost or cut a band, leaving everything else alone."""
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        A = 10.0 ** (gain_db / 40.0)
        self._set(1 + alpha * A, -2 * cw, 1 - alpha * A,
                  1 + alpha / A, -2 * cw, 1 - alpha / A)
        return self

    def make_lowshelf(self, freq, gain_db, sr=SAMPLE_RATE, q=0.7071):
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        A = 10.0 ** (gain_db / 40.0)
        sa = 2.0 * math.sqrt(A) * alpha
        self._set(A * ((A + 1) - (A - 1) * cw + sa),
                  2 * A * ((A - 1) - (A + 1) * cw),
                  A * ((A + 1) - (A - 1) * cw - sa),
                  (A + 1) + (A - 1) * cw + sa,
                  -2 * ((A - 1) + (A + 1) * cw),
                  (A + 1) + (A - 1) * cw - sa)
        return self

    def make_highshelf(self, freq, gain_db, sr=SAMPLE_RATE, q=0.7071):
        w0, alpha, cw = self._w0_alpha(freq, sr, q)
        A = 10.0 ** (gain_db / 40.0)
        sa = 2.0 * math.sqrt(A) * alpha
        self._set(A * ((A + 1) + (A - 1) * cw + sa),
                  -2 * A * ((A - 1) + (A + 1) * cw),
                  A * ((A + 1) + (A - 1) * cw - sa),
                  (A + 1) - (A - 1) * cw + sa,
                  2 * ((A - 1) - (A + 1) * cw),
                  (A + 1) - (A - 1) * cw - sa)
        return self

    # -- run -------------------------------------------------------------
    def process(self, buf):
        """Filter a block in place."""
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        x1, x2, y1, y2 = self.x1, self.x2, self.y1, self.y2
        for i, x in enumerate(buf):
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2 = x1
            x1 = x
            y2 = y1
            y1 = y
            buf[i] = y
        # flush denormals so the filter doesn't crawl once the signal stops
        if -1e-20 < y1 < 1e-20:
            y1 = 0.0
        if -1e-20 < y2 < 1e-20:
            y2 = 0.0
        self.x1, self.x2, self.y1, self.y2 = x1, x2, y1, y2
        return buf

    def response_db(self, freq, sr=SAMPLE_RATE):
        """The filter's gain at one frequency, in dB. Used for testing and for
        drawing/announcing an EQ curve."""
        w = 2.0 * math.pi * freq / sr
        cw1, sw1 = math.cos(-w), math.sin(-w)
        cw2, sw2 = math.cos(-2 * w), math.sin(-2 * w)
        nr = self.b0 + self.b1 * cw1 + self.b2 * cw2
        ni = self.b1 * sw1 + self.b2 * sw2
        dr = 1.0 + self.a1 * cw1 + self.a2 * cw2
        di = self.a1 * sw1 + self.a2 * sw2
        nm = math.sqrt(nr * nr + ni * ni)
        dm = math.sqrt(dr * dr + di * di) or 1e-12
        return 20.0 * math.log10(max(nm / dm, 1e-12))


# ---------------------------------------------------------------------------
# Parametric EQ
# ---------------------------------------------------------------------------

class ParametricEQ(object):
    """A studio EQ: low shelf, up to three sweepable bells, and a high shelf,
    plus optional high-pass and low-pass to clean the extremes.

    This is what the mixer's per-strip EQ now actually runs through — before, an
    EQ setting was stored but never applied to a single sample."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self._sections = []

    def configure(self, low_db=0.0, low_freq=120.0,
                  mid_db=0.0, mid_freq=1000.0, mid_q=1.0,
                  mid2_db=0.0, mid2_freq=3000.0, mid2_q=1.0,
                  high_db=0.0, high_freq=6000.0,
                  highpass=0.0, lowpass=0.0):
        """Build the filter chain. A band with 0 dB is skipped entirely, so an
        EQ that isn't doing anything costs nothing to run."""
        s = []
        if highpass and highpass > 20.0:
            s.append(Biquad().make_highpass(highpass, self.sr))
        if abs(low_db) > 0.01:
            s.append(Biquad().make_lowshelf(low_freq, low_db, self.sr))
        if abs(mid_db) > 0.01:
            s.append(Biquad().make_peaking(mid_freq, mid_db, self.sr, mid_q))
        if abs(mid2_db) > 0.01:
            s.append(Biquad().make_peaking(mid2_freq, mid2_db, self.sr, mid2_q))
        if abs(high_db) > 0.01:
            s.append(Biquad().make_highshelf(high_freq, high_db, self.sr))
        if lowpass and lowpass < self.sr * 0.45:
            s.append(Biquad().make_lowpass(lowpass, self.sr))
        self._sections = s
        self.enabled = bool(s)
        return self

    def reset(self):
        for b in self._sections:
            b.reset()

    def process(self, buf):
        if not self.enabled:
            return buf
        for b in self._sections:
            b.process(buf)
        return buf

    def response_db(self, freq):
        """Total EQ gain at a frequency — the sum of every section."""
        return sum(b.response_db(freq, self.sr) for b in self._sections)


# ---------------------------------------------------------------------------
# Dynamics
# ---------------------------------------------------------------------------

def _db_to_lin(db):
    return 10.0 ** (db / 20.0)


def _lin_to_db(x):
    return 20.0 * math.log10(max(abs(x), 1e-12))


class Compressor(object):
    """A real feed-forward compressor: peak/RMS detector, soft knee, attack and
    release in milliseconds, and makeup gain.

    Set ratio very high and attack very short and it behaves as a limiter, which
    is exactly what Limiter below does."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self.threshold_db = -18.0
        self.ratio = 3.0
        self.knee_db = 6.0
        self.makeup_db = 0.0
        self.set_times(10.0, 120.0)
        self._env_db = -80.0
        self.gain_reduction_db = 0.0   # readable, so the UI can announce it

    def set_times(self, attack_ms, release_ms):
        # one-pole smoothing coefficients
        a = max(0.1, float(attack_ms)) * 0.001 * self.sr
        r = max(1.0, float(release_ms)) * 0.001 * self.sr
        self._att = math.exp(-1.0 / a)
        self._rel = math.exp(-1.0 / r)
        return self

    def configure(self, threshold_db=-18.0, ratio=3.0, attack_ms=10.0,
                  release_ms=120.0, knee_db=6.0, makeup_db=0.0):
        self.threshold_db = float(threshold_db)
        self.ratio = max(1.0, float(ratio))
        self.knee_db = max(0.0, float(knee_db))
        self.makeup_db = float(makeup_db)
        self.set_times(attack_ms, release_ms)
        self.enabled = True
        return self

    def reset(self):
        self._env_db = -80.0
        self.gain_reduction_db = 0.0

    def _curve(self, level_db):
        """The static gain curve, with a soft (quadratic) knee."""
        t, r, k = self.threshold_db, self.ratio, self.knee_db
        over = level_db - t
        if k > 0 and -k / 2 <= over <= k / 2:
            # inside the knee: blend smoothly into compression
            x = over + k / 2
            return level_db - (1.0 - 1.0 / r) * (x * x) / (2.0 * k)
        if over <= 0:
            return level_db
        return t + over / r

    def process(self, buf):
        if not self.enabled:
            return buf
        att, rel = self._att, self._rel
        env = self._env_db
        makeup = _db_to_lin(self.makeup_db)
        max_gr = 0.0
        for i, x in enumerate(buf):
            lvl = _lin_to_db(x)
            # envelope follower in dB: fast to rise, slow to fall
            if lvl > env:
                env = lvl + att * (env - lvl)
            else:
                env = lvl + rel * (env - lvl)
            gr = self._curve(env) - env          # <= 0 dB
            if gr < max_gr:
                max_gr = gr
            buf[i] = x * _db_to_lin(gr) * makeup
        self._env_db = env
        self.gain_reduction_db = max_gr
        return buf


class Limiter(Compressor):
    """A true brickwall limiter. Use it on the master so nothing ever clips.

    A fast compressor alone is not quite a brickwall: with no lookahead the very
    first sample of a transient slips through before the envelope reacts, so the
    output overshoots the ceiling by a fraction of a dB. We therefore aim the
    compressor slightly below the ceiling AND apply a final hard clip exactly at
    it, so the guarantee is absolute rather than nearly true."""

    def configure(self, ceiling_db=-0.3, release_ms=50.0):
        self.ceiling = _db_to_lin(ceiling_db)
        Compressor.configure(
            self, threshold_db=ceiling_db - 1.0, ratio=200.0, attack_ms=0.2,
            release_ms=release_ms, knee_db=0.0, makeup_db=0.0)
        return self

    def process(self, buf):
        if not self.enabled:
            return buf
        Compressor.process(self, buf)
        c = getattr(self, "ceiling", 1.0)
        for i, x in enumerate(buf):
            if x > c:
                buf[i] = c
            elif x < -c:
                buf[i] = -c
        return buf


class Gate(object):
    """A noise gate: below the threshold the signal is faded out, so a quiet
    track doesn't add hiss to the mix."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self.threshold_db = -45.0
        self.set_times(2.0, 150.0)
        self._env = 0.0
        self._gain = 0.0

    def set_times(self, attack_ms, release_ms):
        a = max(0.1, float(attack_ms)) * 0.001 * self.sr
        r = max(1.0, float(release_ms)) * 0.001 * self.sr
        self._att = math.exp(-1.0 / a)
        self._rel = math.exp(-1.0 / r)
        return self

    def configure(self, threshold_db=-45.0, attack_ms=2.0, release_ms=150.0):
        self.threshold_db = float(threshold_db)
        self.set_times(attack_ms, release_ms)
        self.enabled = True
        return self

    def reset(self):
        self._env = 0.0
        self._gain = 0.0

    def process(self, buf):
        if not self.enabled:
            return buf
        thr = _db_to_lin(self.threshold_db)
        env, gain = self._env, self._gain
        att, rel = self._att, self._rel
        for i, x in enumerate(buf):
            a = abs(x)
            env = a if a > env else a + rel * (env - a)
            target = 1.0 if env > thr else 0.0
            c = att if target > gain else rel
            gain = target + c * (gain - target)
            buf[i] = x * gain
        self._env, self._gain = env, gain
        return buf


# ---------------------------------------------------------------------------
# Delay-line effects
# ---------------------------------------------------------------------------

class _DelayLine(object):
    """A circular buffer with fractional (linearly interpolated) read, which is
    what lets chorus and flanger sweep smoothly rather than click."""

    __slots__ = ("buf", "size", "pos")

    def __init__(self, max_samples):
        self.size = max(4, int(max_samples))
        self.buf = [0.0] * self.size
        self.pos = 0

    def clear(self):
        for i in range(self.size):
            self.buf[i] = 0.0
        self.pos = 0

    def write(self, x):
        self.buf[self.pos] = x
        self.pos += 1
        if self.pos >= self.size:
            self.pos = 0

    def read(self, delay_samples):
        d = delay_samples
        if d < 1.0:
            d = 1.0
        elif d > self.size - 2:
            d = self.size - 2
        p = self.pos - d
        while p < 0:
            p += self.size
        i = int(p)
        frac = p - i
        j = i + 1
        if j >= self.size:
            j = 0
        b = self.buf
        return b[i] + (b[j] - b[i]) * frac


class Delay(object):
    """An echo, with feedback and a damping filter in the feedback path so
    repeats get darker as they fade — the way a real echo does."""

    def __init__(self, sr=SAMPLE_RATE, max_ms=2000.0):
        self.sr = sr
        self.enabled = False
        self._line = _DelayLine(int(sr * max_ms / 1000.0) + 4)
        self._damp = Biquad().make_lowpass(6000.0, sr)
        self.time_ms = 300.0
        self.feedback = 0.35
        self.mix = 0.25

    def configure(self, time_ms=300.0, feedback=0.35, mix=0.25, damp_hz=6000.0):
        self.time_ms = max(1.0, float(time_ms))
        self.feedback = max(0.0, min(0.95, float(feedback)))
        self.mix = max(0.0, min(1.0, float(mix)))
        self._damp.make_lowpass(max(500.0, damp_hz), self.sr)
        self.enabled = True
        return self

    def reset(self):
        self._line.clear()
        self._damp.reset()

    def process(self, buf):
        if not self.enabled:
            return buf
        d = self.time_ms * 0.001 * self.sr
        line, fb, mix = self._line, self.feedback, self.mix
        one = [0.0]
        for i, x in enumerate(buf):
            wet = line.read(d)
            # damp the feedback so repeats darken naturally
            one[0] = wet
            self._damp.process(one)
            line.write(x + one[0] * fb)
            buf[i] = x * (1.0 - mix) + wet * mix
        return buf


class Modulated(object):
    """Chorus and flanger: a short delay whose length is swept by an LFO.

    A chorus uses a longer delay and a gentle sweep (it thickens); a flanger uses
    a very short delay and feedback (it whooshes). Same engine, different
    settings — which is exactly how they relate in real gear."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self._line = _DelayLine(int(sr * 0.05) + 4)   # up to 50 ms
        self._phase = 0.0
        self.configure()

    def configure(self, base_ms=12.0, depth_ms=4.0, rate_hz=0.6,
                  feedback=0.0, mix=0.35):
        self.base_ms = max(0.5, float(base_ms))
        self.depth_ms = max(0.0, float(depth_ms))
        self.rate_hz = max(0.01, float(rate_hz))
        self.feedback = max(-0.95, min(0.95, float(feedback)))
        self.mix = max(0.0, min(1.0, float(mix)))
        self.enabled = True
        return self

    def as_chorus(self):
        return self.configure(base_ms=14.0, depth_ms=4.0, rate_hz=0.5,
                              feedback=0.0, mix=0.4)

    def as_flanger(self):
        return self.configure(base_ms=2.0, depth_ms=1.6, rate_hz=0.25,
                              feedback=0.6, mix=0.45)

    def reset(self):
        self._line.clear()
        self._phase = 0.0

    def process(self, buf):
        if not self.enabled:
            return buf
        sr = self.sr
        inc = 2.0 * math.pi * self.rate_hz / sr
        base = self.base_ms * 0.001 * sr
        depth = self.depth_ms * 0.001 * sr
        line, fb, mix = self._line, self.feedback, self.mix
        ph = self._phase
        for i, x in enumerate(buf):
            d = base + depth * math.sin(ph)
            ph += inc
            wet = line.read(d)
            line.write(x + wet * fb)
            buf[i] = x * (1.0 - mix) + wet * mix
        if ph > 2.0 * math.pi:
            ph -= 2.0 * math.pi * int(ph / (2.0 * math.pi))
        self._phase = ph
        return buf


class Phaser(object):
    """A phaser: a chain of all-pass sections swept by an LFO, giving the classic
    hollow sweep. Different from a flanger — it notches rather than combs."""

    def __init__(self, sr=SAMPLE_RATE, stages=4):
        self.sr = sr
        self.enabled = False
        self.stages = max(2, int(stages))
        self._z = [0.0] * self.stages
        self._phase = 0.0
        self.configure()

    def configure(self, rate_hz=0.4, depth=0.7, feedback=0.3, mix=0.5,
                  low_hz=300.0, high_hz=2200.0):
        self.rate_hz = max(0.01, float(rate_hz))
        self.depth = max(0.0, min(1.0, float(depth)))
        self.feedback = max(-0.95, min(0.95, float(feedback)))
        self.mix = max(0.0, min(1.0, float(mix)))
        self.low_hz = low_hz
        self.high_hz = high_hz
        self.enabled = True
        return self

    def reset(self):
        self._z = [0.0] * self.stages
        self._phase = 0.0

    def process(self, buf):
        if not self.enabled:
            return buf
        sr = self.sr
        inc = 2.0 * math.pi * self.rate_hz / sr
        ph = self._phase
        z = self._z
        fb, mix = self.feedback, self.mix
        last = 0.0
        for i, x in enumerate(buf):
            lfo = (math.sin(ph) + 1.0) * 0.5 * self.depth
            ph += inc
            f = self.low_hz + (self.high_hz - self.low_hz) * lfo
            # one-pole all-pass coefficient for this centre frequency
            t = math.tan(math.pi * min(f, sr * 0.45) / sr)
            a = (t - 1.0) / (t + 1.0)
            y = x + last * fb
            for s in range(self.stages):
                zs = z[s]
                out = a * y + zs
                z[s] = y - a * out
                y = out
            last = y
            buf[i] = x * (1.0 - mix) + y * mix
        if ph > 2.0 * math.pi:
            ph -= 2.0 * math.pi * int(ph / (2.0 * math.pi))
        self._phase = ph
        self._z = z
        return buf


# ---------------------------------------------------------------------------
# Colour / saturation
# ---------------------------------------------------------------------------

class Saturator(object):
    """Warmth and grit. 'soft' is a smooth tube-like curve that thickens without
    obvious distortion; 'hard' clips; 'fold' wave-folds for something wilder;
    'crush' reduces bit depth for a lo-fi edge."""

    MODES = ("soft", "hard", "fold", "crush")

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self.configure()

    def configure(self, drive=2.0, mode="soft", mix=1.0, bits=8):
        self.drive = max(1.0, float(drive))
        self.mode = mode if mode in self.MODES else "soft"
        self.mix = max(0.0, min(1.0, float(mix)))
        self.bits = max(2, min(16, int(bits)))
        self.enabled = True
        return self

    def reset(self):
        pass

    def process(self, buf):
        if not self.enabled:
            return buf
        d, mode, mix = self.drive, self.mode, self.mix
        # compensate the level so more drive doesn't just mean "louder"
        comp = 1.0 / math.atan(d) if mode == "soft" else 1.0 / d
        if mode == "crush":
            levels = float(2 ** self.bits)
        for i, x in enumerate(buf):
            v = x * d
            if mode == "soft":
                w = math.atan(v) * comp
            elif mode == "hard":
                w = (1.0 if v > 1.0 else (-1.0 if v < -1.0 else v)) * comp * d
                w = max(-1.0, min(1.0, w))
            elif mode == "fold":
                # reflect back on itself once past the rails
                while v > 1.0 or v < -1.0:
                    if v > 1.0:
                        v = 2.0 - v
                    if v < -1.0:
                        v = -2.0 - v
                w = v
            else:  # crush
                w = round(x * levels) / levels
            buf[i] = x * (1.0 - mix) + w * mix
        return buf


# ---------------------------------------------------------------------------
# Modulation of level and position
# ---------------------------------------------------------------------------

class Tremolo(object):
    """Level modulation — the pulsing you hear on an electric piano or an oud
    tremolo. Depth 1.0 goes fully to silence at the trough."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self._phase = 0.0
        self.configure()

    def configure(self, rate_hz=5.0, depth=0.5, shape="sine"):
        self.rate_hz = max(0.01, float(rate_hz))
        self.depth = max(0.0, min(1.0, float(depth)))
        self.shape = shape
        self.enabled = True
        return self

    def reset(self):
        self._phase = 0.0

    def process(self, buf):
        if not self.enabled:
            return buf
        inc = 2.0 * math.pi * self.rate_hz / self.sr
        ph = self._phase
        d = self.depth
        square = (self.shape == "square")
        for i, x in enumerate(buf):
            s = math.sin(ph)
            if square:
                s = 1.0 if s >= 0 else -1.0
            g = 1.0 - d * (0.5 - 0.5 * s)
            buf[i] = x * g
            ph += inc
        if ph > 2.0 * math.pi:
            ph -= 2.0 * math.pi * int(ph / (2.0 * math.pi))
        self._phase = ph
        return buf


class AutoPan(object):
    """Sweeps the sound between the ears. Stereo by nature, so it takes both
    channels at once."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.enabled = False
        self._phase = 0.0
        self.configure()

    def configure(self, rate_hz=0.5, depth=0.8):
        self.rate_hz = max(0.01, float(rate_hz))
        self.depth = max(0.0, min(1.0, float(depth)))
        self.enabled = True
        return self

    def reset(self):
        self._phase = 0.0

    def process_stereo(self, left, right):
        if not self.enabled:
            return
        inc = 2.0 * math.pi * self.rate_hz / self.sr
        ph = self._phase
        d = self.depth
        for i in range(len(left)):
            pan = math.sin(ph) * d          # -1 .. +1
            ph += inc
            # equal-power panning keeps the loudness steady as it sweeps
            ang = (pan + 1.0) * 0.25 * math.pi
            gl, gr = math.cos(ang), math.sin(ang)
            m = (left[i] + right[i]) * 0.5
            left[i] = m * gl * 1.414
            right[i] = m * gr * 1.414
        if ph > 2.0 * math.pi:
            ph -= 2.0 * math.pi * int(ph / (2.0 * math.pi))
        self._phase = ph


class StereoWidth(object):
    """Widen or narrow the stereo image using mid/side. width 0 = mono,
    1 = unchanged, >1 = wider."""

    def __init__(self):
        self.enabled = False
        self.width = 1.0

    def configure(self, width=1.4):
        self.width = max(0.0, min(2.5, float(width)))
        self.enabled = True
        return self

    def reset(self):
        pass

    def process_stereo(self, left, right):
        if not self.enabled:
            return
        w = self.width
        for i in range(len(left)):
            m = (left[i] + right[i]) * 0.5
            s = (left[i] - right[i]) * 0.5 * w
            left[i] = m + s
            right[i] = m - s


# ---------------------------------------------------------------------------
# The rack
# ---------------------------------------------------------------------------

# Effects the user can insert, in a sensible signal order. The order matters:
# gate before compression, EQ before time effects, saturation before delay.
EFFECT_ORDER = ["gate", "eq", "compressor", "saturator",
                "phaser", "modulated", "delay", "tremolo"]

EFFECT_NAMES = {
    "gate": "Noise gate",
    "eq": "Equaliser",
    "compressor": "Compressor",
    "saturator": "Saturation",
    "phaser": "Phaser",
    "modulated": "Chorus / flanger",
    "delay": "Delay",
    "tremolo": "Tremolo",
    "autopan": "Auto-pan",
    "width": "Stereo width",
    "limiter": "Limiter",
}


class Rack(object):
    """A chain of effects for one track (or for the master bus).

    Only the effects you actually switch on are created, so an untouched track
    costs nothing. process() runs mono inserts; process_stereo() additionally
    runs the stereo-only ones."""

    def __init__(self, sr=SAMPLE_RATE):
        self.sr = sr
        self.units = {}          # name -> effect instance
        self.enabled = True

    # -- building --------------------------------------------------------
    def add(self, name):
        """Create (or fetch) one effect by name."""
        if name in self.units:
            return self.units[name]
        sr = self.sr
        mk = {
            "gate": lambda: Gate(sr),
            "eq": lambda: ParametricEQ(sr),
            "compressor": lambda: Compressor(sr),
            "limiter": lambda: Limiter(sr),
            "saturator": lambda: Saturator(sr),
            "phaser": lambda: Phaser(sr),
            "modulated": lambda: Modulated(sr),
            "delay": lambda: Delay(sr),
            "tremolo": lambda: Tremolo(sr),
            "autopan": lambda: AutoPan(sr),
            "width": lambda: StereoWidth(),
        }.get(name)
        if mk is None:
            return None
        u = mk()
        self.units[name] = u
        return u

    def remove(self, name):
        self.units.pop(name, None)

    def clear(self):
        self.units = {}

    def has_any(self):
        return any(getattr(u, "enabled", False) for u in self.units.values())

    def reset(self):
        for u in self.units.values():
            try:
                u.reset()
            except Exception:
                pass
        if getattr(self, "_mirror", None) is not None:
            self._mirror.reset()

    # -- running ---------------------------------------------------------
    def process(self, buf):
        """Run the mono insert chain, in the proper signal order."""
        if not self.enabled:
            return buf
        for name in EFFECT_ORDER:
            u = self.units.get(name)
            if u is not None and getattr(u, "enabled", False):
                u.process(buf)
        # a limiter, if present, always sits last
        lim = self.units.get("limiter")
        if lim is not None and lim.enabled:
            lim.process(buf)
        return buf

    def process_stereo(self, left, right):
        """Run the whole chain on a stereo pair: the mono inserts run on each
        side, then the stereo-only effects run across the pair."""
        if not self.enabled:
            return
        self.process(left)
        # the right channel needs its own filter state, so mirror the rack
        if not hasattr(self, "_mirror"):
            self._mirror = None
        # Rebuilt when units come or go, and re-synced when a setting changes:
        # otherwise an adjustment would be heard in the left ear only.
        now = [(k, id(u)) for k, u in sorted(self.units.items())]
        if self._mirror is None or self._mirror_keys != now:
            self._mirror = self._clone_for_right()
            self._mirror_keys = now
        else:
            for name, u in self._mirror.units.items():
                self._copy_settings(self.units[name], u)
        self._mirror.process(right)
        for name in ("autopan", "width"):
            u = self.units.get(name)
            if u is not None and getattr(u, "enabled", False):
                u.process_stereo(left, right)

    def _clone_for_right(self):
        """A second rack with identical settings but separate filter memory, so
        the two channels don't share state (which would collapse the stereo)."""
        r = Rack(self.sr)
        for name, u in self.units.items():
            if name in ("autopan", "width"):
                continue
            n = r.add(name)
            if n is None:
                continue
            self._copy_settings(u, n)
        return r

    @staticmethod
    def _copy_settings(u, n):
        """Copy every setting of effect u to n, leaving n's memory alone."""
        for slot in ("enabled", "threshold_db", "ratio", "knee_db",
                     "makeup_db", "drive", "mode", "mix", "bits",
                     "time_ms", "feedback", "rate_hz", "depth", "depth_ms",
                     "base_ms", "shape", "stages", "low_hz", "high_hz",
                     "ceiling", "_att", "_rel"):
            if hasattr(u, slot):
                setattr(n, slot, getattr(u, slot))
        if isinstance(u, ParametricEQ):
            old = n._sections
            if len(old) != len(u._sections):
                old = n._sections = [Biquad() for _ in u._sections]
            for a, b in zip(u._sections, old):
                _copy_coefs(a, b)
        elif isinstance(u, Delay):
            _copy_coefs(u._damp, n._damp)

    # -- presets ---------------------------------------------------------
    def apply_preset(self, name):
        """Musically useful starting points, named for what they do rather than
        for the knobs they move."""
        p = PRESETS.get(name)
        if not p:
            return False
        self.clear()
        for unit_name, kwargs in p:
            u = self.add(unit_name)
            if u is None:
                continue
            try:
                u.configure(**kwargs)
            except Exception:
                pass
        return True


def _copy_coefs(src, b):
    b.b0, b.b1, b.b2, b.a1, b.a2 = src.b0, src.b1, src.b2, src.a1, src.a2


# Ready-made racks. Each is a list of (effect, settings).
PRESETS = {
    "Warm oud": [
        ("eq", dict(low_db=2.0, low_freq=150.0, mid_db=-1.5, mid_freq=800.0,
                    high_db=1.5, high_freq=5000.0)),
        ("saturator", dict(drive=1.6, mode="soft", mix=0.4)),
        ("delay", dict(time_ms=180.0, feedback=0.2, mix=0.12)),
    ],
    "Breathy ney": [
        ("eq", dict(highpass=180.0, mid_db=2.0, mid_freq=2200.0, mid_q=0.9,
                    high_db=2.5, high_freq=7000.0)),
        ("delay", dict(time_ms=320.0, feedback=0.3, mix=0.22, damp_hz=4500.0)),
    ],
    "Big qanun": [
        ("eq", dict(low_db=1.0, low_freq=120.0, high_db=3.0, high_freq=6000.0)),
        ("modulated", dict(base_ms=16.0, depth_ms=3.0, rate_hz=0.35, mix=0.3)),
        ("delay", dict(time_ms=250.0, feedback=0.25, mix=0.18)),
    ],
    "Takht ensemble": [
        ("eq", dict(low_db=1.5, low_freq=140.0, mid_db=-1.0, mid_freq=500.0)),
        ("compressor", dict(threshold_db=-16.0, ratio=2.5, attack_ms=15.0,
                            release_ms=180.0, makeup_db=2.0)),
        ("width", dict(width=1.35)),
    ],
    "Tight percussion": [
        ("gate", dict(threshold_db=-40.0, attack_ms=1.0, release_ms=90.0)),
        ("compressor", dict(threshold_db=-12.0, ratio=4.0, attack_ms=3.0,
                            release_ms=80.0, makeup_db=3.0)),
        ("eq", dict(low_db=2.5, low_freq=90.0, high_db=2.0, high_freq=8000.0)),
    ],
    "Old radio": [
        ("eq", dict(highpass=400.0, lowpass=3200.0, mid_db=4.0,
                    mid_freq=1500.0, mid_q=1.4)),
        ("saturator", dict(drive=3.0, mode="soft", mix=0.7)),
    ],
    "Cassette": [
        ("eq", dict(highpass=90.0, lowpass=12000.0, high_db=-2.0,
                    high_freq=8000.0)),
        ("saturator", dict(drive=1.8, mode="soft", mix=0.5)),
        ("modulated", dict(base_ms=6.0, depth_ms=0.5, rate_hz=0.8, mix=0.15)),
    ],
    "Cavern": [
        ("delay", dict(time_ms=520.0, feedback=0.55, mix=0.4, damp_hz=3200.0)),
        ("width", dict(width=1.6)),
    ],
    "Psychedelic": [
        ("phaser", dict(rate_hz=0.3, depth=0.9, feedback=0.5, mix=0.6)),
        ("modulated", dict(base_ms=3.0, depth_ms=2.0, rate_hz=0.2,
                           feedback=0.5, mix=0.4)),
    ],
    "Master polish": [
        ("eq", dict(low_db=1.0, low_freq=100.0, high_db=1.5, high_freq=9000.0)),
        ("compressor", dict(threshold_db=-14.0, ratio=2.0, attack_ms=25.0,
                            release_ms=220.0, makeup_db=1.5)),
        ("limiter", dict(ceiling_db=-0.5, release_ms=60.0)),
    ],
}


def preset_names():
    return sorted(PRESETS.keys())
