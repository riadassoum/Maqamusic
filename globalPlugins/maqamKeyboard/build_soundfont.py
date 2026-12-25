# -*- coding: utf-8 -*-
"""
Builds a compact, freely-licensed General MIDI SoundFont (.sf2) for the Maqam
Keyboard add-on. The instrument samples are synthesised here (additive + noise +
envelopes) and written as a standards-compliant uncompressed SF2 so the pure
Python sfengine can play them. This contains all 128 GM programs.

The point is NOT to rival a recorded orchestral soundfont, but to give the
sample-playback engine a self-contained, redistributable instrument set that
sounds warmer and more "real" than the on-the-fly synth, and to let users who
want more drop in their own .sf2 files. Everything generated here is original
and unencumbered.

Run:  python3 build_soundfont.py  ->  writes soundfonts/maqam_gm.sf2
"""

import struct
import math
import array
import os

SR = 22050  # sample rate for the stored waveforms (keeps the file small;
            # the engine resamples to 44100 cleanly)


def _riff(chunk_id, payload):
    out = chunk_id + struct.pack("<I", len(payload)) + payload
    if len(payload) & 1:
        out += b"\x00"
    return out


def _list(list_type, payload):
    return _riff(b"LIST", list_type + payload)


# ---------------------------------------------------------------------------
# Sample synthesis: each GM family gets a representative single-cycle-ish sample
# with a natural envelope baked in lightly (the engine adds the ADSR).
# ---------------------------------------------------------------------------

def _norm(buf):
    peak = max(1e-6, max(abs(x) for x in buf))
    g = 0.92 / peak
    return [x * g for x in buf]


def _tone(freq, dur, partials, noise=0.0, decay=0.0, inharm=0.0):
    """Render a tone: additive partials, optional noise, optional decay shape,
    optional slight inharmonicity (sharpening of upper partials)."""
    n = int(SR * dur)
    out = [0.0] * n
    two_pi = 2.0 * math.pi
    seed = 12345
    # precompute partial phases (dispersed for warmth)
    phases = []
    s = 99
    for _ in partials:
        s = (1103515245 * s + 12345) & 0x7fffffff
        phases.append((s / 0x7fffffff) * two_pi)
    for i in range(n):
        t = i / float(SR)
        v = 0.0
        for k, a in enumerate(partials):
            if a <= 0:
                continue
            mult = (k + 1) * (1.0 + inharm * k)
            v += a * math.sin(two_pi * freq * mult * t + phases[k])
        if noise:
            seed = (1103515245 * seed + 12345) & 0x7fffffff
            v += ((seed / 0x3fffffff) - 1.0) * noise
        out[i] = v
    if decay > 0:
        for i in range(n):
            out[i] *= math.exp(-decay * i / float(n))
    return _norm(out)


def _to_pcm16(floatbuf):
    a = array.array("h")
    for x in floatbuf:
        if x > 1.0:
            x = 1.0
        elif x < -1.0:
            x = -1.0
        a.append(int(x * 32767))
    return a


# Define one representative sample per GM family and map programs to them. To
# keep the file compact we synthesise ~40 distinctive samples and let several
# GM programs share a sample where they're close, but every program 0..127 is
# selectable. Each entry: key -> (freq, dur, partials, noise, decay, inharm, loop)
def _build_samples():
    P = {}
    F = {}  # base frequency each sample was generated at (for correct root note)
    def tone(key, freq, *args):
        P[key] = _tone(freq, *args)
        F[key] = freq
    # pianos / mallets (struck, decaying, slightly inharmonic)
    tone("piano", 261.63, 1.6, [1, 0.6, 0.4, 0.28, 0.18, 0.12, 0.08], 0.0, 3.2, 0.0008)
    tone("epiano", 261.63, 1.4, [1, 0.3, 0.5, 0.15, 0.2, 0.1], 0.0, 3.0, 0.0006)
    tone("mallet", 523.25, 1.0, [1, 0.2, 0.6, 0.1, 0.3], 0.0, 4.5, 0.002)
    tone("bell", 523.25, 2.0, [1, 0.0, 0.7, 0.0, 0.4, 0.0, 0.25], 0.0, 2.2, 0.004)
    # organs (sustained, looping, full harmonics)
    tone("organ", 261.63, 0.5, [1, 0.0, 0.7, 0.0, 0.5, 0.0, 0.35, 0.0, 0.2], 0.0, 0.0)
    tone("accordion", 261.63, 0.5, [1, 0.7, 0.55, 0.5, 0.38, 0.3, 0.22], 0.0, 0.0)
    # guitars / plucked
    tone("guitar", 196.0, 1.4, [1, 0.7, 0.5, 0.4, 0.3, 0.2, 0.12], 0.0, 2.8, 0.0007)
    tone("nylon", 196.0, 1.4, [1, 0.5, 0.35, 0.25, 0.15], 0.0, 3.0, 0.0005)
    tone("bass", 98.0, 1.2, [1, 0.6, 0.35, 0.2, 0.1], 0.0, 2.2, 0.0004)
    # strings (bowed, sustained, looping)
    tone("strings", 261.63, 0.6, [1, 0.7, 0.5, 0.4, 0.32, 0.24, 0.18], 0.02, 0.0)
    tone("violin", 440.0, 0.6, [1, 0.66, 0.44, 0.33, 0.26, 0.2, 0.15], 0.03, 0.0)
    tone("pizz", 261.63, 0.8, [1, 0.6, 0.4, 0.25], 0.0, 4.0, 0.001)
    tone("harp", 261.63, 1.4, [1, 0.5, 0.35, 0.25, 0.15], 0.0, 3.2, 0.0006)
    # brass (sustained)
    tone("brass", 261.63, 0.6, [1, 0.7, 0.6, 0.5, 0.42, 0.34, 0.26], 0.0, 0.0)
    tone("trumpet", 440.0, 0.6, [1, 0.7, 0.6, 0.5, 0.42, 0.34, 0.26, 0.18], 0.0, 0.0)
    # reeds / winds
    tone("sax", 261.63, 0.6, [1, 0.55, 0.42, 0.3, 0.2, 0.13], 0.02, 0.0)
    tone("clarinet", 261.63, 0.6, [1, 0.02, 0.6, 0.02, 0.35, 0.02, 0.2], 0.0, 0.0)
    tone("flute", 523.25, 0.6, [1, 0.05, 0.12, 0.03], 0.10, 0.0)
    tone("ney", 392.0, 0.6, [1, 0.05, 0.12, 0.03], 0.14, 0.0)
    # synths / pads / fx
    tone("square", 261.63, 0.5, [1, 0.0, 0.33, 0.0, 0.2, 0.0, 0.14], 0.0, 0.0)
    tone("saw", 261.63, 0.5, [1, 0.5, 0.33, 0.25, 0.2, 0.16, 0.14, 0.12], 0.0, 0.0)
    tone("pad", 261.63, 0.7, [1, 0.6, 0.44, 0.32, 0.24, 0.16], 0.02, 0.0)
    tone("voice", 261.63, 0.7, [1, 0.42, 0.5, 0.22, 0.32, 0.14], 0.04, 0.0)
    # ethnic / misc plucked
    tone("sitar", 196.0, 1.4, [1, 0.7, 0.55, 0.45, 0.35, 0.28, 0.2], 0.02, 2.6, 0.002)
    tone("kalimba", 523.25, 1.0, [1, 0.3, 0.5, 0.1], 0.0, 4.5, 0.003)
    # percussion-ish
    tone("pluck", 261.63, 0.8, [1, 0.5, 0.3, 0.2], 0.0, 5.0, 0.001)
    tone("noise", 261.63, 0.6, [0.2, 0.1], 0.5, 3.0, 0.0)
    return P, F


def _freq_to_root(freq):
    """The MIDI note (and cents correction) a sample of this base frequency
    represents, so the engine plays it at the right pitch. Returns (root_midi,
    cents) where cents is the fine adjustment for anything off an exact note."""
    import math
    midi = 69.0 + 12.0 * math.log(freq / 440.0, 2.0)
    root = int(round(midi))
    cents = int(round((midi - root) * 100.0))
    return root, cents


def _clean_loop_points(pcm16, freq, sr):
    """Choose loop points that make a sustained sample loop seamlessly, so no
    click is heard at the seam.

    Strategy: use a SHORT loop of a whole number of fundamental periods, taken from
    the steady middle of the sample. A short whole-period loop is what real
    samplers use for sustained tones — every harmonic completes whole cycles, so
    the seam is continuous. We then apply an equal-power crossfade straddling the
    seam (blending the samples just after endloop — which the wave will not play —
    back over the samples just before endloop) so any residual mismatch, including
    from a noise component, is smoothed to silence-at-the-seam.

    pcm16 is modified in place. Returns (startloop, endloop) offsets."""
    import math as _m
    n = len(pcm16)
    period = sr / float(freq)
    if n < int(period * 12):
        return n // 2, n - 1
    # a short loop: 8 periods (kept comfortably inside the steady region)
    loop_periods = 8
    loop_len = int(round(loop_periods * period))
    # place the loop start a few periods in, past the attack, on an up zero-cross
    startloop = _next_up_zero(pcm16, int(period * 4))
    if startloop + loop_len + int(period) >= n:
        # not enough room; shrink the loop
        loop_len = max(int(period * 2), (n - startloop - int(period)) // 1)
        if loop_len < int(period * 2):
            return n // 2, n - 1
    # fine-tune the loop length by +/- most of a period so endloop's value and
    # slope best match startloop's (whole-period target is already close).
    s_val = pcm16[startloop]
    s_slope = pcm16[min(startloop + 1, n - 1)] - pcm16[startloop]
    target = startloop + loop_len
    win = int(period) + 2
    lo = max(startloop + int(period * 2), target - win)
    hi = min(n - 2, target + win)
    best = min(max(target, lo), hi)
    best_cost = None
    for e in range(lo, hi + 1):
        e_val = pcm16[e]
        e_slope = pcm16[e + 1] - pcm16[e]
        cost = (e_val - s_val) * (e_val - s_val) + \
               3 * (e_slope - s_slope) * (e_slope - s_slope)
        if best_cost is None or cost < best_cost:
            best_cost = cost
            best = e
    endloop = best
    # Equal-power crossfade across the seam. The loop plays [startloop..endloop]
    # then repeats. To make endloop flow into startloop, blend the samples that
    # FOLLOW endloop in the recording (the natural continuation, which the loop
    # would otherwise drop) back over the samples approaching endloop, fading from
    # the recorded value to the loop-start continuation. This removes the click
    # even when a noise component means the raw values never line up exactly.
    try:
        xf = int(min(period, (endloop - startloop) // 3))
        if xf >= 4:
            for j in range(xf):
                t = (j + 1) / float(xf + 1)
                w = 0.5 - 0.5 * _m.cos(_m.pi * t)   # 0..1 smooth (equal power-ish)
                e_idx = endloop - xf + 1 + j          # approaching the seam
                cont_idx = startloop - xf + 1 + j     # what precedes the loop start
                if 0 <= e_idx < n and 0 <= cont_idx < n:
                    blended = pcm16[e_idx] * (1.0 - w) + pcm16[cont_idx] * w
                    v = int(round(blended))
                    if v > 32767:
                        v = 32767
                    elif v < -32768:
                        v = -32768
                    pcm16[e_idx] = v
    except Exception:
        pass
    return startloop, endloop


def _next_up_zero(pcm16, i):
    """The next index at or after i where the wave crosses zero going upward
    (negative-or-zero to positive). Falls back to i if none is found soon."""
    n = len(pcm16)
    j = i
    limit = min(n - 1, i + 4000)
    while j < limit:
        if pcm16[j] <= 0 and pcm16[j + 1] > 0:
            return j
        j += 1
    return i


# Map each GM program (0..127) to (sample_key, loop_bool, root_midi)
# Envelope per sample key: (attack_s, decay_s, sustain_level, release_s)
SAMPLE_ENV = {
    "piano": (0.001, 1.8, 0.0, 0.3), "epiano": (0.002, 1.5, 0.0, 0.4),
    "mallet": (0.001, 0.8, 0.0, 0.2), "bell": (0.001, 2.5, 0.0, 1.0),
    "organ": (0.01, 0.1, 1.0, 0.1), "accordion": (0.03, 0.1, 1.0, 0.15),
    "guitar": (0.002, 1.6, 0.0, 0.3), "nylon": (0.002, 1.6, 0.0, 0.3),
    "bass": (0.005, 1.2, 0.0, 0.2), "strings": (0.08, 0.2, 0.9, 0.4),
    "violin": (0.06, 0.2, 0.9, 0.3), "pizz": (0.001, 0.6, 0.0, 0.2),
    "harp": (0.002, 1.5, 0.0, 0.4), "brass": (0.04, 0.2, 0.85, 0.2),
    "trumpet": (0.03, 0.2, 0.85, 0.2), "sax": (0.04, 0.2, 0.85, 0.25),
    "clarinet": (0.04, 0.15, 0.9, 0.2), "flute": (0.06, 0.15, 0.9, 0.2),
    "ney": (0.08, 0.15, 0.9, 0.25), "square": (0.01, 0.1, 0.9, 0.1),
    "saw": (0.01, 0.1, 0.9, 0.1), "pad": (0.2, 0.3, 0.85, 0.5),
    "voice": (0.1, 0.2, 0.85, 0.4), "sitar": (0.002, 1.8, 0.0, 0.3),
    "kalimba": (0.001, 0.9, 0.0, 0.2), "pluck": (0.001, 0.7, 0.0, 0.2),
    "noise": (0.01, 0.5, 0.0, 0.2),
}


def _sec_to_tc(sec):
    """seconds -> timecents (SF2 envelope unit)."""
    if sec <= 0:
        return -32768
    return int(round(1200.0 * math.log(sec, 2)))


def _program_map():
    m = {}
    def setrange(lo, hi, key, loop):
        for p in range(lo, hi + 1):
            m[p] = (key, loop)
    setrange(0, 7, "piano", False)
    setrange(4, 5, "epiano", False)
    setrange(8, 15, "mallet", False)
    m[11] = ("mallet", False); m[12] = ("mallet", False)
    m[14] = ("bell", False)
    setrange(16, 23, "organ", True)
    setrange(21, 23, "accordion", True)
    setrange(24, 31, "guitar", False)
    m[24] = ("nylon", False)
    setrange(32, 39, "bass", False)
    setrange(40, 47, "strings", True)
    m[40] = ("violin", True); m[41] = ("violin", True)
    m[45] = ("pizz", False); m[46] = ("harp", False)
    setrange(48, 51, "strings", True)
    setrange(52, 54, "voice", True)
    setrange(56, 63, "brass", True)
    m[56] = ("trumpet", True); m[59] = ("trumpet", True)
    setrange(64, 71, "sax", True)
    m[71] = ("clarinet", True)
    setrange(72, 79, "flute", True)
    m[77] = ("ney", True); m[75] = ("ney", True)
    setrange(80, 87, "saw", True)
    m[80] = ("square", True)
    setrange(88, 95, "pad", True)
    setrange(96, 103, "pad", True)
    setrange(104, 111, "sitar", False)
    m[108] = ("kalimba", False)
    setrange(112, 119, "pluck", False)
    setrange(120, 127, "noise", False)
    # ensure every program present
    for p in range(128):
        if p not in m:
            m[p] = ("piano", False)
    return m


def build(out_path):
    samples, sample_freqs = _build_samples()
    prog_map = _program_map()
    sample_keys = list(samples.keys())
    key_index = {k: i for i, k in enumerate(sample_keys)}

    # --- assemble sample PCM pool with required 46-zero-sample guards ---
    pcm = array.array("h")
    sample_records = []  # (name, start, end, startloop, endloop, root, cents)
    GUARD = 46
    # which sample keys are used by any looping (sustained) program? Those need
    # seamless, period-aligned loop points; plucked/decaying samples are not
    # looped at all, so their loop fields don't matter.
    looping_keys = set()
    for prog in range(128):
        entry = prog_map.get(prog)
        if entry and entry[1]:   # (sample_key, loop_bool)
            looping_keys.add(entry[0])

    for k in sample_keys:
        floatbuf = samples[k]
        a = _to_pcm16(floatbuf)
        start = len(pcm)
        pcm.extend(a)
        end = len(pcm)
        if k in looping_keys:
            # find loop points that make the seam clickless (whole periods, matched
            # value and slope), then shift them into the pool's coordinates.
            sl, el = _clean_loop_points(a, sample_freqs[k], SR)
            startloop = start + sl
            endloop = start + el
        else:
            startloop = start + len(a) // 2
            endloop = end - 1
        pcm.extend(array.array("h", [0] * GUARD))  # guard samples
        # the root note must match the frequency the sample was generated at,
        # otherwise the instrument plays at the wrong pitch (an octave or a fifth
        # off). Derive it from the sample's own base frequency.
        root, cents = _freq_to_root(sample_freqs[k])
        sample_records.append((k, start, end, startloop, endloop, root, cents))

    # --- INFO chunk ---
    def zstr(s, even=True):
        b = s.encode("latin-1", "ignore") + b"\x00"
        if even and len(b) & 1:
            b += b"\x00"
        return b
    info = b""
    info += _riff(b"ifil", struct.pack("<HH", 2, 1))
    info += _riff(b"isng", zstr("EMU8000"))
    info += _riff(b"INAM", zstr("Maqam Keyboard GM"))
    info += _riff(b"IENG", zstr("Riad Assoum"))
    info += _riff(b"ICOP", zstr("Original synthesised samples, free to use"))
    info_list = _list(b"INFO", info)

    # --- sdta chunk (smpl) ---
    smpl_bytes = pcm.tobytes()
    sdta_list = _list(b"sdta", _riff(b"smpl", smpl_bytes))

    # --- pdta: phdr, pbag, pmod, pgen, inst, ibag, imod, igen, shdr ---
    # Build one instrument per sample, one preset per GM program.
    # shdr
    shdr = b""
    for (name, start, end, sl, el, root, cents) in sample_records:
        nm = name.encode("latin-1")[:19]
        nm = nm + b"\x00" * (20 - len(nm))
        # fields: start, end, startloop, endloop, sampleRate, originalPitch(root),
        # pitchCorrection(cents), sampleLink, sampleType(1=mono)
        cc = max(-99, min(99, -cents))      # what must be ADDED to correct it
        shdr += nm + struct.pack("<IIIIIBbHH", start, end, sl, el, SR, root, cc, 0, 1)
    # terminal EOS record
    shdr += b"EOS\x00" + b"\x00" * 16 + struct.pack("<IIIIIBbHH", 0, 0, 0, 0, 0, 0, 0, 0, 0)
    shdr_chunk = _riff(b"shdr", shdr)

    # instruments: one per sample
    inst = b""
    ibag = b""
    igen = b""
    bag_i = 0
    for si, (name, start, end, sl, el, root, cents) in enumerate(sample_records):
        nm = name.encode("latin-1")[:19]
        nm = nm + b"\x00" * (20 - len(nm))
        inst += nm + struct.pack("<H", bag_i)
        ibag += struct.pack("<HH", len(igen) // 4, 0)  # genNdx, modNdx
        # volume envelope generators (so the engine shapes attack/decay/release)
        atk, dec, sus, rel = SAMPLE_ENV.get(name, (0.005, 0.5, 0.5, 0.2))
        loop_on = 1 if sus > 0.0 else 0  # sustained instruments loop; plucked don't
        igen += struct.pack("<HH", 43, (127 << 8) | 0)        # keyRange 0..127
        igen += struct.pack("<Hh", 34, _sec_to_tc(atk))        # attackVolEnv
        # The spec times the decay over 100 dB, our table over 80, hence 1.25.
        igen += struct.pack("<Hh", 36, _sec_to_tc(dec * 1.25))  # decayVolEnv
        # sustainVolEnv is attenuation in centibels: 0 = full, higher = quieter
        sus_cb = 1440 if sus <= 0.0 else int(round(-200.0 * math.log10(max(1e-3, sus))))
        igen += struct.pack("<Hh", 37, max(0, min(1440, sus_cb)))  # sustainVolEnv
        igen += struct.pack("<Hh", 38, _sec_to_tc(rel))        # releaseVolEnv
        # 4 dB of headroom (players count this at 0.4): our samples are stored at
        # full scale, and without it a six-note chord overloads FluidSynth, where
        # turning the volume down then only makes it less distorted, not quieter.
        igen += struct.pack("<Hh", 48, 100)                    # initialAttenuation
        igen += struct.pack("<Hh", 54, loop_on)                # sampleModes
        igen += struct.pack("<HH", 53, si)                     # sampleID (terminal)
        bag_i += 1
    # terminal instrument record
    inst += b"EOI\x00" + b"\x00" * 16 + struct.pack("<H", bag_i)
    ibag += struct.pack("<HH", len(igen) // 4, 0)
    inst_chunk = _riff(b"inst", inst)
    ibag_chunk = _riff(b"ibag", ibag)
    imod_chunk = _riff(b"imod", struct.pack("<HHhHH", 0, 0, 0, 0, 0))
    igen_chunk = _riff(b"igen", igen)

    # presets: one per GM program 0..127
    phdr = b""
    pbag = b""
    pgen = b""
    pbag_i = 0
    for prog in range(128):
        key, loop = prog_map[prog]
        si = key_index[key]
        nm = ("%03d %s" % (prog, key)).encode("latin-1")[:19]
        nm = nm + b"\x00" * (20 - len(nm))
        phdr += nm + struct.pack("<HHHIII", prog, 0, pbag_i, 0, 0, 0)
        pbag += struct.pack("<HH", len(pgen) // 4, 0)
        # gen: (optionally) keyRange full then instrument (terminal)
        pgen += struct.pack("<HH", 43, (127 << 8) | 0)   # keyRange
        pgen += struct.pack("<HH", 41, si)               # instrument (terminal)
        pbag_i += 1
    # terminal preset (EOP)
    phdr += b"EOP\x00" + b"\x00" * 16 + struct.pack("<HHHIII", 0, 0, pbag_i, 0, 0, 0)
    pbag += struct.pack("<HH", len(pgen) // 4, 0)
    phdr_chunk = _riff(b"phdr", phdr)
    pbag_chunk = _riff(b"pbag", pbag)
    pmod_chunk = _riff(b"pmod", struct.pack("<HHhHH", 0, 0, 0, 0, 0))
    pgen_chunk = _riff(b"pgen", pgen)

    pdta = (phdr_chunk + pbag_chunk + pmod_chunk + pgen_chunk +
            inst_chunk + ibag_chunk + imod_chunk + igen_chunk + shdr_chunk)
    pdta_list = _list(b"pdta", pdta)

    body = b"sfbk" + info_list + sdta_list + pdta_list
    riff = b"RIFF" + struct.pack("<I", len(body)) + body

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as fp:
        fp.write(riff)
    return out_path, len(riff)


if __name__ == "__main__":
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "soundfonts", "maqam_gm.sf2")
    p, sz = build(path)
    print("wrote", p, "%.2f MB" % (sz / 1e6))
