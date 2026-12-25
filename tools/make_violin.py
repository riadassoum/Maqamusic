#!/usr/bin/env python3
"""
Prepare the recorded violin of the sound engine.

Source: VS Chamber Orchestra: Community Edition (CC0 1.0), folder
"Strings/Solo Violin/Arco Vib", https://github.com/sgossner/VSCO-2-CE
Usage: tools/make_violin.py SOURCE_FOLDER OUTPUT_FOLDER
Needs numpy, scipy, soundfile and ffmpeg; only for rebuilding the data.

Every note is trimmed, brought to one loudness, looped where both the wave and
the player's vibrato meet again, and stored with its measured pitch curve, so
the engine can deepen or flatten the vibrato and still be exactly in tune.
"""
import glob
import json
import os
import re
import subprocess
import sys

import numpy as np
import soundfile as sf
from scipy import signal

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
HOP = 220                       # samples between two points of the pitch curve
GAP = 64                        # silence between notes in the common file


def weighted(x, sr):
    """The ear's weighting of ITU-R BS.1770, at the sample rate at hand."""
    for f0, g, q, kind in ((1681.97, 3.9998, 0.7072, "shelf"), (38.135, 0, 0.5003, "high")):
        w = np.tan(np.pi * f0 / sr)
        if kind == "shelf":
            vh = 10 ** (g / 20)
            vb = vh ** 0.4996667
            a0 = 1 + w / q + w * w
            b = [(vh + vb * w / q + w * w) / a0, 2 * (w * w - vh) / a0, (vh - vb * w / q + w * w) / a0]
        else:
            a0 = 1 + w / q + w * w
            b = [1, -2, 1]
        x = signal.lfilter(b, [1, 2 * (w * w - 1) / a0, (1 - w / q + w * w) / a0], x)
    return x


def pitch_curve(x, sr, f):
    """Cents from f every HOP samples, from the phase of the first partials,
    each trusted by its strength at that moment: the room now and then cancels
    one of them, and counting periods would round."""
    n = np.arange(len(x))
    total, weight = 0, 1e-20
    for h in range(1, 9):
        if h * f > 9000:
            break
        # Wide enough for the vibrato of this partial, short of its neighbours.
        lp = signal.firwin(1601, min(20 + 0.02 * h * f, 0.4 * f), fs=sr)
        z = signal.fftconvolve(x * np.exp(-2j * np.pi * h * f * n / sr), lp, "same")
        d = np.angle(z[1:] * np.conj(z[:-1])) * sr / (2 * np.pi)
        w = (np.abs(z[1:]) * h) ** 2 + 1e-20
        total, weight = total + w * d / (h * f), weight + w
    smooth = np.hanning(int(0.03 * sr))
    dev = signal.fftconvolve(total, smooth, "same") / np.maximum(signal.fftconvolve(weight, smooth, "same"), 1e-18)
    c = 1200 * np.log2(np.maximum(1 + np.append(dev, dev[-1]), 0.5))[::HOP]
    # The bow needs a moment to catch the string; the curve means nothing there.
    k = int(0.09 * sr / HOP)
    c[:k] = c[k]
    return np.clip(c, -80, 80)


def prepare(path):
    m = re.search(r"_([A-G])(\d)_([fp])\.wav$", path)
    key = STEP[m[1]] + 12 * (int(m[2]) + 1)
    x, sr = sf.read(path)
    x = signal.sosfiltfilt(signal.butter(2, 0.6 * 440 * 2 ** ((key - 69) / 12), "high", fs=sr, output="sos"), x.mean(1))
    f = 440 * 2 ** ((key - 69) / 12)
    w = weighted(x, sr)
    # Level over 300 ms, which leaves the vibrato's own swell alone.
    hann = np.hanning(int(0.3 * sr))
    e = np.sqrt(np.maximum(signal.fftconvolve(w * w, hann / hann.sum(), "same"), 1e-14))
    top = np.percentile(e, 80)
    # Soft notes swell for a second: begin where the bow is already speaking.
    a = 0
    if m[3] == "p":
        a = max(0, int(np.argmax(e > top * 0.3)) - int(0.05 * sr))
    x, e = x[a:a + int(6.5 * sr)], e[a:a + int(6.5 * sr)]
    lev = np.maximum(e, top * 0.12)
    lead = int(0.25 * sr)
    if m[3] == "f":
        lev[:lead] = lev[lead]     # the true attack stays as it was played
    x = x * (0.08 / lev)
    cents = pitch_curve(x, sr, f)

    # Loop: the same pitch, the same direction of vibrato, the same wave.
    xf = int(0.12 * sr)
    curve = np.interp(np.arange(len(x)), np.arange(len(cents)) * HOP, cents)
    best = (-9,)
    for s in range(int(0.75 * sr), int(1.6 * sr), int(0.02 * sr)):
        A = x[s - xf:s]
        ca = curve[s - xf:s:200]
        lo, hi = s + int(1.7 * sr), min(len(x) - xf // 2, s + int(3.4 * sr))
        if hi - lo < xf * 2:
            continue
        c = signal.fftconvolve(x[lo - xf:hi], A[::-1], "valid")
        p = np.cumsum(np.concatenate([[0], x[lo - xf:hi] ** 2]))
        c = c / np.sqrt((p[xf:] - p[:-xf])[:len(c)] * np.dot(A, A) + 1e-12)
        for i in np.argsort(c)[-40:]:
            q = lo + int(i)
            cb = curve[q - xf:q:200][:len(ca)]
            score = c[i] - 0.02 * np.sqrt(np.mean((cb - ca[:len(cb)]) ** 2))
            if score > best[0]:
                best = (score, s, q, float(c[i]))
    _, s, q, corr = best
    t = np.linspace(0, 1, xf)
    norm = np.sqrt((1 - t) ** 2 + t ** 2 + 2 * t * (1 - t) * max(0, corr))
    x[q - xf:q] = (x[q - xf:q] * (1 - t) + x[s - xf:s] * t) / norm
    ca, cb = np.arange((q - xf) // HOP, q // HOP + 1), None
    for i in ca:
        u = np.clip((i * HOP - (q - xf)) / xf, 0, 1)
        cents[i] = cents[i] * (1 - u) + curve[max(0, i * HOP - (q - s))] * u
    x = np.concatenate([x[:q], x[s:s + 16]])
    r = int(0.002 * sr) if m[3] == "f" else int(0.04 * sr)
    x[:r] *= 0.5 - 0.5 * np.cos(np.pi * np.arange(r) / r)
    g = 0.08 / np.sqrt(np.mean(weighted(np.tile(x[s:q], 2), sr)[q - s:] ** 2))
    x *= g
    cents = cents[:q // HOP + 2]
    loop = cents[s // HOP:q // HOP]
    mid = float(np.mean(loop))
    depth = float(np.sqrt(2) * np.std(loop))
    print("%s%s %s loop %.2f-%.2f corr %.3f tune %+.1f vibrato %.1f peak %.2f" % (m[1], m[2], m[3], s / sr, q / sr, corr, mid, depth, np.abs(x).max()))
    return dict(key=key, soft=m[3] == "p", rate=sr, loop=[s, q], tune=round(mid, 2), depth=round(depth, 2),
                curve=[int(round((c - mid) * 10)) for c in cents]), x


def main(src, dst):
    out, zones, at = [], [], 0
    for path in glob.glob(os.path.join(src, "*.wav")):
        z, x = prepare(path)
        zones.append((z, x))
    zones.sort(key=lambda p: (p[0]["key"], p[0]["soft"]))
    peak = max(np.abs(x).max() for _, x in zones)
    rng = np.random.default_rng(1)
    for z, x in zones:
        z["start"], z["frames"] = at, len(x)
        out += [x * 0.89 / peak, np.zeros(GAP)]
        at += len(x) + GAP
    y = np.concatenate(out)
    y = np.round(y * 32767 + rng.random(len(y)) - rng.random(len(y))).clip(-32768, 32767).astype(np.int16)
    os.makedirs(dst, exist_ok=True)
    tmp = os.path.join(dst, "violin.tmp.wav")
    sf.write(tmp, y, 44100, subtype="PCM_16")
    subprocess.check_call(["ffmpeg", "-v", "error", "-y", "-i", tmp, "-map_metadata", "-1", "-fflags", "+bitexact",
                           "-flags:a", "+bitexact", "-compression_level", "12", os.path.join(dst, "violin.flac")])
    os.remove(tmp)
    with open(os.path.join(dst, "violin.json"), "w", encoding="ascii", newline="\n") as f:
        json.dump({"source": "VS Chamber Orchestra: Community Edition, CC0 1.0", "hop": HOP,
                   "level": round(float(0.08 * 0.89 / peak), 6), "zones": [z for z, _ in zones]}, f, separators=(",", ":"))


if __name__ == "__main__":
    main(*sys.argv[1:3])
