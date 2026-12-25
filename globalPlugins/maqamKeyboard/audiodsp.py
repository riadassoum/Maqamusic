# -*- coding: utf-8 -*-
"""Pure-Python audio DSP for the audio<->MIDI conversion features.

NVDA's bundled Python has no numpy/scipy/ffmpeg, so everything here is written in
plain Python + the standard library (wave, struct, math, array). It is slower than
a native library but works anywhere NVDA runs. Where FFmpeg happens to be
installed on the user's machine we use it (only) to decode/encode compressed audio
like MP3; the actual signal processing is always our own.

Contents:
  * an iterative radix-2 FFT (and helpers) with a small twiddle cache
  * WAV reading/writing to plain float lists
  * FFmpeg detection + decode-to-WAV / encode-from-WAV wrappers
  * windowing and a few spectral utilities used by the transcriber
"""

import os
import sys
import math
import wave
import struct
import array
import shutil
import subprocess

SAMPLE_RATE = 44100

_TWO_PI = 2.0 * math.pi


# ---------------------------------------------------------------------------
# FFT (iterative, radix-2, in-place on complex represented as two float lists)
# ---------------------------------------------------------------------------
_bitrev_cache = {}
_twiddle_cache = {}


def _bit_reverse_indices(n):
    idx = _bitrev_cache.get(n)
    if idx is not None:
        return idx
    bits = n.bit_length() - 1
    idx = [0] * n
    for i in range(n):
        r = 0
        x = i
        for _ in range(bits):
            r = (r << 1) | (x & 1)
            x >>= 1
        idx[i] = r
    _bitrev_cache[n] = idx
    return idx


def _twiddles(n):
    """Return (cos, sin) tables for an n-point FFT (sin negated for forward)."""
    t = _twiddle_cache.get(n)
    if t is not None:
        return t
    half = n // 2
    cos = [0.0] * half
    sin = [0.0] * half
    for k in range(half):
        ang = -_TWO_PI * k / n
        cos[k] = math.cos(ang)
        sin[k] = math.sin(ang)
    t = (cos, sin)
    _twiddle_cache[n] = t
    return t


def next_pow2(n):
    p = 1
    while p < n:
        p <<= 1
    return p


def fft(re, im):
    """In-place iterative radix-2 FFT. re/im are mutable lists of equal length
    that must be a power of two. Transforms in place (forward transform)."""
    n = len(re)
    if n <= 1:
        return
    # bit-reversal permutation
    idx = _bit_reverse_indices(n)
    for i in range(n):
        j = idx[i]
        if j > i:
            re[i], re[j] = re[j], re[i]
            im[i], im[j] = im[j], im[i]
    cos, sin = _twiddles(n)
    length = 2
    while length <= n:
        half = length // 2
        step = n // length
        for start in range(0, n, length):
            k = 0
            for p in range(start, start + half):
                q = p + half
                wc = cos[k]
                ws = sin[k]
                xr = re[q]
                xi = im[q]
                tr = xr * wc - xi * ws
                ti = xr * ws + xi * wc
                re[q] = re[p] - tr
                im[q] = im[p] - ti
                re[p] += tr
                im[p] += ti
                k += step
        length <<= 1


def magnitude_spectrum(samples, window=None, max_bin=None):
    """Return the magnitude spectrum of a real frame. samples is a list of floats
    whose length is a power of two; window (optional) is applied first. max_bin,
    if given, limits how many bins' magnitudes are computed (the FFT still runs in
    full, but we skip the costly hypot for bins above the highest frequency the
    caller cares about — a useful speed-up for pitch work, which only needs the
    low end of the spectrum)."""
    n = len(samples)
    if window is not None:
        re = [samples[i] * window[i] for i in range(n)]
    else:
        re = list(samples)
    im = [0.0] * n
    fft(re, im)
    half = n // 2
    top = half + 1 if max_bin is None else min(half + 1, max_bin + 1)
    hyp = math.hypot
    mag = [0.0] * (half + 1)
    for k in range(top):
        mag[k] = hyp(re[k], im[k])
    return mag


def hann_window(n):
    if n <= 1:
        return [1.0] * n
    w = [0.0] * n
    for i in range(n):
        w[i] = 0.5 - 0.5 * math.cos(_TWO_PI * i / (n - 1))
    return w


# ---------------------------------------------------------------------------
# WAV I/O -> plain float lists in [-1, 1]
# ---------------------------------------------------------------------------
def read_wav_raw(path, max_bytes=None):
    """Read a WAV of any common kind: 8/16/24/32-bit integer or 32/64-bit float,
    plain or "extensible". (The standard wave module refuses float files, which
    many sample libraries and editors write.) Returns a dict:
      channels  one array('h') per channel (16-bit values)
      floats    None, or for float files one array('d') per channel
      rate, width (bytes per sample), raw (the sample bytes), nch, frames
      loop      (first, last inclusive) from the file's own loop marker, or None
      root      the MIDI note the file says it was recorded at, or None
    """
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64") or head[8:] != b"WAVE":
            raise ValueError("not a WAV file")
        fmt = raw = smpl = None
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            cid, size = h[:4], struct.unpack("<I", h[4:])[0]
            if cid == b"data":
                if max_bytes is not None and size > max_bytes and size != 0xFFFFFFFF:
                    raise ValueError("WAV file too large")
                raw = f.read(size)      # a truncated file simply gives less
                if size & 1:
                    f.read(1)
            elif cid in (b"fmt ", b"smpl"):
                body = f.read(size + (size & 1))
                if cid == b"fmt ":
                    fmt = body
                else:
                    smpl = body
            else:
                f.seek(size + (size & 1), 1)
    if fmt is None or raw is None or len(fmt) < 16:
        raise ValueError("incomplete WAV file")
    tag, nch, rate, _bps, align, bits = struct.unpack_from("<HHIIHH", fmt, 0)
    if tag == 0xFFFE and len(fmt) >= 26:
        tag = struct.unpack_from("<H", fmt, 24)[0]
    width = align // nch if nch else 0
    if tag not in (1, 3) or not nch or not rate or \
            (tag == 1 and width not in (1, 2, 3, 4)) or (tag == 3 and width not in (4, 8)):
        raise ValueError("unsupported WAV format (type %d, %d bits)" % (tag, bits))
    frames = len(raw) // (width * nch)
    raw = raw[:frames * width * nch]
    floats = None
    ints = array.array("h")
    if tag == 3:
        a = array.array("f" if width == 4 else "d")
        a.frombytes(raw)
        if sys.byteorder == "big":
            a.byteswap()
        floats = [array.array("d", a[c::nch]) for c in range(nch)]
        ints.extend(int(max(-1.0, min(1.0, x if x == x else 0.0)) * 32767) for x in a)
    elif width == 1:                    # 8-bit is unsigned
        ints.extend((b - 128) << 8 for b in raw)
    else:
        if width > 2:                   # keep the top 16 bits
            top = bytearray(2 * (len(raw) // width))
            top[0::2] = raw[width - 2::width]
            top[1::2] = raw[width - 1::width]
            ints.frombytes(bytes(top))
        else:
            ints.frombytes(raw)
        if sys.byteorder == "big":
            ints.byteswap()
    loop = root = None
    if smpl is not None and len(smpl) >= 36:
        unity = struct.unpack_from("<I", smpl, 12)[0]
        root = unity if unity <= 127 else None
        if struct.unpack_from("<I", smpl, 28)[0] >= 1 and len(smpl) >= 60:
            first, last = struct.unpack_from("<II", smpl, 44)
            if first < last < frames:
                loop = (first, last)
    return {"channels": [ints[c::nch] for c in range(nch)], "floats": floats,
            "rate": rate, "width": width, "raw": raw, "nch": nch,
            "frames": frames, "loop": loop, "root": root}


def read_wav(path):
    """Read a WAV file. Returns (samples, sample_rate) where samples is a list of
    floats in [-1,1], mixed down to mono. Raises on unsupported formats."""
    w = read_wav_raw(path)
    nch, width, raw = w["nch"], w["width"], w["raw"]
    if w["floats"] is not None:
        chans, scale = w["floats"], 1.0
    elif width <= 2:
        chans, scale = w["channels"], 1.0 / 32768.0
    else:                               # full precision for 24 and 32 bit
        if width == 3:
            wide = bytearray(4 * (len(raw) // 3))
            for k in range(3):
                wide[k + 1::4] = raw[k::3]
            raw = bytes(wide)
        a = array.array("i")
        a.frombytes(raw)
        if sys.byteorder == "big":
            a.byteswap()
        chans, scale = [a[c::nch] for c in range(nch)], 1.0 / 2147483648.0
    if nch == 1:
        return [x * scale for x in chans[0]], w["rate"]
    scale /= nch
    return [sum(t) * scale for t in zip(*chans)], w["rate"]


def write_wav(path, samples, sample_rate=SAMPLE_RATE, stereo=False):
    """Write floats in [-1,1] to a 16-bit PCM WAV. If stereo is True, samples is
    interleaved L,R,L,R... Accepts a list or an array('d'); the conversion is done
    in a tight local loop to keep it quick and memory-light on long files."""
    ints = array.array("h", bytes(0))
    # preallocate and fill by index (faster than append for very long buffers)
    n = len(samples)
    ints.extend(array.array("h", bytes(2 * n)))
    idx = 0
    for s in samples:
        if s >= 1.0:
            v = 32767
        elif s <= -1.0:
            v = -32767
        else:
            v = int(s * 32767)
        ints[idx] = v
        idx += 1
    with wave.open(path, "wb") as w:
        w.setnchannels(2 if stereo else 1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(ints.tobytes())


# ---------------------------------------------------------------------------
# FFmpeg (optional) for compressed formats like MP3
# ---------------------------------------------------------------------------
def find_ffmpeg():
    """Return the path to an ffmpeg executable if one can be found, else None.
    Checks PATH and a few common install locations."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    candidates = []
    if sys.platform.startswith("win"):
        for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.environ.get("LOCALAPPDATA", "")):
            if root:
                candidates.append(os.path.join(root, "ffmpeg", "bin", "ffmpeg.exe"))
        candidates.append(r"C:\ffmpeg\bin\ffmpeg.exe")
    else:
        candidates += ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                       "/opt/homebrew/bin/ffmpeg"]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def have_ffmpeg():
    return find_ffmpeg() is not None


def _run_ffmpeg(args):
    exe = find_ffmpeg()
    if not exe:
        raise RuntimeError("FFmpeg is not available")
    cmd = [exe, "-y", "-loglevel", "error"] + args
    # hide the console window on Windows
    startupinfo = None
    creationflags = 0
    if sys.platform.startswith("win"):
        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            creationflags = 0x08000000  # CREATE_NO_WINDOW
        except Exception:
            startupinfo = None
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          startupinfo=startupinfo, creationflags=creationflags)
    if proc.returncode != 0:
        raise RuntimeError("FFmpeg failed: %s"
                           % proc.stderr.decode("utf-8", "replace")[:400])


def decode_to_wav(src_path, wav_path, sample_rate=SAMPLE_RATE):
    """Use FFmpeg to decode any audio file (mp3, m4a, ogg, flac, ...) to a mono
    16-bit WAV at the given sample rate."""
    _run_ffmpeg(["-i", src_path, "-ac", "1", "-ar", str(sample_rate),
                 "-sample_fmt", "s16", wav_path])


def encode_from_wav(wav_path, out_path, bitrate="192k"):
    """Use FFmpeg to encode a WAV to a compressed format inferred from out_path's
    extension (mp3, m4a, ogg, ...)."""
    _run_ffmpeg(["-i", wav_path, "-b:a", bitrate, out_path])


def load_audio(path, sample_rate=SAMPLE_RATE):
    """Load any supported audio file to (mono floats, sample_rate). WAV is read
    directly; other formats need FFmpeg. Raises a clear error if a compressed file
    is given without FFmpeg available."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".wav":
        return read_wav(path)
    # non-WAV: needs FFmpeg
    if not have_ffmpeg():
        raise RuntimeError(
            "This is a %s file. Reading it needs FFmpeg, which wasn't found. "
            "Install FFmpeg (or convert the file to WAV first)." % (ext or "compressed"))
    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    try:
        decode_to_wav(path, tmp.name, sample_rate)
        return read_wav(tmp.name)
    finally:
        try:
            os.unlink(tmp.name)
        except Exception:
            pass


def save_audio(samples, path, sample_rate=SAMPLE_RATE, stereo=False, bitrate="192k"):
    """Save mono/stereo floats to path. WAV is written directly; compressed
    formats (mp3, m4a, ogg) are written via FFmpeg if available, otherwise a
    RuntimeError explains that WAV should be used instead. Returns the path
    actually written (which may differ if we had to fall back to WAV)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".wav":
        write_wav(path, samples, sample_rate, stereo)
        return path
    if not have_ffmpeg():
        raise RuntimeError(
            "Saving as %s needs FFmpeg, which wasn't found. Save as WAV instead, "
            "or install FFmpeg." % ext)
    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    try:
        write_wav(tmp.name, samples, sample_rate, stereo)
        encode_from_wav(tmp.name, path, bitrate)
        return path
    finally:
        try:
            os.unlink(tmp.name)
        except Exception:
            pass
