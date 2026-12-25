# -*- coding: UTF-8 -*-
"""What every keyboard format is turned into, and safe reading of files that may
be damaged. Set -> items -> Program -> layers -> zones -> samples; or Style."""

import builtins
import os
import struct

try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    pass
# NVDA puts _ into this module; the readers import it from here.
_ = globals().get("_") or getattr(builtins, "_", None) or (lambda s: s)

NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B")


class SoundSetError(Exception):
    """str() is a sentence for the user; .code is for the program."""

    def __init__(self, text, code="damaged"):
        super().__init__(text)
        self.code = code


class Cancelled(SoundSetError):
    def __init__(self):
        # Translators: the user stopped the loading of keyboard sounds
        super().__init__(_("Cancelled."), "cancelled")


def damaged(what=""):
    if what:
        # Translators: a keyboard sound file cannot be read; {what} is the file name
        return SoundSetError(_("{what} is damaged or incomplete.").format(what=what), "damaged")
    # Translators: a keyboard sound file cannot be read
    return SoundSetError(_("The file is damaged or incomplete."), "damaged")


def protected(what):
    # Translators: {what} is a file name; its maker encrypted it
    return SoundSetError(_("{what} is protected by its maker and can only be used "
                           "on the keyboard it was bought for.").format(what=what), "protected")


class Data(object):
    """Bounded reads from an open file. Anything outside it means damage."""

    def __init__(self, path, start=0, size=None):
        self.path = path
        self._f = open(path, "rb")
        whole = os.fstat(self._f.fileno()).st_size
        self.start = start
        self.size = whole - start if size is None else size

    def read(self, pos, n):
        if pos < 0 or n < 0 or pos + n > self.size or n > 1 << 28:
            raise damaged(os.path.basename(self.path))
        self._f.seek(self.start + pos)
        got = self._f.read(n)
        if len(got) != n:
            raise damaged(os.path.basename(self.path))
        return got

    def unpack(self, fmt, pos):
        return struct.unpack(fmt, self.read(pos, struct.calcsize(fmt)))

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.close()


def text(raw):
    """A name stored in a fixed field."""
    raw = bytes(raw).split(b"\0")[0]
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        s = raw.decode("cp1252", "replace")
    return "".join(c if c.isprintable() else " " for c in s).strip()


# How samples lie in their file: "s16le", "s16be", "s8", "u8", "s24le", "s24be"
_WIDTH = {"s16le": 2, "s16be": 2, "s8": 1, "u8": 1, "s24le": 3, "s24be": 3}


class Sample(object):
    """Sound data left in its file until it is wanted: sets may be larger than
    the computer's memory."""

    def __init__(self, path, pos, frames, rate, enc="s16le", channels=1, name="",
                 loop=None, root=None, stride=None, gain=1.0, reverse=False):
        self.path, self.pos, self.frames, self.enc = path, pos, frames, enc
        self.rate = rate if 1000 <= rate <= 400000 else 44100
        self.channels, self.name, self.loop, self.root = channels, name, loop, root
        self.gain, self.reverse = gain, reverse
        # loop: (first frame, one past the last frame)
        if loop and not (0 <= loop[0] < loop[1] <= frames and loop[1] - loop[0] > 1):
            self.loop = None

    @property
    def bits(self):
        return 24 if _WIDTH[self.enc] == 3 else 16

    @property
    def key(self):
        """Two zones that use the same sound share one copy when exported."""
        return (self.path, self.pos, self.frames, self.enc, self.channels, self.rate,
                self.loop, self.gain, self.reverse)

    def blocks(self, bits=None, size=65536):
        """Yields little-endian signed PCM, `bits` wide (16 or 24)."""
        import array
        bits = bits or self.bits
        w = _WIDTH[self.enc]
        fb = w * self.channels
        with open(self.path, "rb") as f:
            for i in range(0, self.frames, size):
                n = min(size, self.frames - i)
                first = self.frames - i - n if self.reverse else i
                f.seek(self.pos + first * fb)
                raw = f.read(n * fb)
                if len(raw) < n * fb:               # cut off: silence, not a crash
                    raw += (b"\x80" if self.enc == "u8" else b"\0") * (n * fb - len(raw))
                if self.enc == "s16le":
                    a = array.array("h", raw)
                elif self.enc == "s16be":
                    a = array.array("h", raw)
                    a.byteswap()
                elif w == 1:
                    off = 128 if self.enc == "u8" else 0
                    a = array.array("h", ((((b - off + 128) & 255) - 128) << 8 for b in raw))
                else:
                    b = bytearray(len(raw) // 3 * 4)        # into the top of 32 bits
                    o = (0, 1, 2) if self.enc == "s24le" else (2, 1, 0)
                    for k in range(3):
                        b[k + 1::4] = raw[o[k]::3]
                    a = array.array("i", bytes(b))
                    if bits == 16:
                        a = array.array("h", (min(32767, (x + 32768) >> 16) for x in a))
                if self.gain != 1.0:
                    top = 32767 if a.typecode == "h" else 2147483647
                    g = self.gain
                    a = array.array(a.typecode, (max(-top, min(top, int(x * g))) for x in a))
                if self.reverse:
                    c = self.channels
                    a.reverse()                     # also swaps the channels: put them back
                    if c == 2:
                        a[0::2], a[1::2] = a[1::2], a[0::2]
                if bits == 16:
                    yield a.tobytes()
                else:
                    if a.typecode == "h":
                        a = array.array("i", (x << 16 for x in a))
                    raw = a.tobytes()
                    out = bytearray(len(a) * 3)
                    for k in range(3):
                        out[k::3] = raw[k + 1::4]
                    yield bytes(out)


class Zone(object):
    """Where one sample sounds, and how. Times in seconds, volume in dB, pan
    -1..1, tune in cents. root is the key at which the sample is untransposed."""

    def __init__(self, sample, lokey=0, hikey=127, root=60, **kw):
        self.sample, self.lokey, self.hikey, self.root = sample, lokey, hikey, root
        self.lovel, self.hivel = 1, 127
        self.tune, self.volume, self.pan = 0.0, 0.0, 0.0
        self.keytrack = 100             # cents per key; 0 for a drum that never changes
        self.attack, self.hold, self.decay = 0.0, 0.0, 0.0
        self.sustain, self.release = 1.0, 0.2
        self.cutoff, self.resonance = 0.0, 0.0      # Hz (0 = open), dB
        self.loop = "sample"            # "sample" (loop if it has one), "off", "one_shot"
        self.group = 0                  # zones of one group silence each other (hi-hats)
        self.offset = 0
        for k, v in kw.items():
            if not hasattr(self, k):
                raise AttributeError(k)
            setattr(self, k, v)


class Layer(object):
    def __init__(self, zones, name=""):
        self.zones, self.name = zones, name


class Program(object):
    def __init__(self, name, layers, kit=False, notes=()):
        self.name, self.layers, self.kit = name, layers, kit
        self.notes = list(notes)        # what could not be carried over, as sentences

    def zones(self):
        """Every zone that can sound, in range."""
        for layer in self.layers:
            for z in layer.zones:
                z.lokey, z.hikey = max(0, z.lokey), min(127, z.hikey)
                z.lovel, z.hivel = max(1, z.lovel), min(127, z.hivel)
                if z.lokey <= z.hikey and z.lovel <= z.hivel and z.sample is not None \
                        and z.sample.frames > 0:
                    yield z


class Item(object):
    def __init__(self, kind, name, id, load=None, problem="", details=""):
        self.kind, self.name, self.id = kind, name, id
        self.problem, self.details = problem, details
        self.load = load                # callable() -> Program or Style

    def __repr__(self):
        return "<Item %s %r %r>" % (self.kind, self.name, self.id)
