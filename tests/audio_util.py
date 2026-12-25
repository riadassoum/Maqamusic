# -*- coding: utf-8 -*-
"""Helpers for the audio tests: tiny SoundFonts and WAVs made on the spot, and
measurements in plain Python."""
import array
import math
import struct

SR = 44100


def sine(freq, n, amp=0.5, rate=SR):
    return array.array("h", [int(32767 * amp * math.sin(2 * math.pi * freq * i / rate))
                             for i in range(n)])


def cents(samples, freq, rate=SR):
    """How far the strongest tone near `freq` is from it, in cents: the drift of
    its phase between two windowed halves."""
    n = len(samples) // 2

    def phase(start):
        re = im = 0.0
        w = 2 * math.pi * freq / rate
        for i in range(n):
            h = 0.5 - 0.5 * math.cos(2 * math.pi * i / n)
            x = samples[start + i] * h
            re += x * math.cos(w * (start + i))
            im -= x * math.sin(w * (start + i))
        return math.atan2(im, re)
    hop = min(n, int(rate / freq * 4))
    d = phase(hop) - phase(0)
    d = (d + math.pi) % (2 * math.pi) - math.pi
    return 1200 * math.log2((freq + d * rate / (2 * math.pi * hop)) / freq)


def biggest_step(samples):
    return max(abs(b - a) for a, b in zip(samples, samples[1:]))


def rms(x):
    return math.sqrt(sum(v * v for v in x) / len(x))


def db(ratio):
    return 20 * math.log10(max(ratio, 1e-12))


def _chunk(cid, body):
    return cid + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")


def _gen(op, val):
    if isinstance(val, tuple):
        return struct.pack("<HBB", op, *val)
    return struct.pack("<Hh", op, val)


def make_sf2(samples, izones, pzones=({},), bank=0, preset=0):
    """A one-instrument SoundFont.
    samples: (pcm, rate, root, loop_start, loop_end, type, link) ...
    izones: ({generator: amount}, [modulators]) or just the dict; needs 53.
    pzones: dicts of preset-level generators."""
    pcm = array.array("h")
    shdr = b""
    for data, rate, root, ls, le, stype, link in samples:
        start = len(pcm)
        pcm.extend(data)
        shdr += b"s".ljust(20, b"\0") + struct.pack(
            "<IIIIIBbHH", start, len(pcm), start + ls, start + le, rate, root, 0,
            link, stype)
        pcm.extend([0] * 46)
    shdr += b"EOS".ljust(20, b"\0") + bytes(26)

    def bags(zones, terminal):
        bag = gen = mod = b""
        for z in zones:
            gens, mods = z if isinstance(z, tuple) else (z, [])
            bag += struct.pack("<HH", len(gen) // 4, len(mod) // 10)
            for op, val in sorted(gens.items(), key=lambda kv: (kv[0] == terminal, kv[0])):
                gen += _gen(op, val)
            for m in mods:
                mod += struct.pack("<HHhHH", *m)
        bag += struct.pack("<HH", len(gen) // 4, len(mod) // 10)
        return bag, gen + bytes(4), mod + bytes(10)
    ibag, igen, imod = bags(izones, 53)
    pbag, pgen, pmod = bags([{**z, 41: 0} for z in pzones], 41)
    inst = b"i".ljust(20, b"\0") + struct.pack("<H", 0) \
        + b"EOI".ljust(20, b"\0") + struct.pack("<H", len(izones))
    phdr = b"p".ljust(20, b"\0") + struct.pack("<HHHIII", preset, bank, 0, 0, 0, 0) \
        + b"EOP".ljust(20, b"\0") + struct.pack("<HHHIII", 0, 0, len(pzones), 0, 0, 0)
    pdta = b"".join(_chunk(c, b) for c, b in (
        (b"phdr", phdr), (b"pbag", pbag), (b"pmod", pmod), (b"pgen", pgen),
        (b"inst", inst), (b"ibag", ibag), (b"imod", imod), (b"igen", igen),
        (b"shdr", shdr)))
    body = b"sfbk" + _chunk(b"LIST", b"sdta" + _chunk(b"smpl", pcm.tobytes())) \
        + _chunk(b"LIST", b"pdta" + pdta)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def make_engine(sf2):
    """An SFEngine with no sound device, ready to be mixed by hand."""
    import sfengine
    e = sfengine.SFEngine(sf2)
    e.available = True
    return e


def mix(engine, blocks):
    """(left, right) as floats from an engine's real output. `blocks` counts 512
    frames of the built-in mixer or 1024 of the SoundFont engine, however long
    their own blocks are."""
    frames = blocks * int(engine._stage._period)
    out = array.array("h")
    while len(out) < 2 * frames:
        out.frombytes(engine._mix())
    return [v / 32767.0 for v in out[0::2]], [v / 32767.0 for v in out[1::2]]


def write_wav(path, frames, width=2, nch=1, rate=SR, fmt=1, extra=b""):
    """frames: interleaved values -1..1."""
    if fmt == 3:
        raw = struct.pack("<%df" % len(frames), *frames)
    elif width == 1:
        raw = bytes(int(v * 127) + 128 for v in frames)
    else:
        top = (1 << (8 * width - 1)) - 1
        raw = b"".join(int(v * top).to_bytes(width, "little", signed=True) for v in frames)
    head = struct.pack("<HHIIHH", fmt, nch, rate, rate * nch * width, nch * width, width * 8)
    body = b"WAVE" + _chunk(b"fmt ", head) + extra + _chunk(b"data", raw)
    with open(str(path), "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)


def smpl_chunk(root, start, last):
    return _chunk(b"smpl", struct.pack("<9I", 0, 0, 0, root, 0, 0, 0, 1, 0)
                  + struct.pack("<6I", 0, 0, start, last, 0, 0))
