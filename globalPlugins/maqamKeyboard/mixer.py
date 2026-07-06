# -*- coding: UTF-8 -*-
# Real-time polyphonic audio mixer using the Windows waveOut API via ctypes.
# Dependency-free. Lets multiple voices (notes, drone, percussion) sound at the
# SAME time by mixing them in Python and streaming the result to one device.
#
# IMPORTANT lessons baked in:
#  * Every winmm function has explicit argtypes/restype. Without this, 64-bit
#    Python truncates pointer arguments to 32 bits and waveOut silently fails
#    (this was the cause of "no sound"). Declaring signatures is mandatory.
#  * Buffers and WAVEHDRs are kept referenced for their whole life so the GC
#    can't free memory the audio driver is still reading.
#  * We re-read the driver's WHDR_DONE flag from the live struct each pass to
#    know which buffers are free to refill.
#  * Everything is guarded; on any failure the mixer marks itself unavailable
#    so the caller falls back to the simple winmm file player.

import threading
import math
import struct
import array as _arraymod
import os

try:
    import ctypes
    from ctypes import wintypes
    _OK_IMPORT = (os.name == "nt")
except Exception:
    _OK_IMPORT = False

SAMPLE_RATE = 44100   # full quality, matches the web version's pitch accuracy
# Latency vs. glitch-resistance is a balance. Pure-Python mixing runs under the
# GIL and is subject to scheduling jitter, so the mixer thread must refill freed
# buffers promptly or the output underruns (an audible glitch). We keep the queue
# shallow for low latency (4 small blocks ≈ 46 ms) and make the mixer thread
# reliable: it runs at high priority, mixes the next block AHEAD of time into a
# spare, and blocks on a short timed wait so it wakes the instant a buffer frees.
BLOCK = 512
CHANNELS = 2          # stereo, so the reverb can be wide (decorrelated L/R)
BITS = 16
MAX_VOICES = 24
# Plucked/struck notes ring for their full decay and pile up during fast runs
# and glides. Cap them below the hard ceiling so the mix stays light and never
# overruns (the cause of glide lag). Held/looping instruments are not affected.
PLUCK_SOFT_CAP = 14
MASTER = 0.9
NUM_BUFFERS = 6

WHDR_DONE = 0x00000001
WHDR_PREPARED = 0x00000002
WAVE_MAPPER = 0xFFFFFFFF
WAVE_FORMAT_PCM = 1

if _OK_IMPORT:
    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", wintypes.WORD),
            ("nChannels", wintypes.WORD),
            ("nSamplesPerSec", wintypes.DWORD),
            ("nAvgBytesPerSec", wintypes.DWORD),
            ("nBlockAlign", wintypes.WORD),
            ("wBitsPerSample", wintypes.WORD),
            ("cbSize", wintypes.WORD),
        ]

    class WAVEHDR(ctypes.Structure):
        pass
    WAVEHDR._fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_void_p),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_void_p),
    ]

    HWAVEOUT = ctypes.c_void_p
    LPWAVEHDR = ctypes.POINTER(WAVEHDR)

    def _bind_winmm(winmm):
        """Declare argtypes/restype so 64-bit pointer args aren't truncated.
        This is the critical fix for silent output on modern (64-bit) NVDA."""
        winmm.waveOutOpen.argtypes = [
            ctypes.POINTER(HWAVEOUT), wintypes.UINT,
            ctypes.POINTER(WAVEFORMATEX), ctypes.c_void_p,
            ctypes.c_void_p, wintypes.DWORD]
        winmm.waveOutOpen.restype = wintypes.UINT
        winmm.waveOutPrepareHeader.argtypes = [HWAVEOUT, LPWAVEHDR, wintypes.UINT]
        winmm.waveOutPrepareHeader.restype = wintypes.UINT
        winmm.waveOutUnprepareHeader.argtypes = [HWAVEOUT, LPWAVEHDR, wintypes.UINT]
        winmm.waveOutUnprepareHeader.restype = wintypes.UINT
        winmm.waveOutWrite.argtypes = [HWAVEOUT, LPWAVEHDR, wintypes.UINT]
        winmm.waveOutWrite.restype = wintypes.UINT
        winmm.waveOutReset.argtypes = [HWAVEOUT]
        winmm.waveOutReset.restype = wintypes.UINT
        winmm.waveOutClose.argtypes = [HWAVEOUT]
        winmm.waveOutClose.restype = wintypes.UINT


# --- Wavetable cache: one cycle of the summed partials per timbre. Computing
# the partial sum with sin() is expensive; doing it ONCE per timbre and then
# reading the table during playback is far cheaper, which removes the lag on
# heavy chords while keeping full timbre quality. ---
_WAVETABLE_LEN = 2048
_wavetable_cache = {}


def _get_wavetable(partials):
    # key on the partial shape (rounded) so identical timbres share a table
    key = tuple(round(p, 3) for p in partials)
    t = _wavetable_cache.get(key)
    if t is not None:
        return t
    psum = sum(p for p in partials if p > 0) or 1.0
    norm = 1.0 / max(1.0, psum * 0.5)
    two_pi = 2.0 * math.pi
    # Give each harmonic a fixed, distinct starting phase instead of aligning
    # them all at zero. Real instruments have dispersed harmonic phases; aligned
    # phases pile every harmonic's peak at the same instant, which sounds buzzy
    # and synthetic. Dispersing them keeps the same spectrum but a warmer, more
    # natural waveform. A deterministic sequence keeps the table cacheable.
    phases = []
    seed = 0x2545F4914F6CDD1D
    for k in range(len(partials)):
        seed = (1103515245 * seed + 12345) & 0x7fffffff
        phases.append((seed / 0x7fffffff) * two_pi)
    table = [0.0] * _WAVETABLE_LEN
    for i in range(_WAVETABLE_LEN):
        ph = two_pi * i / _WAVETABLE_LEN
        s = 0.0
        for k, a in enumerate(partials):
            if a > 0:
                s += a * math.sin(ph * (k + 1) + phases[k])
        table[i] = s * norm
    _wavetable_cache[key] = table
    return table


def _dark_partials(partials):
    """A fundamental-heavy version of the spectrum: upper harmonics strongly
    reduced. Crossfading from the full (bright) table to this (dark) one as a
    note decays mimics how a plucked string loses its highs over time — the
    main thing that distinguishes oud, qanun, buzuq, etc."""
    out = []
    for k, a in enumerate(partials):
        # keep fundamental; attenuate each higher harmonic progressively
        out.append(a * (0.4 ** k))
    return out


class Voice(object):
    __slots__ = ("table", "dark_table", "tlen", "tstep", "tstep_base", "tstep2_base",
                 "tpos", "pos", "length",
                 "sustain", "loop", "decay_samp", "rate", "noise",
                 "_seed", "amp", "atk", "_releasing", "_rel_pos", "_rel_len",
                 "breath", "_bphase", "bright_rate", "_bright_cur",
                 "tpos2", "tstep2", "detune", "swell",
                 "_env", "_env_mult", "_bright_mult", "_binc", "_atk_inv", "_rel_inv",
                 "vibrato", "_vphase", "_vinc", "vib_depth", "bend",
                 "panl", "panr", "no_bend")

    def __init__(self, freq, partials, decay, sustain, noise, amp, loop=False,
                 attack=0.006, breath=False, bright=2.5, detune=0.0, swell=0.0,
                 vibrato=0.0, vib_depth=0.0, pan=0.0):
        self.table = _get_wavetable(partials)
        # darker (fundamental-heavy) version, for spectral decay over time
        self.dark_table = _get_wavetable(_dark_partials(partials))
        self.tlen = _WAVETABLE_LEN
        self.tstep = freq * _WAVETABLE_LEN / SAMPLE_RATE
        # pitch bend: a multiplier on the playback step. 1.0 = no bend. The base
        # step is kept so the bend can be changed live (pitch wheel) without
        # losing the note's original pitch.
        self.bend = 1.0
        self.no_bend = False  # drone voices set this so the pitch wheel skips them
        self.tstep_base = self.tstep
        self.tpos = 0.0
        self.pos = 0
        # second detuned oscillator (musette/chorus). detune is in cents; a few
        # cents apart makes two reeds "beat" against each other, the signature
        # shimmer of an accordion. 0 = disabled (single oscillator).
        self.detune = detune
        self.tpos2 = 0.0
        if detune:
            f2 = freq * (2.0 ** (detune / 1200.0))
            self.tstep2 = f2 * _WAVETABLE_LEN / SAMPLE_RATE
        else:
            self.tstep2 = 0.0
        self.tstep2_base = self.tstep2
        # bellows swell depth: slow amplitude rise/fall like working the bellows
        self.swell = swell
        self.sustain = sustain
        self.loop = loop
        self.decay_samp = max(1, int(decay * SAMPLE_RATE))
        if loop:
            self.length = 1 << 30
        else:
            ring = max(2.2, decay * 2.0) if sustain else decay
            self.length = max(1, int(ring * SAMPLE_RATE))
        self.rate = 2.2 if sustain else 4.0
        self.bright_rate = bright
        self.noise = noise
        self._seed = 12345
        self.amp = amp
        self.atk = max(1, int(attack * SAMPLE_RATE))
        self.breath = breath
        self._bphase = 0.0
        self._releasing = False
        self._rel_pos = 0
        self._rel_len = int(0.04 * SAMPLE_RATE)
        self._bright_cur = 1.0
        # ---- precomputed values for the cheap per-sample loop ----
        decay_s = max(0.05 * SAMPLE_RATE, self.decay_samp)
        # per-sample multiplier so that env *= mult each sample == exp(-rate*p/decay_s)
        self._env_mult = math.exp(-self.rate / decay_s)
        self._bright_mult = math.exp(-self.bright_rate / decay_s)
        self._env = 1.0
        self._binc = 5.0 * 2.0 * math.pi / SAMPLE_RATE
        self._atk_inv = 1.0 / float(self.atk)
        self._rel_inv = 1.0 / float(max(1, self._rel_len))
        # vibrato (gentle pitch movement on sustained tones, for realism)
        self.vibrato = vibrato
        self.vib_depth = vib_depth
        self._vphase = 0.0
        self._vinc = (vibrato * 2.0 * math.pi / SAMPLE_RATE) if vibrato else 0.0
        # equal-power stereo pan: -1 hard left, 0 centre, +1 hard right. Stored as
        # precomputed left/right gains so the per-sample mix stays cheap.
        self.set_pan(pan)

    def set_pan(self, pan):
        """Set this voice's stereo position (-1 left .. +1 right) using an
        equal-power law, so a centred voice is not louder than a panned one."""
        p = -1.0 if pan < -1.0 else (1.0 if pan > 1.0 else pan)
        angle = (p + 1.0) * (math.pi / 4.0)
        self.panl = math.cos(angle)
        self.panr = math.sin(angle)

    def set_bend(self, semitones):
        """Bend this voice by a number of semitones (can be fractional and
        negative). Recomputes the playback step from the stored base so repeated
        bends don't accumulate error — the pitch wheel sets an absolute bend."""
        self.bend = 2.0 ** (semitones / 12.0)
        self.tstep = self.tstep_base * self.bend
        if self.tstep2_base:
            self.tstep2 = self.tstep2_base * self.bend

    def begin_release(self):
        """Start a short fade-out (used when a held/looped note ends)."""
        if not self._releasing:
            self._releasing = True
            self._rel_pos = 0

    def done(self):
        if self._releasing:
            return self._rel_pos >= self._rel_len
        # finished if it ran past its length, or (for decaying notes) once it
        # has faded below audibility — no point spending CPU on silent voices,
        # which is exactly what piles up during fast plucked runs.
        if self.pos >= self.length:
            return True
        if not self.loop and self.pos > self.atk and self._env < 0.0006:
            return True
        return False

    def render_into(self, buf):
        """Add this voice's samples into the float buffer `buf`. Table lookup
        with a bright-to-dark crossfade so the timbre evolves as it decays.
        A second, slightly detuned oscillator (when enabled) gives the beating
        'musette' shimmer of an accordion; a slow swell mimics the bellows.

        The envelopes use incremental multiplication instead of calling exp()
        every sample, which makes each voice much cheaper — important when many
        plucked notes overlap (fast runs/glides)."""
        table = self.table
        dark = self.dark_table
        tlen = self.tlen
        tstep = self.tstep
        atk = self.atk
        amp = self.amp
        noise = self.noise
        looping = self.loop
        breath = self.breath
        detune = self.detune
        tstep2 = self.tstep2
        swell = self.swell
        n = len(buf)
        tpos = self.tpos
        tpos2 = self.tpos2
        bphase = self._bphase
        binc = self._binc
        bcur = self._bright_cur
        # per-sample decay multipliers (computed once per voice, in __init__)
        env_mult = self._env_mult
        bright_mult = self._bright_mult
        env = self._env
        seed = self._seed
        # vibrato: a slow pitch wobble. vib_depth is a small fractional pitch
        # deviation; only applied when the instrument asks for it.
        vibrato = self.vibrato
        vinc = self._vinc
        vphase = self._vphase
        vdepth = self.vib_depth
        # keep table positions in range without per-sample modulo
        if tpos >= tlen:
            tpos %= tlen
        if tpos2 >= tlen:
            tpos2 %= tlen
        for i in range(n):
            if self._releasing:
                if self._rel_pos >= self._rel_len:
                    break
                fr = self._rel_pos * self._rel_inv
                env = 0.5 + 0.5 * math.cos(math.pi * fr)
                self._rel_pos += 1
                btarget = 0.0 if not looping else bcur
            else:
                p = self.pos
                if p >= self.length:
                    break
                if p < atk:
                    # smooth raised-cosine attack
                    fr = p * self._atk_inv
                    env = 0.5 - 0.5 * math.cos(math.pi * fr)
                    btarget = 1.0
                elif looping:
                    env = 1.0
                    btarget = 1.0
                else:
                    # exponential decay by repeated multiply (no exp() per sample)
                    env *= env_mult
                    btarget = bcur * bright_mult
                self.pos = p + 1
            bcur += (btarget - bcur) * 0.012
            e = env
            if breath or swell:
                if breath:
                    e *= (1.0 + 0.08 * math.sin(bphase))
                if swell:
                    e *= (1.0 + swell * math.sin(bphase * 0.46))
                bphase += binc
            # primary oscillator: blend bright and dark tables by brightness
            idx = int(tpos)
            frac = tpos - idx
            i1 = idx + 1
            if i1 >= tlen:
                i1 = 0
            t_i0 = table[idx]; t_i1 = table[i1]
            d_i0 = dark[idx];  d_i1 = dark[i1]
            sb = t_i0 + (t_i1 - t_i0) * frac
            sd = d_i0 + (d_i1 - d_i0) * frac
            s = sd + (sb - sd) * bcur
            if vibrato:
                # gentle pitch wobble: scale the advance by a slow sine
                step = tstep * (1.0 + vdepth * math.sin(vphase))
                vphase += vinc
                tpos += step
            else:
                tpos += tstep
            if tpos >= tlen:
                tpos -= tlen
            # second detuned oscillator (musette) — adds beating shimmer
            if detune:
                idx2 = int(tpos2)
                f2 = tpos2 - idx2
                j1 = idx2 + 1
                if j1 >= tlen:
                    j1 = 0
                a0 = table[idx2]; a1 = table[j1]
                s2 = a0 + (a1 - a0) * f2
                s = (s + s2) * 0.5
                tpos2 += tstep2
                if tpos2 >= tlen:
                    tpos2 -= tlen
            if noise:
                seed = (1103515245 * seed + 12345) & 0x7fffffff
                s += ((seed / 0x3fffffff) - 1.0) * noise
            buf[i] += s * e * amp
        self.tpos = tpos
        self.tpos2 = tpos2
        self._bphase = bphase
        self._bright_cur = bcur
        self._env = env
        self._seed = seed
        self._vphase = vphase


class Mixer(object):
    def __init__(self):
        self.available = False
        self.last_error = ""
        self._voices = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._hwaveout = None
        self._winmm = None
        self._thread = None
        self._master = MASTER
        self._buffers = []
        self._headers = []
        # algorithmic reverb (Schroeder): parallel comb filters feeding series
        # allpass filters. Off by default; the host can enable it and set the mix.
        self._reverb_on = False
        self._reverb_mix = 0.25
        self._init_reverb()
        # stereo echo (tempo-style delay) — distinct from reverb. Gives the
        # rhythmic, studio "ping-pong" repeats. Off by default.
        self._echo_on = False
        self._echo_mix = 0.32          # how loud the echoes are
        self._echo_feedback = 0.42     # how many repeats (0..0.9)
        self._echo_time_ms = 300.0     # delay between repeats
        self._init_echo()
        # stereo width: when on, the centred (mono) part of the mix is decorrelated
        # between L and R with a short Haas delay, so the built-in engine sounds
        # like a real stereo instrument rather than the identical mono signal in
        # both speakers. A few milliseconds is enough for a wide image without an
        # audible echo. On by default.
        self._stereo_width = True
        # two DIFFERENT short delays, one per side, so the channels genuinely
        # decorrelate (using the same delay on both would leave them identical).
        self._width_delayL = max(1, int(SAMPLE_RATE * 0.010))  # ~10 ms on the left
        self._width_delayR = max(1, int(SAMPLE_RATE * 0.017))  # ~17 ms on the right
        self._width_bufL = [0.0] * self._width_delayL
        self._width_bufR = [0.0] * self._width_delayR
        self._width_posL = 0
        self._width_posR = 0
        if not _OK_IMPORT:
            self.last_error = "not Windows"
            return
        try:
            self._winmm = ctypes.windll.winmm
            _bind_winmm(self._winmm)
            # Raise the system timer resolution to 1 ms. By default Windows wakes
            # sleeping threads on a ~15 ms tick, which is longer than one audio
            # block — so a short sleep in the mixer thread could overshoot and let
            # a buffer drain, causing a glitch. timeBeginPeriod(1) makes short
            # waits actually short, which is the key to glitch-free low latency.
            try:
                self._winmm.timeBeginPeriod(1)
                self._timer_raised = True
            except Exception:
                self._timer_raised = False
            self._open()
            self.available = True
            self._thread = threading.Thread(target=self._run)
            self._thread.daemon = True
            # raise the mixer thread's priority so audio refills win over other
            # background work (best-effort; ignored if it fails)
            self._thread.start()
            self._boost_thread_priority()
        except Exception as e:
            self.last_error = repr(e)
            self.available = False

    def _boost_thread_priority(self):
        """Best-effort: raise the audio thread to time-critical priority so it
        refills buffers reliably even when the machine is busy."""
        try:
            import ctypes as _c
            kernel32 = _c.windll.kernel32
            THREAD_PRIORITY_TIME_CRITICAL = 15
            handle = kernel32.GetCurrentThread()
            # the thread that just started calls this indirectly; instead set
            # priority from within the run loop where we have the right thread.
            self._want_priority = True
        except Exception:
            self._want_priority = False

    def _open(self):
        fmt = WAVEFORMATEX()
        fmt.wFormatTag = WAVE_FORMAT_PCM
        fmt.nChannels = CHANNELS
        fmt.nSamplesPerSec = SAMPLE_RATE
        fmt.wBitsPerSample = BITS
        fmt.nBlockAlign = CHANNELS * BITS // 8
        fmt.nAvgBytesPerSec = SAMPLE_RATE * fmt.nBlockAlign
        fmt.cbSize = 0
        h = HWAVEOUT()
        res = self._winmm.waveOutOpen(ctypes.byref(h), WAVE_MAPPER,
                                      ctypes.byref(fmt), None, None, 0)
        if res != 0:
            raise RuntimeError("waveOutOpen failed: %d" % res)
        self._hwaveout = h
        # each frame is CHANNELS samples; a block holds BLOCK frames
        nbytes = BLOCK * CHANNELS * (BITS // 8)
        for _ in range(NUM_BUFFERS):
            data = ctypes.create_string_buffer(nbytes)
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(data, ctypes.c_char_p)
            hdr.dwBufferLength = nbytes
            hdr.dwFlags = 0
            res = self._winmm.waveOutPrepareHeader(self._hwaveout,
                                                   ctypes.byref(hdr),
                                                   ctypes.sizeof(hdr))
            if res != 0:
                raise RuntimeError("waveOutPrepareHeader failed: %d" % res)
            # mark free so the run loop fills it on the first pass
            hdr.dwFlags |= WHDR_DONE
            self._buffers.append(data)
            self._headers.append(hdr)

    def _mix_block(self):
        # mono dry mix of all voices.
        # Render all voices into a mono buffer under a single short lock. We
        # keep the lock only for the render loop itself (a few ms at most) and
        # nothing else, so add_voice from the rhythm/metronome threads waits at
        # most one block — which is fine. The earlier two-phase scheme added a
        # second lock and a list rebuild every block, which COST more than it
        # saved and caused glitching; this is the simpler, faster path.
        buf = [0.0] * BLOCK
        # Stereo: voices with a non-centred pan are rendered into separate left
        # and right accumulators so they sit in the stereo image; centred voices
        # go to the shared mono buffer (the common, cheapest case — live playing
        # is centred). panL/panR stay None unless some voice is actually panned,
        # so nothing slows down when stereo isn't in use.
        panL = None
        panR = None
        with self._lock:
            voices = self._voices
            alive = []
            scratch = None
            for v in voices:
                pl = v.panl
                pr = v.panr
                # treat near-centre (both gains ~0.707) as centred → mono path
                if pl is None or abs(pl - pr) < 1e-3:
                    v.render_into(buf)
                else:
                    if panL is None:
                        panL = [0.0] * BLOCK
                        panR = [0.0] * BLOCK
                        scratch = [0.0] * BLOCK
                    else:
                        for i in range(BLOCK):
                            scratch[i] = 0.0
                    v.render_into(scratch)
                    for i in range(BLOCK):
                        s = scratch[i]
                        panL[i] += s * pl
                        panR[i] += s * pr
                if not v.done():
                    alive.append(v)
            if len(alive) != len(voices):
                self._voices = alive
        master = self._master
        reverb_on = self._reverb_on
        echo_on = self._echo_on

        # ---- fast path: no effects -> one tight loop straight to int16 ----
        if not reverb_on and not echo_on:
            ints = [0] * (BLOCK * 2)
            width = self._stereo_width
            if panL is None and not width:
                # all centred, no widening: left == right (plain mono-in-both)
                for i in range(BLOCK):
                    s = buf[i] * master
                    if s > 1.0: s = 1.0
                    elif s < -1.0: s = -1.0
                    v = int(s * 32767)
                    k = i + i
                    ints[k] = v
                    ints[k + 1] = v
            elif panL is None and width:
                # centred content, widened: subtract a short, DIFFERENTLY-delayed
                # copy from each side. Because the two delays differ, the left and
                # right outputs decorrelate into a real stereo image, while the
                # (L+R) sum stays close to the original for mono listeners.
                wdL = self._width_delayL
                wdR = self._width_delayR
                wbufL = self._width_bufL
                wbufR = self._width_bufR
                wposL = self._width_posL
                wposR = self._width_posR
                for i in range(BLOCK):
                    c = buf[i]
                    dL = wbufL[wposL]
                    dR = wbufR[wposR]
                    wbufL[wposL] = c
                    wbufR[wposR] = c
                    wposL += 1
                    if wposL >= wdL:
                        wposL = 0
                    wposR += 1
                    if wposR >= wdR:
                        wposR = 0
                    l = (c - 0.35 * dL) * master
                    r = (c - 0.35 * dR) * master
                    if l > 1.0: l = 1.0
                    elif l < -1.0: l = -1.0
                    if r > 1.0: r = 1.0
                    elif r < -1.0: r = -1.0
                    k = i + i
                    ints[k] = int(l * 32767)
                    ints[k + 1] = int(r * 32767)
                self._width_posL = wposL
                self._width_posR = wposR
            else:
                # mix the centred mono buffer (split equally) with the panned L/R
                for i in range(BLOCK):
                    c = buf[i]
                    l = (c + panL[i]) * master
                    r = (c + panR[i]) * master
                    if l > 1.0: l = 1.0
                    elif l < -1.0: l = -1.0
                    if r > 1.0: r = 1.0
                    elif r < -1.0: r = -1.0
                    k = i + i
                    ints[k] = int(l * 32767)
                    ints[k + 1] = int(r * 32767)
            return _arraymod.array("h", ints).tobytes()

        # ---- effects path: build stereo L/R, apply reverb and/or echo ----
        # fold any panned voices into the working buffers up front, so reverb and
        # echo operate on the full stereo signal.
        if panL is not None:
            base_l = [buf[i] + panL[i] for i in range(BLOCK)]
            base_r = [buf[i] + panR[i] for i in range(BLOCK)]
        else:
            base_l = buf
            base_r = buf
        outL = base_l
        outR = base_r
        if reverb_on:
            outL = [0.0] * BLOCK
            outR = [0.0] * BLOCK
            wet = self._reverb_mix
            dry = 1.0 - wet * 0.5
            fb = self._comb_feedback
            damp = self._comb_damp
            damp1 = 1.0 - damp
            apg = self._ap_g
            # Pull the four comb buffers and two allpass buffers for each side
            # into locals and run them fully unrolled — no per-sample function
            # calls, no inner loops. This is what keeps the reverb cheap enough
            # to coexist with a rhythm and live notes.
            Lc = self._L_comb_buf; Lci = self._L_comb_idx; Lcf = self._L_comb_fb
            Rc = self._R_comb_buf; Rci = self._R_comb_idx; Rcf = self._R_comb_fb
            La = self._L_ap_buf; Lai = self._L_ap_idx
            Ra = self._R_ap_buf; Rai = self._R_ap_idx
            Lc0, Lc1, Lc2, Lc3 = Lc[0], Lc[1], Lc[2], Lc[3]
            Rc0, Rc1, Rc2, Rc3 = Rc[0], Rc[1], Rc[2], Rc[3]
            La0, La1 = La[0], La[1]
            Ra0, Ra1 = Ra[0], Ra[1]
            Lc0n = len(Lc0); Lc1n = len(Lc1); Lc2n = len(Lc2); Lc3n = len(Lc3)
            Rc0n = len(Rc0); Rc1n = len(Rc1); Rc2n = len(Rc2); Rc3n = len(Rc3)
            La0n = len(La0); La1n = len(La1)
            Ra0n = len(Ra0); Ra1n = len(Ra1)
            # local copies of indices / damping state
            li0, li1, li2, li3 = Lci[0], Lci[1], Lci[2], Lci[3]
            ri0, ri1, ri2, ri3 = Rci[0], Rci[1], Rci[2], Rci[3]
            lf0, lf1, lf2, lf3 = Lcf[0], Lcf[1], Lcf[2], Lcf[3]
            rf0, rf1, rf2, rf3 = Rcf[0], Rcf[1], Rcf[2], Rcf[3]
            la0i, la1i = Lai[0], Lai[1]
            ra0i, ra1i = Rai[0], Rai[1]
            for i in range(BLOCK):
                x = buf[i]
                xl = base_l[i]
                xr = base_r[i]
                # ----- left combs -----
                y0 = Lc0[li0]; lf0 = y0 * damp1 + lf0 * damp; Lc0[li0] = x + lf0 * fb
                li0 += 1
                if li0 >= Lc0n: li0 = 0
                y1 = Lc1[li1]; lf1 = y1 * damp1 + lf1 * damp; Lc1[li1] = x + lf1 * fb
                li1 += 1
                if li1 >= Lc1n: li1 = 0
                y2 = Lc2[li2]; lf2 = y2 * damp1 + lf2 * damp; Lc2[li2] = x + lf2 * fb
                li2 += 1
                if li2 >= Lc2n: li2 = 0
                y3 = Lc3[li3]; lf3 = y3 * damp1 + lf3 * damp; Lc3[li3] = x + lf3 * fb
                li3 += 1
                if li3 >= Lc3n: li3 = 0
                wl = (y0 + y1 + y2 + y3) * 0.25
                # left allpass 1
                bo = La0[la0i]; La0[la0i] = wl + bo * apg; wl = bo - wl * apg
                la0i += 1
                if la0i >= La0n: la0i = 0
                # left allpass 2
                bo = La1[la1i]; La1[la1i] = wl + bo * apg; wl = bo - wl * apg
                la1i += 1
                if la1i >= La1n: la1i = 0
                # ----- right combs -----
                y0 = Rc0[ri0]; rf0 = y0 * damp1 + rf0 * damp; Rc0[ri0] = x + rf0 * fb
                ri0 += 1
                if ri0 >= Rc0n: ri0 = 0
                y1 = Rc1[ri1]; rf1 = y1 * damp1 + rf1 * damp; Rc1[ri1] = x + rf1 * fb
                ri1 += 1
                if ri1 >= Rc1n: ri1 = 0
                y2 = Rc2[ri2]; rf2 = y2 * damp1 + rf2 * damp; Rc2[ri2] = x + rf2 * fb
                ri2 += 1
                if ri2 >= Rc2n: ri2 = 0
                y3 = Rc3[ri3]; rf3 = y3 * damp1 + rf3 * damp; Rc3[ri3] = x + rf3 * fb
                ri3 += 1
                if ri3 >= Rc3n: ri3 = 0
                wr = (y0 + y1 + y2 + y3) * 0.25
                bo = Ra0[ra0i]; Ra0[ra0i] = wr + bo * apg; wr = bo - wr * apg
                ra0i += 1
                if ra0i >= Ra0n: ra0i = 0
                bo = Ra1[ra1i]; Ra1[ra1i] = wr + bo * apg; wr = bo - wr * apg
                ra1i += 1
                if ra1i >= Ra1n: ra1i = 0
                outL[i] = xl * dry + wl * wet
                outR[i] = xr * dry + wr * wet
            # write back the running indices and damping state
            Lci[0], Lci[1], Lci[2], Lci[3] = li0, li1, li2, li3
            Rci[0], Rci[1], Rci[2], Rci[3] = ri0, ri1, ri2, ri3
            Lcf[0], Lcf[1], Lcf[2], Lcf[3] = lf0, lf1, lf2, lf3
            Rcf[0], Rcf[1], Rcf[2], Rcf[3] = rf0, rf1, rf2, rf3
            Lai[0], Lai[1] = la0i, la1i
            Rai[0], Rai[1] = ra0i, ra1i

        if echo_on:
            # if reverb didn't already split into fresh L/R buffers, copy now so
            # the echo's in-place writes don't mutate the shared source buffer.
            if outL is base_l:
                outL = list(base_l)
                outR = list(base_r)
            eL = self._echoL
            eR = self._echoR
            size = self._echo_size
            pos = self._echo_pos
            delay = int(SAMPLE_RATE * self._echo_time_ms / 1000.0)
            if delay < 1:
                delay = 1
            if delay >= size:
                delay = size - 1
            fb = self._echo_feedback
            mix = self._echo_mix
            for i in range(BLOCK):
                rp = pos - delay
                if rp < 0:
                    rp += size
                dl = eL[rp]
                dr = eR[rp]
                xin = (outL[i] + outR[i]) * 0.5
                eL[pos] = xin + dr * fb
                eR[pos] = dl * fb
                outL[i] = outL[i] + dl * mix
                outR[i] = outR[i] + dr * mix
                pos += 1
                if pos >= size:
                    pos = 0
            self._echo_pos = pos

        ints = [0] * (BLOCK * 2)
        for i in range(BLOCK):
            left = outL[i] * master
            right = outR[i] * master
            if left > 1.0: left = 1.0
            elif left < -1.0: left = -1.0
            if right > 1.0: right = 1.0
            elif right < -1.0: right = -1.0
            k = i + i
            ints[k] = int(left * 32767)
            ints[k + 1] = int(right * 32767)
        return _arraymod.array("h", ints).tobytes()

    def _run(self):
        # Raise this thread to time-critical priority from within the thread
        # itself (so the handle refers to the right thread).
        try:
            if getattr(self, "_want_priority", False):
                import ctypes as _c
                kernel32 = _c.windll.kernel32
                kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 15)
        except Exception:
            pass
        try:
            while not self._stop.is_set():
                wrote = False
                for idx in range(len(self._headers)):
                    hdr = self._headers[idx]
                    if hdr.dwFlags & WHDR_DONE:
                        block = self._mix_block()
                        ctypes.memmove(self._buffers[idx], block, len(block))
                        hdr.dwFlags &= ~WHDR_DONE  # driver re-sets it when played
                        res = self._winmm.waveOutWrite(self._hwaveout,
                                                       ctypes.byref(hdr),
                                                       ctypes.sizeof(hdr))
                        if res != 0:
                            hdr.dwFlags |= WHDR_DONE  # write failed; retry later
                        else:
                            wrote = True
                if not wrote:
                    # All buffers are full; wake again very soon. With the 1 ms
                    # timer resolution raised above, this is a real ~1 ms sleep,
                    # so freed buffers are refilled long before they would drain.
                    self._stop.wait(0.001)
        except Exception as e:
            self.last_error = repr(e)

    def add_voice(self, freq, partials, decay, sustain, noise=0.0, amp=0.22,
                  loop=False, attack=0.006, breath=False, bright=2.5,
                  detune=0.0, swell=0.0, vibrato=0.0, vib_depth=0.0, pan=0.0):
        """Add a voice. If loop=True it sustains continuously until released
        (used for continuous instruments held down). pan places it in the stereo
        image (-1 left .. +1 right). Returns the Voice as a handle the caller can
        later release, or None."""
        if not self.available:
            return None
        v = Voice(freq, partials, decay, sustain, noise, amp, loop=loop,
                  attack=attack, breath=breath, bright=bright,
                  detune=detune, swell=swell, vibrato=vibrato, vib_depth=vib_depth,
                  pan=pan)
        with self._lock:
            voices = self._voices
            # Cap the free-ringing (non-looping) voices. Fast runs and glides
            # spawn many of these; left unchecked they pile up and the per-block
            # mix overruns (lag/glitching). When over the soft cap, drop the
            # quietest plucked voice — least audible to remove.
            if not loop:
                plucked = [ev for ev in voices if not ev.loop]
                if len(plucked) >= PLUCK_SOFT_CAP:
                    quietest = min(plucked, key=lambda ev: ev._env)
                    try:
                        voices.remove(quietest)
                    except ValueError:
                        pass
            # absolute ceiling (counts everything, including held voices)
            if len(voices) >= MAX_VOICES:
                nonloop = [ev for ev in voices if not ev.loop]
                if nonloop:
                    try:
                        voices.remove(min(nonloop, key=lambda ev: ev._env))
                    except ValueError:
                        pass
                else:
                    voices.pop(0)
            voices.append(v)
        return v

    def release_voice(self, handle):
        """Begin the fade-out of a specific looped/held voice."""
        if handle is None:
            return
        with self._lock:
            try:
                handle.begin_release()
            except Exception:
                pass

    def set_pitch_bend(self, semitones):
        """Bend every currently sounding voice by the given number of semitones.
        This is the pitch wheel: it slides all held notes together, the way the
        modulation/pitch wheel does on an oriental keyboard. 0 = no bend. Voices
        flagged no_bend (the drone/ison) are skipped so the drone stays put while a
        played note bends."""
        with self._lock:
            for v in self._voices:
                if getattr(v, "no_bend", False):
                    continue
                try:
                    v.set_bend(semitones)
                except Exception:
                    pass

    def clear_voices(self):
        with self._lock:
            self._voices = []

    def set_master(self, level):
        try:
            self._master = max(0.05, min(1.0, float(level)))
        except Exception:
            pass

    def set_reverb(self, on, mix=None):
        """Enable/disable reverb and optionally set its wet mix (0..1).
        Reverb and echo are mutually exclusive — turning reverb on turns echo
        off — so only one spatial effect ever runs per block."""
        self._reverb_on = bool(on)
        if self._reverb_on:
            self._echo_on = False
        if mix is not None:
            try:
                self._reverb_mix = max(0.0, min(0.9, float(mix)))
            except Exception:
                pass

    def _init_echo(self):
        """Allocate the stereo delay lines for the echo. The two channels use
        different delay lengths and feed back into each other so the repeats
        bounce left-to-right (ping-pong), which is what gives the spacious,
        studio-style echo rather than a flat mono repeat."""
        max_ms = 1200.0  # enough headroom for slow echoes
        self._echo_size = max(1, int(SAMPLE_RATE * max_ms / 1000.0))
        self._echoL = [0.0] * self._echo_size
        self._echoR = [0.0] * self._echo_size
        self._echo_pos = 0

    def set_stereo_width(self, on):
        """Turn true-stereo widening on or off. When on, the centred part of the
        mix is decorrelated between the two channels so a single instrument sounds
        wide and stereo instead of an identical mono point-source in both
        speakers. Costs almost nothing and never affects already-panned voices."""
        self._stereo_width = bool(on)

    def set_echo(self, on, mix=None, feedback=None, time_ms=None):
        self._echo_on = bool(on)
        # Echo and reverb are mutually exclusive: only one spatial effect runs at
        # a time. This keeps the per-block cost bounded (so notes over a rhythm
        # never overrun the audio buffer) and avoids a muddy doubled effect.
        if self._echo_on:
            self._reverb_on = False
        if mix is not None:
            self._echo_mix = max(0.0, min(0.9, float(mix)))
        if feedback is not None:
            self._echo_feedback = max(0.0, min(0.9, float(feedback)))
        if time_ms is not None:
            self._echo_time_ms = max(40.0, min(1000.0, float(time_ms)))

    def _init_reverb(self):
        """Build a stereo reverb. Two banks of comb filters with slightly
        different delay lengths for the left and right channels make the two
        sides decorrelated — a wide tail rather than a flat mono echo. The filter
        count is deliberately modest (4 combs + 2 allpass per side) so the reverb
        stays cheap enough to run alongside a rhythm and live notes without the
        per-block mix ever overrunning the audio buffer. It is inlined into the
        mix loop (no per-sample function calls) for the same reason."""
        base_comb = [25.3, 28.9, 32.2, 35.3]   # 4 combs (was 8)
        spread_ms = 0.9  # right-channel delay offset → stereo width
        ap_ms = [5.0, 1.7]                       # 2 allpass (was 4)

        def make_combs(offset):
            bufs, idxs, fbs = [], [], []
            for ms in base_comb:
                ln = max(1, int(SAMPLE_RATE * (ms + offset) / 1000.0))
                bufs.append([0.0] * ln)
                idxs.append(0)
                fbs.append(0.0)
            return bufs, idxs, fbs

        def make_aps(offset):
            bufs, idxs = [], []
            for ms in ap_ms:
                ln = max(1, int(SAMPLE_RATE * (ms + offset) / 1000.0))
                bufs.append([0.0] * ln)
                idxs.append(0)
            return bufs, idxs

        # left and right banks (right is spread for width)
        self._L_comb_buf, self._L_comb_idx, self._L_comb_fb = make_combs(0.0)
        self._R_comb_buf, self._R_comb_idx, self._R_comb_fb = make_combs(spread_ms)
        self._L_ap_buf, self._L_ap_idx = make_aps(0.0)
        self._R_ap_buf, self._R_ap_idx = make_aps(spread_ms * 0.5)
        self._comb_feedback = 0.84   # tail length (higher = longer)
        self._comb_damp = 0.28       # high-frequency damping per echo
        self._ap_g = 0.5

    def _reverb_channel(self, x, comb_buf, comb_idx, comb_fb, ap_buf, ap_idx):
        """Run one channel of the reverb on a single dry sample, return the wet
        sample. Kept as a small helper so left and right share the code with
        their own independent delay-line state."""
        feedback = self._comb_feedback
        damp = self._comb_damp
        ap_g = self._ap_g
        out = 0.0
        ncomb = len(comb_buf)
        for c in range(ncomb):
            cb = comb_buf[c]
            ci = comb_idx[c]
            y = cb[ci]
            fbv = y * (1.0 - damp) + comb_fb[c] * damp
            comb_fb[c] = fbv
            cb[ci] = x + fbv * feedback
            ci += 1
            if ci >= len(cb):
                ci = 0
            comb_idx[c] = ci
            out += y
        out /= ncomb
        for a in range(len(ap_buf)):
            ab = ap_buf[a]
            ai = ap_idx[a]
            bo = ab[ai]
            ab[ai] = out + bo * ap_g
            out = bo - out * ap_g
            ai += 1
            if ai >= len(ab):
                ai = 0
            ap_idx[a] = ai
        return out

    def close(self):
        self._stop.set()
        if not self.available:
            # still attempt to release the timer if we raised it
            try:
                if getattr(self, "_timer_raised", False):
                    self._winmm.timeEndPeriod(1)
                    self._timer_raised = False
            except Exception:
                pass
            return
        self.available = False  # stop any further mixing immediately
        try:
            if self._thread:
                # give the audio thread enough time to exit its loop; it checks
                # the stop flag every ~1 ms, so this returns quickly in practice
                self._thread.join(timeout=1.0)
        except Exception:
            pass
        try:
            self._winmm.waveOutReset(self._hwaveout)
            for hdr in self._headers:
                self._winmm.waveOutUnprepareHeader(self._hwaveout,
                                                   ctypes.byref(hdr),
                                                   ctypes.sizeof(hdr))
            self._winmm.waveOutClose(self._hwaveout)
        except Exception:
            pass
        # restore the system timer resolution we raised at startup — exactly
        # once, so the begin/end calls stay balanced (an unbalanced raise left
        # behind alters system-wide timing and can make typing feel laggy).
        try:
            if getattr(self, "_timer_raised", False):
                self._winmm.timeEndPeriod(1)
                self._timer_raised = False
        except Exception:
            pass
