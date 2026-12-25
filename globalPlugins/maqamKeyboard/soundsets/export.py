# -*- coding: UTF-8 -*-
"""Writes a Program as SFZ with WAV files, or as a SoundFont 2. Both keep the
pitch of every zone to the cent, so quarter tones stay exact in the players."""

import math
import os
import re
import struct

from .model import Cancelled, SoundSetError, _


def safe_name(name, default="sound"):
    """A file name every Windows accepts."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f$#=]', "_", name).strip(" .")[:60].strip(" .")
    if not s or re.fullmatch(r"(?i)con|prn|aux|nul|(com|lpt)[0-9]", s):
        s = default
    return s


class _Meter(object):
    def __init__(self, samples, progress, cancelled, label):
        self.total = sum(s.frames for s in samples) or 1
        self.done, self.progress, self.cancelled, self.label = 0, progress, cancelled, label

    def step(self, frames):
        if self.cancelled is not None and self.cancelled():
            raise Cancelled()
        self.done += frames
        if self.progress is not None:
            self.progress(min(self.done, self.total), self.total, self.label)


def _collect(program):
    zones = list(program.zones())
    if not zones:
        # Translators: a keyboard sound holds no recording that can be played
        raise SoundSetError(_("This sound has nothing in it to play."), "empty")
    samples = {}
    for z in zones:
        samples.setdefault(z.sample.key, z.sample)
    return zones, samples


def _write_wav(path, s, meter):
    width = s.bits // 8
    size = s.frames * s.channels * width
    smpl = b""
    if s.loop:
        smpl = struct.pack("<9I6I", 0, 0, int(1e9 / s.rate), s.root or 60, 0, 0, 0, 1, 0,
                           0, 0, s.loop[0], s.loop[1] - 1, 0, 0)
        smpl = b"smpl" + struct.pack("<I", len(smpl)) + smpl
    if size + len(smpl) + 64 > 0xFFFFFFFF:
        # Translators: a recording inside a keyboard sound is over 4 gigabytes
        raise SoundSetError(_("A recording in this sound is too large."), "unsupported")
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + size + (size & 1) + len(smpl)) + b"WAVEfmt ")
        f.write(struct.pack("<IHHIIHH", 16, 1, s.channels, s.rate,
                            s.rate * s.channels * width, s.channels * width, width * 8))
        f.write(smpl + b"data" + struct.pack("<I", size))
        for block in s.blocks():
            f.write(block)
            meter.step(len(block) // (width * s.channels))
        if size & 1:
            f.write(b"\0")


def _num(x):
    return ("%.4f" % x).rstrip("0").rstrip(".")


def write_sfz(program, folder, progress=None, cancelled=None):
    zones, samples = _collect(program)
    base = safe_name(program.name)
    sub = base + " samples"
    os.makedirs(os.path.join(folder, sub), exist_ok=True)
    meter = _Meter(samples.values(), progress, cancelled, program.name)
    files = {}
    for n, (key, s) in enumerate(samples.items()):
        files[key] = "%03d %s.wav" % (n + 1, safe_name(s.name, "sample"))
        _write_wav(os.path.join(folder, sub, files[key]), s, meter)
    lines = ["// %s" % program.name.replace("\n", " "), ""]
    for z in zones:
        s = z.sample
        op = ["<region>", "sample=%s/%s" % (sub, files[s.key])]
        op.append("lokey=%d hikey=%d pitch_keycenter=%d" % (z.lokey, z.hikey, z.root))
        if z.lovel > 1 or z.hivel < 127:
            op.append("lovel=%d hivel=%d" % (z.lovel if z.lovel > 1 else 0, z.hivel))
        for name, value, default in (
                ("tune", z.tune, 0), ("volume", z.volume, 0), ("pan", z.pan * 100, 0),
                ("pitch_keytrack", z.keytrack, 100), ("ampeg_attack", z.attack, 0),
                ("ampeg_hold", z.hold, 0), ("ampeg_decay", z.decay, 0),
                ("ampeg_sustain", z.sustain * 100, 100), ("ampeg_release", z.release, None),
                ("cutoff", z.cutoff, 0), ("resonance", z.resonance, 0)):
            if value != default:
                op.append("%s=%s" % (name, _num(value)))
        if z.offset:
            op.append("offset=%d" % z.offset)
        if z.loop == "one_shot":
            op.append("loop_mode=one_shot")
        elif s.loop and z.loop == "sample":
            op.append("loop_mode=loop_continuous loop_start=%d loop_end=%d"
                      % (s.loop[0], s.loop[1] - 1))
        else:
            op.append("loop_mode=no_loop")
        if z.group:
            op.append("group=%d off_by=%d" % (z.group, z.group))
        lines.append("\n".join(op) + "\n")
    path = os.path.join(folder, base + ".sfz")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines))
    return path


# ---- SoundFont 2 ----

def _timecents(sec):
    return max(-12000, min(8000, int(round(1200 * math.log2(sec))))) if sec > 0.001 else -12000


def _short(name):
    return name.encode("ascii", "replace")[:19].ljust(20, b"\0")


def _chunk(tag, body):
    return tag + struct.pack("<I", len(body)) + body + b"\0" * (len(body) & 1)


def write_sf2(program, folder, progress=None, cancelled=None):
    """One preset, bank 0 program 0 (bank 128 for a kit)."""
    zones, samples = _collect(program)
    os.makedirs(folder, exist_ok=True)
    meter = _Meter(samples.values(), progress, cancelled, program.name)
    pad = 46                                    # the silence SF2 asks for after each sample
    total = sum((s.frames + pad) * s.channels * 2 for s in samples.values())
    if total > 0xFFF00000:
        # Translators: a keyboard sound cannot be written as a SoundFont
        raise SoundSetError(_("This sound is too large for a SoundFont file."), "unsupported")
    index, shdr, start = {}, b"", 0             # sample key -> number(s) of its header
    for s in samples.values():
        loop = s.loop or (0, 0)
        index[s.key] = len(shdr) // 46
        for c in range(s.channels):
            kind = 1 if s.channels == 1 else (4, 2)[c]
            link = 0 if s.channels == 1 else len(shdr) // 46 + (1, -1)[c]
            shdr += _short(s.name or "sample") + struct.pack(
                "<5IBbHH", start, start + s.frames, start + loop[0], start + loop[1],
                s.rate, 60, 0, link, kind)
            start += s.frames + pad
    count = len(shdr) // 46
    shdr += _short("EOS") + b"\0" * 26

    ibag, igen = b"", b""
    ngen = 0

    def gen(op, val):
        nonlocal igen, ngen
        igen += struct.pack("<Hh", op, max(-32768, min(32767, int(round(val)))))
        ngen += 1
    # The attenuation field cannot go below zero, so a program with louder zones
    # is turned down as a whole and its balance is kept.
    top = max(0.0, max(z.volume for z in zones))
    n_bags = 0
    for z in zones:
        s = z.sample
        for c in range(s.channels):
            ibag += struct.pack("<HH", ngen, 0)
            n_bags += 1
            igen += struct.pack("<HBB", 43, z.lokey, z.hikey)
            igen += struct.pack("<HBB", 44, z.lovel if z.lovel > 1 else 0, z.hivel)
            ngen += 2
            if z.offset:
                gen(4, z.offset // 32768)
                gen(0, z.offset % 32768)
            if z.cutoff:
                gen(8, 1200 * math.log2(max(20.0, z.cutoff) / 8.176))
                gen(9, z.resonance * 10)
            pan = z.pan if s.channels == 1 else (-1, 1)[c]
            if pan:
                gen(17, pan * 500)
            for op, sec in ((34, z.attack), (35, z.hold), (36, z.decay), (38, z.release)):
                if sec > 0.001:
                    gen(op, _timecents(sec))
            if z.sustain < 1:
                gen(37, 1440 if z.sustain <= 0 else min(1440, -200 * math.log10(z.sustain)))
            # Players multiply this field by 0.4, as the first hardware did.
            if top > z.volume:
                gen(48, (top - z.volume) * 10 / 0.4)
            coarse = int(round(z.tune / 100.0))
            gen(51, coarse)
            gen(52, z.tune - coarse * 100)
            if z.keytrack != 100:
                gen(56, z.keytrack)
            gen(54, 1 if s.loop and z.loop == "sample" else 0)
            if z.group:
                gen(57, z.group)
            gen(58, z.root)
            gen(53, index[s.key] + c)           # must come last
    if n_bags > 65000 or ngen > 65000 or count > 65000:
        raise SoundSetError(_("This sound is too large for a SoundFont file."), "unsupported")
    ibag += struct.pack("<HH", ngen, 0)
    igen += b"\0" * 4
    name = _short(program.name)
    phdr = name + struct.pack("<HHHIII", 0, 128 if program.kit else 0, 0, 0, 0, 0)
    phdr += _short("EOP") + struct.pack("<HHHIII", 0, 0, 1, 0, 0, 0)
    pdta = b"pdta" + b"".join((
        _chunk(b"phdr", phdr), _chunk(b"pbag", struct.pack("<4H", 0, 0, 1, 0)),
        _chunk(b"pmod", b"\0" * 10), _chunk(b"pgen", struct.pack("<HHHH", 41, 0, 0, 0)),
        _chunk(b"inst", name + b"\0\0" + _short("EOI") + struct.pack("<H", n_bags)),
        _chunk(b"ibag", ibag), _chunk(b"imod", b"\0" * 10), _chunk(b"igen", igen),
        _chunk(b"shdr", shdr)))
    info = b"INFO" + _chunk(b"ifil", struct.pack("<HH", 2, 1)) + \
        _chunk(b"isng", b"EMU8000\0") + _chunk(b"INAM", name)
    path = os.path.join(folder, safe_name(program.name) + ".sf2")
    size = 4 + 8 + len(info) + 8 + 12 + total + 8 + len(pdta)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", size) + b"sfbk")
        f.write(b"LIST" + struct.pack("<I", len(info)) + info)
        f.write(b"LIST" + struct.pack("<I", 12 + total) + b"sdta" +
                b"smpl" + struct.pack("<I", total))
        for s in samples.values():
            for c in range(s.channels):
                for block in s.blocks(16):
                    if s.channels > 1:
                        import array
                        block = array.array("h", block)[c::s.channels].tobytes()
                    f.write(block)
                    meter.step(len(block) // 2 // s.channels)
                f.write(b"\0" * (pad * 2))
        f.write(b"LIST" + struct.pack("<I", len(pdta)) + pdta)
    return path
