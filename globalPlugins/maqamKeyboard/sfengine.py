# -*- coding: utf-8 -*-
"""
A pure-Python SoundFont (SF2) sample-playback engine.

This is the optional third sound engine for the Maqam Keyboard. Unlike the
built-in synth (which generates tones from scratch) this one plays the recorded
instrument samples stored in a SoundFont (.sf2) file, which sounds much more
realistic. It needs no external libraries and no installation: it parses the
SF2 itself and plays the samples through the same Windows waveOut path the
built-in mixer uses.

Design notes:
  * Only uncompressed SF2 is supported (not the Ogg-compressed sf3/sfo), because
    decoding Vorbis in pure Python would be far too slow. The bundled SoundFont
    is uncompressed; user-provided files must be uncompressed SF2 too.
  * Quarter tones are free: we resample the sample by an arbitrary pitch ratio,
    so any cents offset works (no MIDI pitch-bend limits).
  * Output is stereo, matching the rest of the add-on.

The engine exposes a small interface mirroring the built-in Synth so the plugin
can treat all engines alike:
    SFEngine(path) -> load a soundfont (raises on failure)
    .available                    True if a soundfont is loaded and audio is up
    .set_program(gm_program)      choose a General MIDI instrument (0..127)
    .note_on(freq) -> handle      start a note at an absolute frequency (Hz)
    .note_off(handle)             release a note
    .stop_all()                   silence everything
    .set_master(level)            0..1 output level
    .close()                      shut down audio and free resources
"""

import os
import struct
import math
import threading
import time

try:
    import ctypes
    from ctypes import wintypes
    _HAVE_CTYPES = True
except Exception:
    _HAVE_CTYPES = False

try:
    from . import audioout as _out
except Exception:       # flat import, as the add-on itself does
    import audioout as _out
try:
    from . import livesound as _live
except Exception:
    import livesound as _live


def _now():
    """A monotonic clock for latency/scheduling decisions."""
    try:
        return time.perf_counter()
    except Exception:
        return time.time()

SAMPLE_RATE = 44100
# Audio block size and buffer pool. The pure-Python mixer wakes once per block,
# so a smaller block lowers the time before a freshly pressed note reaches the
# speakers (the live-play latency). But the audio thread is subject to Python's
# GIL and OS scheduling, so it can be momentarily delayed; if the queue of
# already-rendered audio drains during such a delay, the sound card underruns and
# you hear a stutter (a held note breaking up as if rapidly re-pressed). The total
# queued audio (block size x in-flight buffers) must therefore stay comfortably
# longer than any likely thread stall.
#
# All this only matters while the audio engine is not there to play (see
# livesound.py): its queue is a few milliseconds.
BLOCK = 512                # ~12 ms
NUM_BUFFERS = 48           # size of the pre-allocated buffer pool; large enough
                           # to ride out long thread stalls when the CPU is busy
                           # with other programs, without reallocating anything.
QUEUE_LIVE = 6             # buffers in flight for live play to begin with (~70 ms)
QUEUE_LIVE_MOST = 12       # what that grows to on a computer where it ran dry
QUEUE_BUSY = 20            # live play when the CPU is loaded (~232 ms). Entered
                           # automatically when blocks start rendering slowly, so
                           # live play stops glitching under load while staying
                           # reasonably responsive.
QUEUE_HEAVY = 32           # buffers kept in flight under heavy load (~372 ms) —
                           # deep enough that even if the OS doesn't schedule our
                           # thread for a third of a second (common under load),
                           # the device still has audio to play and doesn't glitch.
CHANNELS = 2
BITS = 16
# Maximum simultaneous voices. This is a pure-Python software synth: each voice
# is mixed sample-by-sample on the audio thread. Measured cost is about half a
# millisecond per voice per block; with a ~23 ms block budget the engine could
# in principle run ~40 voices, but real user machines are often slower than the
# development one, so the cap is set conservatively to keep a comfortable margin
# (roughly 2.5x headroom) and avoid the underruns that cause lag and glitching.
# The voice stealer drops releasing tails first, then percussion one-shots, then
# the quietest note, so real polyphony up to this number is preserved and only
# the least-audible voices are ever dropped under extreme density.
MAX_VOICES = 24

# Of that ceiling, at most this many may be percussion one-shots at once. A busy
# drum track (hi-hats on every sixteenth) would otherwise spawn many overlapping
# voices and starve the melodic instruments — the symptom being a piano or guitar
# that "overloads" and breaks up. Capping percussion separately guarantees the
# melody always has room (at least MAX_VOICES - MAX_PERC_VOICES voices), and
# drums are short anyway so a tight cap is inaudible.
MAX_PERC_VOICES = 8
# Notes never release faster than this, so letting go of a key fades the sound
# smoothly instead of chopping it off abruptly.
MIN_RELEASE_SEC = 0.12


# ---------------------------------------------------------------------------
# SF2 parsing
# ---------------------------------------------------------------------------

# A subset of the SF2 generator operators we care about (SoundFont 2.01 spec).
GEN_startAddrsOffset = 0
GEN_endAddrsOffset = 1
GEN_startloopAddrsOffset = 2
GEN_endloopAddrsOffset = 3
GEN_startAddrsCoarseOffset = 4
GEN_endAddrsCoarseOffset = 12
GEN_startloopAddrsCoarseOffset = 45
GEN_endloopAddrsCoarseOffset = 50
GEN_pan = 17
# Volume envelope. These follow the numbering of the SoundFont specification
# (section 8.1.2); 3.9.3 and earlier were off by one from hold onwards, so every
# real SoundFont played with its decay read as hold and its sustain as decay.
GEN_delayVolEnv = 33
GEN_attackVolEnv = 34
GEN_holdVolEnv = 35
GEN_decayVolEnv = 36
GEN_sustainVolEnv = 37
GEN_releaseVolEnv = 38
GEN_keynumToVolEnvHold = 39
GEN_keynumToVolEnvDecay = 40
GEN_exclusiveClass = 57
GEN_instrument = 41
GEN_keyRange = 43
GEN_velRange = 44
GEN_sampleID = 53
GEN_sampleModes = 54
GEN_overridingRootKey = 58
GEN_coarseTune = 51
GEN_fineTune = 52
GEN_scaleTuning = 56   # cents per semitone of key travel (default 100)
GEN_initialAttenuation = 48
GEN_initialFilterFc = 8    # low-pass cutoff, absolute cents
GEN_initialFilterQ = 9     # low-pass resonance, centibels

# --- SF2 modulator support ---
# Modulator DESTINATIONS we act on (they are generator operator numbers).
_MOD_DEST_FILTER_FC = GEN_initialFilterFc
_MOD_DEST_ATTENUATION = GEN_initialAttenuation  # 48, defined above
_MOD_DEST_PITCH = 51        # coarse tune (semitones) — used for pitch-bend-ish mods

# A modulator SOURCE is a 16-bit field: bit0-6 = controller index, bit7 = CC flag
# (0 = general controller, 1 = MIDI CC), bit8 = direction (0 = min->max,
# 1 = max->min), bit9 = polarity (0 = unipolar, 1 = bipolar), bit10-15 = curve
# type (0 linear, 1 concave, 2 convex, 3 switch).
_SRC_VELOCITY = 2          # general controller 2 = note-on velocity
_SRC_KEY = 3               # general controller 3 = note-on key number

# The SF2 spec's default modulators (section 8.4). FluidR3 and most real
# soundfonts rely on these being present even though they are not written into the
# file. The two that matter most for how an instrument actually sounds:
#   * velocity -> initial filter cutoff (soft notes darker, loud notes brighter)
#   * velocity -> initial attenuation   (soft notes quieter)
# Each entry is (src, dest, amount, amt_src, transform) matching the file format.
_DEFAULT_MODULATORS = [
    # MIDI note-on velocity to initial filter cutoff. The spec's figure is -2400
    # cents on a linear source; most players (FluidSynth included) find that far
    # too dull, so we keep a gentle concave version of it.
    (0x0502, _MOD_DEST_FILTER_FC, -1200, 0, 0),
    # MIDI note-on velocity to initial attenuation: amount 960 cB,
    # source = velocity, concave, max->min, unipolar  (0x0502)
    (0x0502, _MOD_DEST_ATTENUATION, 960, 0, 0),
]


def _mod_source_value(src, velocity, key):
    """Evaluate a modulator source field to a normalised value in [0,1] (or
    [-1,1] if bipolar), applying the SF2 source transform. Only the general
    controllers we support (velocity, key) are handled; unknown sources return 0
    so the modulator has no effect (safe)."""
    index = src & 0x7F
    is_cc = (src >> 7) & 1
    direction = (src >> 8) & 1     # 0: min->max, 1: max->min
    polarity = (src >> 9) & 1      # 0: unipolar, 1: bipolar
    curve = (src >> 10) & 0x3F     # 0 linear, 1 concave, 2 convex, 3 switch
    if is_cc:
        return 0.0                 # MIDI CC sources not tracked here
    if index == _SRC_VELOCITY:
        x = max(0, min(127, velocity)) / 127.0
    elif index == _SRC_KEY:
        x = max(0, min(127, key)) / 127.0
    else:
        return 0.0
    if direction:
        x = 1.0 - x
    # transform curves (SF2 spec 8.4.2). Concave/convex are the perceptual curves.
    if curve == 1:      # concave
        if x <= 0.0:
            x = 0.0
        elif x >= 1.0:
            x = 1.0
        else:
            # 40/96 (the spec squares the value inside its logarithm): this is
            # what makes loudness follow velocity squared, as in every SF2 player.
            x = -(40.0 / 96.0) * math.log10(1.0 - x)
            if x > 1.0:
                x = 1.0
    elif curve == 2:    # convex
        if x <= 0.0:
            x = 0.0
        elif x >= 1.0:
            x = 1.0
        else:
            x = 1.0 + (40.0 / 96.0) * math.log10(x)
            if x < 0.0:
                x = 0.0
    elif curve == 3:    # switch
        x = 1.0 if x >= 0.5 else 0.0
    # else linear: x unchanged
    if polarity:
        x = 2.0 * x - 1.0
    return x


def _eval_modulators(mods, velocity, key, dest):
    """Sum the contributions of all modulators that target `dest`, returning the
    total offset to add to that generator (in the generator's native units:
    cents for filter cutoff/pitch, centibels for attenuation)."""
    total = 0.0
    for (src, mdest, amount, amt_src, trans) in mods:
        if mdest != dest:
            continue
        sv = _mod_source_value(src, velocity, key)
        if sv == 0.0:
            continue
        if amt_src:
            sv *= _mod_source_value(amt_src, velocity, key)
        total += amount * sv
    return total


def _mod_key(m):
    """What makes two modulators "the same" for overriding: source, destination,
    amount source and transform. A velocity-to-filter modulator counts as the same
    whatever its curve, because fonts silence the default one by restating it with
    the spec's own linear source (0x0102) while ours is concave."""
    src = m[0]
    if m[1] == _MOD_DEST_FILTER_FC and (src & 0x7F) == _SRC_VELOCITY and not src & 0x80:
        return (_SRC_VELOCITY, m[1], 0, 0)
    return (src, m[1], m[3], m[4])


def _merge_modulators(*mod_lists):
    """The default modulators overlaid with instrument-level zone modulators: one
    identical to an earlier entry REPLACES it (per the SF2 spec), others are
    appended. Preset-level modulators are not merged here: they ADD."""
    merged = list(_DEFAULT_MODULATORS)
    for mods in mod_lists:
        for m in mods or ():
            key = _mod_key(m)
            for i, em in enumerate(merged):
                if _mod_key(em) == key:
                    merged[i] = m
                    break
            else:
                merged.append(m)
    return merged


# --- General-MIDI instrument loudness balance --------------------------------
# Many soundfonts (including small "GM" fonts) leave every preset at the same
# initial attenuation, so a flute and a trumpet come out equally loud, which is
# wrong. This gentle per-program balance nudges each GM instrument toward a
# sensible relative level (based on how these instruments actually sit in a mix):
# quiet instruments (flutes, guitars, plucked things) come up a little, loud ones
# (brass, reeds, organs) come down a little. It is deliberately MILD (roughly
# +/-30%) and is applied on top of whatever the font already specifies, so a
# well-balanced font is barely affected while a flat font is noticeably improved.
# Values are linear gain multipliers, indexed by GM program 0..127.
_GM_BALANCE = [
    # 0-7 pianos
    1.00, 1.00, 1.00, 1.00, 1.05, 1.05, 1.05, 1.05,
    # 8-15 chromatic percussion (bells/mallets — a touch louder, they're thin)
    1.15, 1.15, 1.10, 1.10, 1.15, 1.15, 1.05, 1.10,
    # 16-23 organs (strong/steady — bring down)
    0.80, 0.80, 0.80, 0.78, 0.82, 0.85, 0.85, 0.85,
    # 24-31 guitars (plucked, often thin in fonts — bring up)
    1.15, 1.12, 1.12, 1.10, 1.10, 0.95, 0.90, 1.05,
    # 32-39 basses (full — slightly down)
    0.95, 0.92, 0.92, 0.95, 0.90, 0.90, 0.90, 0.90,
    # 40-47 strings/orchestral (violin/viola/cello a bit up, ensembles neutral)
    1.10, 1.10, 1.08, 1.05, 1.00, 1.10, 1.10, 0.95,
    # 48-55 ensembles / voices (full — neutral to slightly down)
    0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 0.90,
    # 56-63 brass (loud — bring down)
    0.82, 0.82, 0.80, 0.82, 0.82, 0.85, 0.85, 0.85,
    # 64-71 reeds (loud/present — down)
    0.85, 0.85, 0.85, 0.85, 0.90, 0.90, 0.90, 0.88,
    # 72-79 pipes/flutes (thin/quiet — up)
    1.12, 1.12, 1.10, 1.10, 1.12, 1.10, 1.10, 1.10,
    # 80-87 synth leads (present — slightly down)
    0.90, 0.90, 0.92, 0.92, 0.90, 0.90, 0.92, 0.92,
    # 88-95 synth pads (soft washes — up a touch)
    1.05, 1.05, 1.05, 1.05, 1.05, 1.08, 1.05, 1.05,
    # 96-103 synth FX (neutral)
    1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00,
    # 104-111 ethnic plucked (sitar/banjo/koto — up, they're thin)
    1.12, 1.12, 1.10, 1.10, 1.10, 1.05, 1.05, 1.00,
    # 112-119 tuned percussion (up a little)
    1.10, 1.10, 1.05, 1.05, 1.05, 1.05, 1.00, 1.00,
    # 120-127 sound effects (neutral)
    1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00,
]


def _gm_balance(program):
    """A gentle loudness multiplier for a GM program (0..127), to balance
    instruments that a flat soundfont would otherwise play at equal level."""
    try:
        p = int(program)
        if 0 <= p < len(_GM_BALANCE):
            return _GM_BALANCE[p]
    except Exception:
        pass
    return 1.0


class SF2Error(Exception):
    pass


class _Sample(object):
    __slots__ = ("name", "start", "end", "startloop", "endloop",
                 "sample_rate", "original_pitch", "pitch_correction",
                 "sample_link", "sample_type")


class _Zone(object):
    """A generator zone (an instrument zone or preset zone) holding the gen
    operators that apply to it, and any modulators (real-time controllers such as
    velocity->filter) attached to the zone."""
    __slots__ = ("gens", "mods")

    def __init__(self):
        self.gens = {}
        self.mods = None


class SoundFont(object):
    """Parses an uncompressed SF2 file and exposes presets -> instruments ->
    sample zones. Only what the engine needs is decoded."""

    def __init__(self, path_or_bytes):
        if isinstance(path_or_bytes, (bytes, bytearray)):
            data = bytes(path_or_bytes)
        else:
            with open(path_or_bytes, "rb") as fp:
                data = fp.read()
        self._data = data
        self.samples = []           # list of _Sample
        self.sample_data = None     # array('h') of all PCM samples (mono)
        self.sample_offset = 0      # where they begin in the file
        self.path = None            # that file, when it was not given as bytes
        self.instruments = []       # list of (name, [zones])
        self.presets = {}           # (bank, preset) -> [preset zones]
        self._parse(data)

    # -- low-level chunk walking --
    def _subchunks(self, data, off, end):
        out = []
        while off + 8 <= end:
            cid = data[off:off + 4]
            sz = struct.unpack_from("<I", data, off + 4)[0]
            out.append((cid, off + 8, sz))
            off += 8 + sz + (sz & 1)
        return out

    def _parse(self, data):
        if data[:4] != b"RIFF" or data[8:12] != b"sfbk":
            raise SF2Error("not an SF2 file")
        riff_sz = struct.unpack_from("<I", data, 4)[0]
        end = min(len(data), 8 + riff_sz)
        sdta_smpl = None
        pdta = None
        for cid, off, sz in self._subchunks(data, 12, end):
            if cid != b"LIST":
                continue
            ltype = data[off:off + 4]
            inner_off = off + 4
            inner_end = off + sz
            if ltype == b"sdta":
                for scid, soff, ssz in self._subchunks(data, inner_off, inner_end):
                    if scid == b"smpl":
                        sdta_smpl = (soff, ssz)
            elif ltype == b"pdta":
                pdta = {}
                for scid, soff, ssz in self._subchunks(data, inner_off, inner_end):
                    pdta[scid] = (soff, ssz)
        if sdta_smpl is None or pdta is None:
            raise SF2Error("SF2 missing sample or preset data (maybe compressed sf3?)")

        # raw PCM samples (16-bit signed, mono, concatenated)
        soff, ssz = sdta_smpl
        self.sample_offset = soff
        import array
        arr = array.array("h")
        arr.frombytes(data[soff:soff + (ssz - (ssz % 2))])
        if struct.pack("<H", 1) != struct.pack("=H", 1):  # ensure little-endian
            arr.byteswap()
        self.sample_data = arr

        # sample headers (shdr)
        self._parse_shdr(data, pdta)
        # instruments (inst, ibag, igen)
        self._parse_instruments(data, pdta)
        # presets (phdr, pbag, pgen)
        self._parse_presets(data, pdta)

    def _parse_shdr(self, data, pdta):
        if b"shdr" not in pdta:
            raise SF2Error("no shdr")
        off, sz = pdta[b"shdr"]
        n = sz // 46
        for i in range(n):
            base = off + i * 46
            name = data[base:base + 20].split(b"\x00")[0].decode("latin-1", "ignore")
            (start, ends, startloop, endloop, srate) = struct.unpack_from("<IIIII", data, base + 20)
            orig_pitch = data[base + 40]
            corr = struct.unpack_from("<b", data, base + 41)[0]
            sample_link = struct.unpack_from("<H", data, base + 42)[0]
            stype = struct.unpack_from("<H", data, base + 44)[0]
            if name == "EOS":
                break
            s = _Sample()
            s.name = name
            s.start = start
            s.end = ends
            s.startloop = startloop
            s.endloop = endloop
            s.sample_rate = srate or SAMPLE_RATE
            s.original_pitch = orig_pitch if orig_pitch <= 127 else 60
            s.pitch_correction = corr
            s.sample_link = sample_link
            s.sample_type = stype
            self.samples.append(s)

    def _read_gens(self, data, gen_off, gen_count):
        """Read a run of gen records into a dict {oper: amount}."""
        gens = {}
        for g in range(gen_count):
            base = gen_off + g * 4
            oper = struct.unpack_from("<H", data, base)[0]
            amount_raw = data[base + 2:base + 4]
            gens[oper] = amount_raw  # keep raw 2 bytes; interpret per-oper later
        return gens

    def _read_mods(self, data, mod_off, mod_count):
        """Read a run of modulator records. Each SFModList record is 10 bytes:
        sfModSrcOper(2), sfModDestOper(2), modAmount(2, signed), sfModAmtSrcOper(2),
        sfModTransOper(2). We keep the parsed tuples so the voice can apply them
        (velocity/key -> filter, attenuation, pitch, etc.). Returns a list."""
        mods = []
        for m in range(mod_count):
            base = mod_off + m * 10
            src = struct.unpack_from("<H", data, base)[0]
            dest = struct.unpack_from("<H", data, base + 2)[0]
            amount = struct.unpack_from("<h", data, base + 4)[0]
            amt_src = struct.unpack_from("<H", data, base + 6)[0]
            trans = struct.unpack_from("<H", data, base + 8)[0]
            mods.append((src, dest, amount, amt_src, trans))
        return mods

    def _parse_instruments(self, data, pdta):
        ioff, isz = pdta[b"inst"]
        baoff, basz = pdta[b"ibag"]
        goff, gsz = pdta[b"igen"]
        moff, msz = pdta.get(b"imod", (0, 0))
        ninst = isz // 22
        # inst records: name(20) + bagIndex(2)
        inst_list = []
        for i in range(ninst):
            base = ioff + i * 22
            name = data[base:base + 20].split(b"\x00")[0].decode("latin-1", "ignore")
            bag_idx = struct.unpack_from("<H", data, base + 20)[0]
            inst_list.append((name, bag_idx))
        for i in range(len(inst_list) - 1):  # last is terminal
            name, bag_start = inst_list[i]
            bag_end = inst_list[i + 1][1]
            zones = []
            for b in range(bag_start, bag_end):
                # each ibag record is genNdx(2) + modNdx(2)
                gstart = struct.unpack_from("<H", data, baoff + b * 4)[0]
                gend = struct.unpack_from("<H", data, baoff + (b + 1) * 4)[0]
                z = _Zone()
                z.gens = self._read_gens(data, goff + gstart * 4, gend - gstart)
                if msz:
                    mstart = struct.unpack_from("<H", data, baoff + b * 4 + 2)[0]
                    mend = struct.unpack_from("<H", data, baoff + (b + 1) * 4 + 2)[0]
                    if mend > mstart:
                        z.mods = self._read_mods(data, moff + mstart * 10, mend - mstart)
                zones.append(z)
            self.instruments.append((name, zones))

    def _parse_presets(self, data, pdta):
        poff, psz = pdta[b"phdr"]
        baoff, basz = pdta[b"pbag"]
        goff, gsz = pdta[b"pgen"]
        moff, msz = pdta.get(b"pmod", (0, 0))
        nph = psz // 38
        ph_list = []
        for i in range(nph):
            base = poff + i * 38
            name = data[base:base + 20].split(b"\x00")[0].decode("latin-1", "ignore")
            preset, bank, bag_idx = struct.unpack_from("<HHH", data, base + 20)
            ph_list.append((name, preset, bank, bag_idx))
        for i in range(len(ph_list) - 1):
            name, preset, bank, bag_start = ph_list[i]
            bag_end = ph_list[i + 1][3]
            zones = []
            for b in range(bag_start, bag_end):
                gstart = struct.unpack_from("<H", data, baoff + b * 4)[0]
                gend = struct.unpack_from("<H", data, baoff + (b + 1) * 4)[0]
                z = _Zone()
                z.gens = self._read_gens(data, goff + gstart * 4, gend - gstart)
                if msz:
                    mstart = struct.unpack_from("<H", data, baoff + b * 4 + 2)[0]
                    mend = struct.unpack_from("<H", data, baoff + (b + 1) * 4 + 2)[0]
                    if mend > mstart:
                        z.mods = self._read_mods(data, moff + mstart * 10, mend - mstart)
                zones.append(z)
            self.presets[(bank, preset)] = zones

    # -- helpers to interpret gen amounts --
    @staticmethod
    def _as_short(raw):
        return struct.unpack("<h", raw)[0]

    @staticmethod
    def _as_ushort(raw):
        return struct.unpack("<H", raw)[0]

    @staticmethod
    def _as_range(raw):
        return raw[0], raw[1]  # lo, hi bytes

    # A real preset rarely layers more than a stereo pair or two. The cap keeps an
    # extravagant font from spending the whole polyphony on a single key.
    MAX_ZONES = 8

    def _in_range(self, gens, key, vel, global_gens, use_vel=True):
        """True if a zone's key (and velocity) range covers this note. A range on
        the global zone applies to every zone that does not state its own."""
        r = gens.get(GEN_keyRange, global_gens.get(GEN_keyRange))
        if r is not None and not (r[0] <= key <= r[1]):
            return False
        if use_vel:
            r = gens.get(GEN_velRange, global_gens.get(GEN_velRange))
            if r is not None and not (r[0] <= vel <= r[1]):
                return False
        return True

    @staticmethod
    def _key_distance(gens, key):
        r = gens.get(GEN_keyRange)
        if r is None:
            return 0
        if key < r[0]:
            return r[0] - key
        return key - r[1] if key > r[1] else 0

    @staticmethod
    def _split_zones(zones, terminal):
        """(global zone or None, the playable zones). Only the FIRST zone may be a
        global one; a later zone without its terminal generator is ignored, as the
        spec requires."""
        glob = None
        if zones and terminal not in zones[0].gens:
            glob = zones[0]
        return glob, [z for z in zones if terminal in z.gens]

    def select_zone(self, bank, preset, key, vel=64, exact_key=False):
        """The first (main) zone for a note, or None. See select_zones."""
        zs = self.select_zones(bank, preset, key, vel, exact_key)
        return zs[0] if zs else None

    def select_zones(self, bank, preset, key, vel=64, exact_key=False):
        """Resolve (bank, preset) + a MIDI key and velocity into every sample that
        should sound, as a list of parameter dicts (empty when there is none).
        Layers and the two halves of a stereo sample are separate zones in SF2, so
        stopping at the first match loses layers and can leave an instrument in
        one ear only.

        exact_key controls ONLY the last-resort nearest-key fallback. For melodic
        notes (exact_key=False) an out-of-range key snaps to the closest sample, so
        every instrument still sounds. For percussion (exact_key=True) it does NOT:
        a drum key is a distinct instrument, so a key no zone covers stays silent
        rather than playing the WRONG drum.
        """
        pzones = self.presets.get((bank, preset))
        if pzones is None and bank != 128:
            # fall back to the same preset in bank 0 — but NEVER for bank 128,
            # the percussion bank: a drum kit has nothing to do with melodic
            # program 0, so if the soundfont has no drum bank we must report that
            # rather than silently playing a piano sample.
            pzones = self.presets.get((0, preset))
        if not pzones:
            return []
        pglob, pplay = self._split_zones(pzones, GEN_instrument)
        pgg = pglob.gens if pglob is not None else {}
        matched = [z for z in pplay if self._in_range(z.gens, key, vel, pgg)]
        if not matched and pplay:
            # nothing covers this key/velocity: the nearest zone, so the note still
            # plays a close instrument
            matched = [min(pplay, key=lambda z: self._key_distance(z.gens, key))]

        picks = []     # (preset zone, instrument global zone, instrument zone)
        for exact_vel in (True, False):      # second pass: fonts with velocity gaps
            for pz in matched:
                ii = self._as_ushort(pz.gens[GEN_instrument])
                if ii >= len(self.instruments):
                    continue
                iglob, iplay = self._split_zones(self.instruments[ii][1], GEN_sampleID)
                igg = iglob.gens if iglob is not None else {}
                hit = [iz for iz in iplay
                       if self._in_range(iz.gens, key, vel, igg, exact_vel)]
                if not exact_vel:
                    hit = hit[:1]
                picks.extend((pz, iglob, iz) for iz in hit)
            if picks:
                break
        if not picks and not exact_key:
            best = None
            for pz in matched:
                ii = self._as_ushort(pz.gens[GEN_instrument])
                if ii >= len(self.instruments):
                    continue
                iglob, iplay = self._split_zones(self.instruments[ii][1], GEN_sampleID)
                for iz in iplay:
                    d = self._key_distance(iz.gens, key)
                    if best is None or d < best[0]:
                        best = (d, (pz, iglob, iz))
            if best is not None:
                picks = [best[1]]

        out = []
        for pz, iglob, iz in picks[:self.MAX_ZONES]:
            p = self._zone_params(key, vel, pglob, pz, iglob, iz)
            if p is not None:
                out.append(p)
        # A stereo sample whose other half is also in the list needs no partner
        # voice added for it. Where the font states a pan, that places each half.
        ids = set(p["sample_id"] for p in out)
        for p in out:
            if p["link_range"] is not None and p["link_id"] in ids:
                p["link_range"] = None
                if not p["has_pan"]:
                    p["pan"] = -1.0 if p["sample_type"] == 4 else 1.0
        return out

    def _zone_params(self, key, vel, pglob, pzone, iglob, izone):
        """The merged, interpreted generators of one instrument zone played
        through one preset zone."""
        pgg = pglob.gens if pglob is not None else {}
        igg = iglob.gens if iglob is not None else {}

        def igen(op):
            r = izone.gens.get(op)
            return igg.get(op) if r is None else r

        def pgen(op):
            # preset-level generators are OFFSETS added to the instrument's
            r = pzone.gens.get(op)
            if r is None:
                r = pgg.get(op)
            return self._as_short(r) if r is not None else 0

        def total(op, default):
            r = igen(op)
            return (self._as_short(r) if r is not None else default) + pgen(op)

        sample_id = self._as_ushort(izone.gens[GEN_sampleID])
        if sample_id >= len(self.samples):
            return None
        smp = self.samples[sample_id]
        if smp.sample_type & 0x8000:      # a ROM sample: not in the file at all
            return None

        # sample address offsets (coarse*32768 + fine)
        def addr_off(fine_op, coarse_op):
            v = 0
            r = igen(fine_op)
            if r is not None:
                v += self._as_short(r)
            r = igen(coarse_op)
            if r is not None:
                v += self._as_short(r) * 32768
            return v

        o_start = addr_off(GEN_startAddrsOffset, GEN_startAddrsCoarseOffset)
        o_end = addr_off(GEN_endAddrsOffset, GEN_endAddrsCoarseOffset)
        o_ls = addr_off(GEN_startloopAddrsOffset, GEN_startloopAddrsCoarseOffset)
        o_le = addr_off(GEN_endloopAddrsOffset, GEN_endloopAddrsCoarseOffset)

        # root key + tuning. Missing any of these — especially a preset coarseTune,
        # or a non-default scaleTuning — makes an instrument play a semitone or
        # more off. FluidR3 and other real soundfonts do use them all.
        root = smp.original_pitch
        r = igen(GEN_overridingRootKey)
        if r is not None:
            ov = self._as_short(r)
            if 0 <= ov <= 127:
                root = ov
        coarse = total(GEN_coarseTune, 0)
        fine = total(GEN_fineTune, 0)
        # cents of pitch change per semitone of key distance from the root (0 =
        # every key plays the sample at its root pitch: rare, but valid)
        scale_tuning = total(GEN_scaleTuning, 100)

        r = igen(GEN_sampleModes)
        loop_mode = self._as_ushort(r) & 3 if r is not None else 0   # 1 or 3 loop

        # volume envelope (timecents -> seconds)
        def seconds(op, key_op=None):
            tc = total(op, -12000)
            if key_op is not None:
                tc += (60 - key) * total(key_op, 0)
            if tc <= -12000:
                return 0.0
            return 2.0 ** (min(tc, 8000) / 1200.0)

        sustain = min(1.0, 10.0 ** (-total(GEN_sustainVolEnv, 0) / 200.0))
        if total(GEN_sustainVolEnv, 0) >= 1000:   # the spec's "full attenuation"
            sustain = 0.0
        pan = max(-1.0, min(1.0, total(GEN_pan, 0) / 500.0))

        # Modulators let velocity shape the sound the way the font's author
        # intended. Instrument-level ones replace the defaults; preset-level ones
        # add to the result.
        imods = _merge_modulators(iglob.mods if iglob is not None else None, izone.mods)
        pmods = list(pzone.mods or ())
        if pglob is not None and pglob.mods:
            own = set(_mod_key(m) for m in pmods)
            pmods += [m for m in pglob.mods if _mod_key(m) not in own]

        def mod(dest):
            return (_eval_modulators(imods, vel, key, dest)
                    + _eval_modulators(pmods, vel, key, dest))

        # attenuation in centibels -> linear gain. The font's own figure counts for
        # 0.4 of its face value: that is how the original EMU hardware behaved, so
        # fonts are balanced for it and every player (FluidSynth too) follows.
        # Taken literally, whole sections come out 20 dB too quiet.
        cb = (0.4 * total(GEN_initialAttenuation, 0)
              + mod(_MOD_DEST_ATTENUATION))
        atten = min(1.0, 10.0 ** (-cb / 200.0))

        # low-pass cutoff in absolute cents (8.176 Hz reference); 13500 is the
        # spec's "open". Clamped so a big modulator swing can't leave the range.
        fc_cents = max(1500, min(13500, total(GEN_initialFilterFc, 13500)
                                 + mod(_MOD_DEST_FILTER_FC)))
        filter_hz = 8.176 * (2.0 ** (fc_cents / 1200.0)) if fc_cents < 13500 else 0.0

        # SF2 marks a sample as left (4) or right (2); mono is 1. The linked
        # half's range lets the voice play a true stereo pair even when the font
        # lists only one of them for this key.
        stype = smp.sample_type
        link_range = None
        link_id = -1
        if stype in (2, 4) and 0 <= smp.sample_link < len(self.samples) \
                and smp.sample_link != sample_id:
            link_id = smp.sample_link
            other = self.samples[link_id]
            if other.sample_type in (2, 4) and other.sample_type != stype:
                link_range = (other.start + o_start, other.end + o_end,
                              other.startloop + o_ls, other.endloop + o_le)

        r = igen(GEN_exclusiveClass)
        return {
            "data_start": smp.start + o_start, "data_end": smp.end + o_end,
            "loop_start": smp.startloop + o_ls, "loop_end": smp.endloop + o_le,
            "loop_mode": loop_mode,
            "root": root, "coarse": coarse, "fine": fine,
            "scale_tuning": scale_tuning, "key": key,
            "sample_rate": smp.sample_rate, "pitch_correction": smp.pitch_correction,
            "delay": seconds(GEN_delayVolEnv),
            "attack": seconds(GEN_attackVolEnv),
            "hold": seconds(GEN_holdVolEnv, GEN_keynumToVolEnvHold),
            "decay": seconds(GEN_decayVolEnv, GEN_keynumToVolEnvDecay),
            # SF2 times the decay as if it fell the whole 100 dB; it stops early
            # on reaching the sustain level
            "decay_db": 100.0,
            "release": max(0.001, seconds(GEN_releaseVolEnv)),
            "sustain": sustain, "pan": pan, "atten": atten,
            "has_pan": igen(GEN_pan) is not None,
            "sample_id": sample_id, "link_id": link_id,
            "sample_type": stype, "link_range": link_range,
            "filter_hz": filter_hz,
            "filter_q_db": total(GEN_initialFilterQ, 0) / 10.0,
            "exclusive_class": self._as_ushort(r) if r is not None else 0,
        }


# ---------------------------------------------------------------------------
# Voice: plays one sample with pitch shifting + a volume envelope
# ---------------------------------------------------------------------------

# Above this one-pole coefficient the low-pass is inaudible (well under 1 dB at
# 10 kHz) yet would double the cost of the voice, so it is skipped.
_LP_OPEN = 0.9
# Below this level (about -68 dB) a fading voice is finished.
_ENV_FLOOR = 0.0004
# A note let go before it began still sounds this long (23 ms), however short the
# blocks are. Clicks and one-shots of looped samples get their level from it.
_TAP_FRAMES = 1024
# Per-sample fade of a voice that has to go NOW (stolen or choked): about 12 ms,
# fast enough to free its slot and slow enough not to click.
_CHOKE_MULT = 0.986


class _SFVoice(object):
    """One sample, pitch-shifted, looped and shaped by an envelope and an optional
    low-pass filter."""
    __slots__ = ("data", "pos", "ratio", "ratio_base", "data_end", "loop_start",
                 "loop_end", "loop_mode", "looping", "loop_len", "gainL", "gainR",
                 "atk", "hold_s", "dec", "sus", "rel",
                 "_env", "_stage", "_stage_pos", "_delay",
                 "_releasing", "_rel_pending", "_started", "_age",
                 "_atk_inc", "_dec_mult", "_rel_mult",
                 "done", "is_perc", "_choke_group", "_drum_key", "_stolen",
                 "_mates", "_lp_a", "_lp_z1", "_lp_on", "no_bend")

    def __init__(self, data, params, freq, velocity=100, master_gain=1.0,
                 release_scale=1.0):
        self.data = data
        self.data_end = max(0, min(params["data_end"], len(data)))
        self.loop_start = max(0, params["loop_start"])
        # The loop may legally end exactly where the sample does, never past it.
        self.loop_end = min(params["loop_end"], self.data_end)
        self.loop_len = self.loop_end - self.loop_start
        self.loop_mode = params["loop_mode"]
        self.looping = self.loop_mode in (1, 3) and self.loop_len > 1
        self.pos = float(max(0, params["data_start"]))

        # pitch ratio: how fast to step through the sample so it sounds at the
        # right pitch. The SF2 pitch model is:
        #   pitch(semitones) = root + (key-root)*scaleTuning/100
        #                      + coarse + (fine + pitch_correction)/100
        # We want to honour the caller's exact `freq` (so quarter tones are exact),
        # then apply only the soundfont's tuning ADJUSTMENTS on top: the coarse/
        # fine/pitch-correction offsets, plus any deviation of scaleTuning from the
        # normal 100 cents-per-key.
        scale = params.get("scale_tuning", 100)
        root_note = params["root"]
        key = params.get("key", root_note)
        offset_semis = (params["coarse"]
                        + (params["fine"] + params["pitch_correction"]) / 100.0)
        if scale != 100:
            offset_semis += (key - root_note) * (scale - 100) / 100.0
        adj = 2.0 ** (offset_semis / 12.0)
        sr_ratio = params["sample_rate"] / float(SAMPLE_RATE)
        root_freq = 440.0 * (2.0 ** ((root_note - 69) / 12.0))
        self.ratio = (freq / root_freq) * adj * sr_ratio
        # keep the un-bent ratio so the pitch wheel can set an absolute bend
        self.ratio_base = self.ratio

        # ---- gain & stereo placement ----
        # Loudness comes from the soundfont attenuation, which already includes the
        # velocity->attenuation modulator, so no second velocity curve is applied
        # here. The 0.75 leaves some room for polyphony.
        base_gain = 0.75 * params["atten"] * master_gain
        pan = params["pan"]
        stype = params.get("sample_type", 1)
        if stype in (2, 4) and params.get("link_range") is not None:
            # One half of a stereo sample: fully on its own side, with the note's
            # pan acting as a balance between the halves.
            if stype == 4:
                self.gainL = base_gain * min(1.0, 1.0 - pan)
                self.gainR = 0.0
            else:
                self.gainL = 0.0
                self.gainR = base_gain * min(1.0, 1.0 + pan)
        else:
            # equal-power law, so centre isn't louder than the sides
            ang = (pan + 1.0) * (math.pi / 4.0)
            self.gainL = base_gain * math.cos(ang)
            self.gainR = base_gain * math.sin(ang)
        self.is_perc = False  # set True for one-shot percussion voices
        self._choke_group = None  # exclusive class (hi-hat etc.)
        self._drum_key = None
        self._stolen = False
        self._mates = ()      # the other voices of the same note
        self.no_bend = False  # drone voices set this so the pitch wheel skips them

        # SF2 low-pass filter, as a gentle one-pole. The stored cutoff belongs to
        # the sample at its root pitch; played higher its spectrum moves up, so the
        # cutoff follows or a bright one-shot would be swallowed.
        self._lp_on = False
        self._lp_z1 = 0.0
        self._lp_a = 1.0
        fhz = params.get("filter_hz", 0.0)
        if fhz:
            fhz = max(200.0, fhz * max(1.0, self.ratio))
            self._lp_a = 1.0 - math.exp(-2.0 * math.pi * fhz / SAMPLE_RATE)
            self._lp_on = self._lp_a < _LP_OPEN

        # ---- volume envelope ----
        self._delay = int(params.get("delay", 0.0) * SAMPLE_RATE)
        self.atk = max(1, int(params["attack"] * SAMPLE_RATE))
        self.hold_s = max(0, int(params["hold"] * SAMPLE_RATE))
        self.dec = max(1, int(params["decay"] * SAMPLE_RATE))
        self.sus = max(0.0, min(1.0, params["sustain"]))
        # Release: never shorter than a musical minimum, so letting go of a key
        # fades the note instead of chopping it. `release_scale` lengthens short
        # releases, but does not stretch one the font already made long.
        rel = max(params["release"], MIN_RELEASE_SEC)
        rel = max(rel, min(rel * release_scale, 1.5)) if release_scale > 1.0 \
            else rel * release_scale
        self.rel = max(1, int(rel * SAMPLE_RATE))
        self._env = 0.0
        self._stage = 0  # 0 attack, 1 hold, 2 decay, 3 sustain
        self._stage_pos = 0
        self._releasing = False
        self._rel_pending = False
        self._started = False
        self._age = 0
        self._atk_inc = 1.0 / self.atk
        decay_db = params.get("decay_db")
        if decay_db:
            self._dec_mult = 10.0 ** (-decay_db / 20.0 / self.dec)
        else:             # SFZ: the decay time is the time to reach sustain
            self._dec_mult = (max(1e-4, self.sus)) ** (1.0 / self.dec)
        self._rel_mult = (1e-4) ** (1.0 / self.rel)
        self.done = False

    def set_bend(self, semitones):
        """Bend this voice by semitones (the pitch wheel), recomputed from the
        un-bent base so repeated sets don't drift."""
        self.ratio = self.ratio_base * (2.0 ** (semitones / 12.0))

    def loudness(self):
        """How much would be missed if this voice were dropped. A voice still in
        its attack counts at full level: it is the note just played."""
        e = self._env if (self._releasing or self._stage) else 1.0
        return e * (self.gainL + self.gainR)

    def begin_release(self):
        if self._releasing:
            return
        if not self._started:
            # Pressed and let go between two audio blocks: sound first, then
            # release, or a very short note would be silent.
            self._rel_pending = True
            return
        self._releasing = True
        if self.loop_mode == 3:     # loops only while held, then plays to the end
            self.looping = False

    def choke(self):
        """Cut the voice off quickly without a click (another drum of the same
        choke group was struck, or its slot is needed)."""
        if not self._started:
            self.done = True
        self._releasing = True
        self._rel_mult = min(self._rel_mult, _CHOKE_MULT)

    def render(self, outL, outR, n):
        """Mix n samples into outL/outR. The block is cut into runs in which the
        envelope follows a single rule and the sample needs no wrap, so the inner
        loops carry no branches."""
        if self.done:
            return n
        i = 0
        if self._delay > 0:
            i = min(n, self._delay)
            self._delay -= i
            if i >= n:
                return n
        self._started = True
        while i < n:
            env = self._env
            st = self._stage
            nxt = None         # (stage, exact level) reached at the end of the run
            mult = 1.0
            add = 0.0
            if self._releasing:
                mult = self._rel_mult
                if env <= _ENV_FLOOR:
                    self.done = True
                    return i
                k = int(math.log(_ENV_FLOOR / env) / math.log(mult)) + 1
            elif st == 0:
                add = self._atk_inc
                k = int(math.ceil((1.0 - env) / add - 1e-9))
                nxt = (1, 1.0)
            elif st == 1:
                k = self.hold_s - self._stage_pos
                nxt = (2, 1.0)
            elif st == 2:
                floor = max(self.sus, 1e-5)
                mult = self._dec_mult
                k = int(math.ceil(math.log(floor / env) / math.log(mult) - 1e-9)) \
                    if env > floor else 0
                nxt = (3, self.sus)
            else:
                if env <= 1e-5:      # decayed to nothing: a held key or not
                    self.done = True
                    return i
                k = n - i
            end = min(n, i + k)
            if end > i:
                got = self._run(outL, outR, i, end, env, mult, add)
                if st == 1 and not self._releasing:
                    self._stage_pos += end - i
                if self.done:
                    return got
            if nxt is not None and end - i >= k:
                self._stage, self._env = nxt
                self._stage_pos = 0
            i = end
        self._age += n
        if self._rel_pending and self._age >= _TAP_FRAMES:
            self._rel_pending = False
            self.begin_release()
        return n

    def _run(self, outL, outR, i, end, env, mult, add):
        """Render samples i..end-1 with env = env*mult + add per sample, wrapping
        at the loop. Sets self.done and returns early where the sample ends."""
        data = self.data
        pos = self.pos
        ratio = self.ratio
        looping = self.looping
        le = self.loop_end
        ls = self.loop_start
        loop_len = self.loop_len
        lim = le if looping else self.data_end
        gL = self.gainL / 32768.0
        gR = self.gainR / 32768.0
        lp = self._lp_on
        a = self._lp_a
        z = self._lp_z1
        flat = mult == 1.0 and add == 0.0
        while i < end:
            if pos >= lim:
                if not looping:
                    self.done = True
                    break
                # The modulo, not one subtraction: a high note can step further
                # than the length of a short loop.
                pos = ls + (pos - ls) % loop_len
            ip = int(pos)
            if ip + 1 >= lim:
                # The last sample: its neighbour is the first of the loop, or
                # silence at the end of a one-shot.
                s1 = data[ls] if looping else 0
                s = (data[ip] + (s1 - data[ip]) * (pos - ip)) * env
                if lp:
                    z += a * (s - z)
                    s = z
                outL[i] += s * gL
                outR[i] += s * gR
                env = env * mult + add
                pos += ratio
                i += 1
                continue
            # how many steps stay clear of that last sample
            stop = min(end, i + int((lim - 1 - pos) / ratio) + 1)
            if pos + ratio * (stop - i - 1) >= lim - 1 - 1e-6:
                stop -= 1
            if stop <= i:
                stop = i + 1
            if lp:
                for j in range(i, stop):
                    ip = int(pos)
                    s0 = data[ip]
                    z += a * ((s0 + (data[ip + 1] - s0) * (pos - ip)) * env - z)
                    outL[j] += z * gL
                    outR[j] += z * gR
                    pos += ratio
                    env = env * mult + add
            elif flat:
                gLe = gL * env
                gRe = gR * env
                for j in range(i, stop):
                    ip = int(pos)
                    s0 = data[ip]
                    s = s0 + (data[ip + 1] - s0) * (pos - ip)
                    outL[j] += s * gLe
                    outR[j] += s * gRe
                    pos += ratio
            else:
                for j in range(i, stop):
                    ip = int(pos)
                    s0 = data[ip]
                    s = (s0 + (data[ip + 1] - s0) * (pos - ip)) * env
                    outL[j] += s * gL
                    outR[j] += s * gR
                    pos += ratio
                    env = env * mult + add
            i = stop
        self.pos = pos
        self._env = env
        self._lp_z1 = z
        return i


# ---------------------------------------------------------------------------
# The engine: owns the soundfont, the voices, and the waveOut playback
# ---------------------------------------------------------------------------

# General MIDI program list (0-127), names for the UI.
GM_NAMES = [
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano",
    "Honky-tonk Piano", "Electric Piano 1", "Electric Piano 2", "Harpsichord",
    "Clavi", "Celesta", "Glockenspiel", "Music Box", "Vibraphone", "Marimba",
    "Xylophone", "Tubular Bells", "Dulcimer", "Drawbar Organ", "Percussive Organ",
    "Rock Organ", "Church Organ", "Reed Organ", "Accordion", "Harmonica",
    "Tango Accordion", "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)",
    "Electric Guitar (jazz)", "Electric Guitar (clean)", "Electric Guitar (muted)",
    "Overdriven Guitar", "Distortion Guitar", "Guitar harmonics", "Acoustic Bass",
    "Electric Bass (finger)", "Electric Bass (pick)", "Fretless Bass", "Slap Bass 1",
    "Slap Bass 2", "Synth Bass 1", "Synth Bass 2", "Violin", "Viola", "Cello",
    "Contrabass", "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp",
    "Timpani", "String Ensemble 1", "String Ensemble 2", "SynthStrings 1",
    "SynthStrings 2", "Choir Aahs", "Voice Oohs", "Synth Voice", "Orchestra Hit",
    "Trumpet", "Trombone", "Tuba", "Muted Trumpet", "French Horn", "Brass Section",
    "SynthBrass 1", "SynthBrass 2", "Soprano Sax", "Alto Sax", "Tenor Sax",
    "Baritone Sax", "Oboe", "English Horn", "Bassoon", "Clarinet", "Piccolo",
    "Flute", "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle",
    "Ocarina", "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)",
    "Lead 4 (chiff)", "Lead 5 (charang)", "Lead 6 (voice)", "Lead 7 (fifths)",
    "Lead 8 (bass + lead)", "Pad 1 (new age)", "Pad 2 (warm)", "Pad 3 (polysynth)",
    "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)", "Pad 7 (halo)",
    "Pad 8 (sweep)", "FX 1 (rain)", "FX 2 (soundtrack)", "FX 3 (crystal)",
    "FX 4 (atmosphere)", "FX 5 (brightness)", "FX 6 (goblins)", "FX 7 (echoes)",
    "FX 8 (sci-fi)", "Sitar", "Banjo", "Shamisen", "Koto", "Kalimba", "Bag pipe",
    "Fiddle", "Shanai", "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock",
    "Taiko Drum", "Melodic Tom", "Synth Drum", "Reverse Cymbal",
    "Guitar Fret Noise", "Breath Noise", "Seashore", "Bird Tweet",
    "Telephone Ring", "Helicopter", "Applause", "Gunshot",
]


def _freq_to_key(freq):
    """Nearest MIDI key to a frequency (used to pick the right sample zone)."""
    if freq <= 0:
        return 60
    k = int(round(69 + 12 * math.log(freq / 440.0, 2)))
    return max(0, min(127, k))




# ---------------------------------------------------------------------------
# Synthesised drum kit for the SoundFont engine, used when the loaded soundfont
# has no percussion bank (bank 128). Rather than play a pitched melodic sample
# for each drum (which sounds wrong and glitchy), we generate a real drum timbre
# procedurally: a tuned body plus a noise burst, shaped by a fast decay. Each
# entry is (frequency, partials, decay_seconds, noise_amount, amp).
# ---------------------------------------------------------------------------
_DRUM_SYNTH = {
    26: (8000.0, [1], 0.045, 1.0, 0.4),
    27: (9000.0, [1], 0.04, 1.0, 0.4),
    28: (5000.0, [1], 0.05, 1.0, 0.4),
    29: (3000.0, [1], 0.08, 0.9, 0.4),
    30: (2500.0, [1], 0.08, 0.9, 0.4),
    31: (1500.0, [1, 0.5], 0.05, 0.3, 0.5),
    32: (1400.0, [1, 0.5], 0.05, 0.3, 0.5),
    33: (1200.0, [1, 0.5], 0.05, 0.3, 0.5),
    34: (1000.0, [1, 0.5], 0.06, 0.3, 0.5),
    35: (60.0, [1, 0.5], 0.18, 0.15, 0.95),
    36: (70.0, [1, 0.5], 0.16, 0.12, 0.95),
    37: (400.0, [1, 0.7], 0.05, 0.4, 0.6),
    38: (190.0, [1, 0.6], 0.13, 0.85, 0.8),
    39: (1000.0, [1], 0.1, 0.95, 0.7),
    40: (210.0, [1, 0.6], 0.12, 0.9, 0.8),
    41: (90.0, [1, 0.4], 0.22, 0.2, 0.85),
    42: (8000.0, [1], 0.045, 1.0, 0.5),
    43: (110.0, [1, 0.4], 0.22, 0.2, 0.85),
    44: (8000.0, [1], 0.07, 1.0, 0.5),
    45: (140.0, [1, 0.4], 0.2, 0.2, 0.85),
    46: (9000.0, [1], 0.28, 1.0, 0.45),
    47: (170.0, [1, 0.4], 0.2, 0.2, 0.85),
    48: (200.0, [1, 0.4], 0.18, 0.2, 0.85),
    49: (6000.0, [1], 0.7, 1.0, 0.55),
    50: (240.0, [1, 0.4], 0.18, 0.2, 0.85),
    51: (7000.0, [1], 0.5, 1.0, 0.4),
    52: (5500.0, [1], 0.8, 1.0, 0.5),
    53: (1800.0, [1, 0.6, 0.4], 0.4, 0.5, 0.5),
    54: (1200.0, [1, 0.5], 0.15, 0.8, 0.5),
    55: (6000.0, [1], 0.6, 1.0, 0.5),
    56: (820.0, [1, 0.5], 0.1, 0.3, 0.6),
    57: (6500.0, [1], 0.7, 1.0, 0.55),
    58: (300.0, [1], 0.25, 0.7, 0.5),
    59: (7000.0, [1], 0.5, 1.0, 0.4),
    60: (520.0, [1, 0.5], 0.14, 0.25, 0.7),
    61: (380.0, [1, 0.5], 0.16, 0.25, 0.7),
    62: (430.0, [1, 0.5], 0.13, 0.3, 0.7),
    63: (330.0, [1, 0.5], 0.15, 0.3, 0.7),
    64: (260.0, [1, 0.5], 0.17, 0.3, 0.7),
    65: (380.0, [1, 0.5], 0.13, 0.3, 0.65),
    66: (300.0, [1, 0.5], 0.15, 0.3, 0.65),
    67: (900.0, [1, 0.6], 0.1, 0.2, 0.6),
    68: (760.0, [1, 0.6], 0.1, 0.2, 0.6),
    69: (6000.0, [1], 0.1, 1.0, 0.4),
    70: (7000.0, [1], 0.08, 1.0, 0.4),
    71: (2200.0, [1], 0.12, 0.9, 0.45),
    72: (2000.0, [1], 0.22, 0.9, 0.45),
    73: (1100.0, [1], 0.1, 0.7, 0.5),
    74: (900.0, [1], 0.14, 0.7, 0.5),
    75: (1500.0, [1, 0.5], 0.06, 0.2, 0.6),
    76: (820.0, [1, 0.5], 0.08, 0.2, 0.6),
    77: (700.0, [1, 0.5], 0.08, 0.2, 0.6),
    78: (1300.0, [1], 0.12, 0.8, 0.45),
    79: (1100.0, [1], 0.14, 0.8, 0.45),
    80: (2600.0, [1, 0.4], 0.3, 0.3, 0.4),
    81: (2600.0, [1, 0.4], 0.5, 0.3, 0.4),
    82: (7000.0, [1], 0.1, 1.0, 0.4),
    83: (2400.0, [1, 0.5], 0.3, 0.5, 0.45),
    84: (3000.0, [1, 0.5], 0.6, 0.4, 0.4),
    85: (1200.0, [1], 0.05, 0.3, 0.55),
    86: (80.0, [1, 0.4], 0.2, 0.2, 0.85),
    87: (100.0, [1, 0.4], 0.2, 0.2, 0.85),
    88: (3200.0, [1, 0.5], 0.3, 0.5, 0.4),
    89: (2800.0, [1, 0.5], 0.3, 0.5, 0.4),
    90: (7500.0, [1], 0.09, 1.0, 0.4),
    91: (7000.0, [1], 0.1, 1.0, 0.4),
    92: (900.0, [1, 0.4], 0.35, 0.85, 0.4),
    93: (820.0, [1, 0.4], 0.35, 0.85, 0.4),
}
_DRUM_SYNTH_DEFAULT = (250.0, [1], 0.12, 0.6, 0.6)

class _SynthDrumVoice(object):
    """A procedurally synthesised one-shot drum voice (tuned partials + noise),
    rendered directly without any sample. Mirrors the render interface of
    _SFVoice (render(outL,outR,n) accumulates, sets .done) so the engine's mix
    loop treats it identically. Used by the SoundFont engine's drum fallback."""
    __slots__ = ("_partials", "_phase", "_noise_amt", "_amp", "_decay_k",
                 "_env", "_n", "_done", "is_perc", "_choke_group", "_drum_key", "_releasing",
                 "_env_min", "_rng", "_delay", "_stolen", "_mates", "no_bend")

    def __init__(self, spec, velocity=100, master_gain=1.0):
        freq, partials, decay_s, noise, amp = spec
        # partials as (multiplier, amplitude) pairs relative to the base freq
        self._partials = []
        for i, a in enumerate(partials):
            if a > 0:
                # angular increment per sample for this partial
                inc = 2.0 * math.pi * (freq * (i + 1)) / SAMPLE_RATE
                self._partials.append([inc, 0.0, float(a)])
        self._noise_amt = float(noise)
        vel = max(1, min(127, velocity)) / 127.0
        self._amp = float(amp) * (0.3 + 0.7 * vel) * 0.9 * master_gain
        # exponential decay so that after decay_s the envelope is ~ -60 dB
        d = max(0.005, float(decay_s))
        self._decay_k = math.exp(-6.9078 / (d * SAMPLE_RATE))
        self._env = 1.0
        self._env_min = 1.0e-4
        self._n = 0
        self._done = False
        self.is_perc = True
        self._choke_group = None
        self._drum_key = None
        self._releasing = False
        self._delay = 0
        self._stolen = False
        self._mates = ()
        self.no_bend = False
        # tiny deterministic PRNG for the noise component (no import needed)
        self._rng = 0x2545F491 ^ (int(freq) * 2654435761 & 0xFFFFFFFF)

    @property
    def done(self):
        return self._done

    def choke(self):
        # speed the decay right up (a closed hi-hat cutting the open one, etc.)
        self._decay_k = min(self._decay_k, 0.985)

    def begin_release(self):
        # drums are one-shots; a note-off just lets them keep decaying
        self._releasing = True

    def set_bend(self, semitones):
        """Drums do not follow the pitch wheel."""

    def loudness(self):
        return self._env * self._amp * 2.0

    def _rand(self):
        # xorshift32 -> [-1, 1)
        x = self._rng & 0xFFFFFFFF
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self._rng = x
        return (x / 2147483648.0) - 1.0

    def render(self, outL, outR, n):
        env = self._env
        k = self._decay_k
        parts = self._partials
        namt = self._noise_amt
        amp = self._amp
        emin = self._env_min
        first = min(n, self._delay)
        self._delay -= first
        for i in range(first, n):
            if env <= emin:
                self._done = True
                break
            s = 0.0
            # tuned partials
            for p in parts:
                p[1] += p[0]
                s += p[2] * math.sin(p[1])
            if parts:
                s /= len(parts)
            # noise component
            if namt > 0.0:
                s = s * (1.0 - namt) + self._rand() * namt
            val = s * env * amp
            outL[i] += val
            outR[i] += val
            env *= k
        self._env = env
        if env <= emin:
            self._done = True
        return n


class SFEngine(object):
    def __init__(self, path_or_bytes, use_wasapi=False):
        self.available = False
        self.last_error = ""
        self._sf = None
        self._program = 0
        self._bank = 0
        self._voices = []
        self._lock = threading.Lock()
        self._stage = _out.OutputStage(0.9, period=1024)
        self._bend = 0.0
        self._external_render = None
        self._block_t = 0.0        # when the latest block was mixed
        # which output backend to use. WASAPI (via NVDA's nvwave.WavePlayer) can
        # offer lower latency on modern NVDA; the classic waveOut path is the
        # always-available fallback. We record what was requested and what we
        # actually got (nvwave may be unavailable on older NVDA / non-NVDA).
        self._want_wasapi = bool(use_wasapi)
        self._using_wasapi = False
        # a fixed gain applied to every voice, lifting the overall output to a
        # healthy level (soundfonts are mastered conservatively).
        self._voice_gain = 2.0
        # how much to lengthen note releases (1.0 = the soundfont's own release,
        # floored at the musical minimum; higher = longer, smoother tails).
        self._release_scale = 1.0
        self._zone_cache = {}
        # studio reverb (decorrelated stereo), off by default
        self._reverb_on = False
        self._reverb_mix = 0.25
        self._init_reverb()
        # audio output (waveOut) members
        self._winmm = None
        self._device = None
        self._thread = None
        self._stop = threading.Event()
        # adaptive output latency: how many buffers we keep in flight. Few for
        # live play (responsive), more when a file is playing or the render is
        # heavy (glitch-free). _heavy_until is a monotonic deadline: while it is
        # in the future we stay in the deep-queue mode, so a brief lull in a busy
        # file doesn't make us flip back and forth.
        self._queue_depth = QUEUE_LIVE
        self._heavy_until = 0.0
        self._file_mode = False    # set True by the MIDI player while it streams
        self._busy_until = 0.0     # live-play "CPU is loaded" deadline (monotonic)
        self._slow_blocks = 0      # consecutive blocks that rendered slowly
        self._nvwave = None        # NVDA's WavePlayer (WASAPI) when in use
        self._live_depth = _out.Depth(QUEUE_LIVE, QUEUE_LIVE_MOST)
        self._bus = None           # the way into the audio engine, see livesound.py
        self._quiet = 0            # passes without a voice while it plays
        # With no file at all the engine is just an audio output, for another
        # engine to play through (see set_external_render).
        if path_or_bytes is not None:
            try:
                self._sf = SoundFont(path_or_bytes)
                if not isinstance(path_or_bytes, (bytes, bytearray)):
                    self._sf.path = os.path.abspath(path_or_bytes)
            except Exception as e:
                self.last_error = "soundfont: " + repr(e)
                return
        if not _HAVE_CTYPES:
            self.last_error = "no audio (not Windows)"
            return
        try:
            self._bus = _live.board().bus(self, _live.FONT)
            self._open_audio()
            self.available = True
        except Exception as e:
            self.last_error = "audio: " + repr(e)
            # The audio engine plays instead, perhaps on the very device that it
            # keeps for itself; then our own way out is not needed.
            self.available = self._bus is not None and _live.board().live

    # ---- the audio engine plays instead (livesound.py) ----
    def live_state(self):
        return {"master": self._stage.master, "rv": int(self._reverb_on), "rvMix": self._reverb_mix}

    def live_banks(self):
        sf = self._sf
        if sf is None:
            return ()
        return ((sf.sample_data, (sf.path, sf.sample_offset) if sf.path else None),)

    def live_changed(self, on):
        # The audio thread looks for itself, see _resting. Without one, because the
        # device was taken when we started, try again now that the engine is gone.
        if not on and self.available and self._thread is None:
            try:
                self._open_audio()
            except Exception as e:
                self.last_error = "audio: " + repr(e)

    def live_adopt(self, groups):
        """The engine is gone: go on with the notes still held."""
        with self._lock:
            for g in groups:
                if self._bend and not g.no_bend:
                    g.set_bend(self._bend)
                self._voices.extend(g.voices)

    def _bus_live(self):
        bus = self._bus
        if bus is None:
            return False
        if not bus.live:
            bus.board.want()
        return bus.live

    def _resting(self):
        """True while the engine plays and everything begun here has died away."""
        if self._bus is None or not self._bus.live or self._voices:
            self._quiet = 0
            return False
        self._quiet += 1
        return self._quiet > 1500

    # ---- program / preset selection ----
    def set_program(self, gm_program, bank=0):
        self._program = max(0, min(127, int(gm_program)))
        self._bank = bank
        # Do NOT wipe the whole zone cache here. A multi-timbral performance
        # switches program on nearly every note (overlapping tracks with
        # different instruments); clearing the cache each time rebuilt every
        # zone note-by-note, spiking CPU and glitching the audio. Instead the
        # cache is keyed by (bank, program, key) so each instrument's zones are
        # found once and kept.
        pass

    def set_pan(self, pan):
        """Stereo position for subsequent notes (-1 left .. +1 right), added on
        top of each zone's own pan. Lets the host (mixer) place an instrument."""
        try:
            self._extra_pan = max(-1.0, min(1.0, float(pan)))
        except Exception:
            self._extra_pan = 0.0

    def program_name(self, gm_program):
        if 0 <= gm_program < len(GM_NAMES):
            return GM_NAMES[gm_program]
        return "Program %d" % gm_program

    def _zones_for(self, key, bank=None, program=None, vel=64, exact_key=False):
        """Every sample zone of a note, cached. The velocity is part of the key:
        loudness and brightness are worked out from it, so sharing an entry
        between velocities would flatten the player's dynamics."""
        b = self._bank if bank is None else bank
        p = self._program if program is None else program
        vel = max(1, min(127, int(vel)))
        cache_key = (b, p, key, vel)
        zones = self._zone_cache.get(cache_key)
        if zones is None:
            try:
                zones = self._sf.select_zones(b, p, key, vel, exact_key)
            except Exception:
                zones = []
            # bounded, so a long session can never grow it without limit
            if len(self._zone_cache) > 8192:
                self._zone_cache.clear()
            self._zone_cache[cache_key] = zones
        return zones

    def _zone_for(self, key, bank=None, program=None, vel=64):
        """The main zone of a note, or None."""
        zones = self._zones_for(key, bank, program, vel)
        return zones[0] if zones else None

    def _make_voices(self, zones, freq, vel, gain=1.0, pan=0.0, release_scale=1.0):
        """Build the voices of one note: a voice per zone, plus the other half of
        a stereo sample where the font names only one. Used live and offline, so a
        rendered file is the sound the player heard."""
        voices = []
        for params in zones:
            if gain != 1.0 or pan:
                params = dict(params)
                params["atten"] = params["atten"] * gain
                params["pan"] = max(-1.0, min(1.0, params["pan"] + pan))
            voices.append(_SFVoice(self._sf.sample_data, params, freq, vel,
                                   self._voice_gain, release_scale))
            link = params.get("link_range")
            if link is not None and params["sample_type"] in (2, 4):
                other = dict(params)
                (other["data_start"], other["data_end"],
                 other["loop_start"], other["loop_end"]) = link
                other["sample_type"] = 2 if params["sample_type"] == 4 else 4
                voices.append(_SFVoice(self._sf.sample_data, other, freq, vel,
                                       self._voice_gain, release_scale))
        group = tuple(voices)
        for v in voices:
            v._mates = group
        return group

    @staticmethod
    def _natural_freq(params):
        """The frequency at which a drum sample plays unstretched: each drum key is
        its own recording, not a pitch."""
        root = params["root"] + params["coarse"] \
            + (params["fine"] + params["pitch_correction"]) / 100.0
        return 440.0 * (2.0 ** ((root - 69) / 12.0))

    def _drum_voices(self, midi_key, velocity, pan=0.0):
        """The voices of one drum hit from the font's kit (empty when the kit has
        no such drum)."""
        voices = []
        for params in self._zones_for(int(midi_key), 128, 0, velocity, True):
            # scaleTuning moves a melodic zone with the key; here the pitch is
            # already the drum's own
            params = dict(params, scale_tuning=100)
            group = self._make_voices([params], self._natural_freq(params),
                                      velocity, pan=pan)
            cls = params.get("exclusive_class")
            for v in group:
                v._choke_group = ("class", cls) if cls else \
                    self._CHOKE_GROUPS.get(int(midi_key))
            voices.extend(group)
        group = tuple(voices)
        for v in voices:
            v._mates = group
        return group

    def _sync(self, voices):
        """While a file plays, start each voice at its own moment inside the next
        block. Without this every note waits for a block boundary and a fast
        passage limps by up to 23 ms. Live playing keeps the lowest latency."""
        if self._file_mode and self._block_t and not (self._bus is not None and self._bus.live):
            late = int((_now() - self._block_t) * SAMPLE_RATE)
            late = max(0, min(BLOCK - 1, late))
            for v in voices:
                v._delay += late

    # ---- notes ----
    def prewarm_program(self, program, key=60, bank=0):
        """Populate the zone cache for a program/key without making any sound, so
        the first real note of that instrument plays instantly and in sync with
        the others. Warms the three velocity buckets the cache uses."""
        if not self.available:
            return
        try:
            for vel in (30, 80, 120):
                self._zone_for(int(key), bank=bank, program=int(program), vel=vel)
            # also warm a couple of neighbouring keys so nearby first notes are hot
            for dk in (-5, 5):
                k = max(0, min(127, int(key) + dk))
                self._zone_for(k, bank=bank, program=int(program), vel=80)
        except Exception:
            pass

    def prewarm_drums(self):
        """Populate the zone cache for the common drum keys (bank 128) so the
        first hit of the rhythm track is instant and aligned."""
        if not self.available:
            return
        try:
            for k in (35, 36, 37, 38, 40, 42, 44, 46, 49, 51, 54, 57, 59):
                self._zones_for(k, 128, 0, 100, True)
        except Exception:
            pass

    def render_note_offline(self, buf, start_sample, dur_samples, freq,
                            velocity, pan, program, is_perc, midi_key,
                            out_sr=44100, bank=0):
        """Render a single note straight into an interleaved stereo float buffer
        (buf[2i]=L, buf[2i+1]=R), for offline file rendering. This does NOT touch
        the audio device or the live voice list — it builds one voice, runs it to
        its natural end (note held for dur_samples, then its release tail), and
        mixes it into buf starting at start_sample. Used by the MIDI->audio export
        so the rendered file matches this soundfont's sound. Returns False if the
        font has nothing for this note (no drum kit, say), so the caller can."""
        if self._sf is None:
            return False
        total_pairs = len(buf) // 2
        if start_sample >= total_pairs:
            return True
        vel = max(1, min(127, int(velocity or 100)))
        if is_perc:
            voices = self._drum_voices(midi_key, vel, pan)
        else:
            zones = self._zones_for(_freq_to_key(freq), bank or 0, program, vel)
            voices = self._make_voices(zones, freq, vel, _gm_balance(program), pan)
        if not voices:
            return False
        # Hold for exactly dur_samples, then release and ring out. Drums are
        # one-shots and are left to finish.
        limit = min(total_pairs - start_sample,
                    dur_samples + int((6.0 if is_perc else 4.0) * out_sr))
        for voice in voices:
            rendered = 0
            while rendered < limit and not voice.done:
                if not is_perc and rendered >= dur_samples:
                    voice.begin_release()
                n = min(1024, limit - rendered)
                if not is_perc and rendered < dur_samples:
                    n = min(n, dur_samples - rendered)
                L = [0.0] * n
                R = [0.0] * n
                voice.render(L, R, n)
                j = (start_sample + rendered) * 2
                for k in range(n):
                    buf[j] += L[k]
                    buf[j + 1] += R[k]
                    j += 2
                rendered += n
        return True

    def note_on(self, freq, velocity=None, program=None, bank=None, pan=None):
        """Start a note. Each voice is fully bound at creation to the program,
        bank and pan passed here (or the engine's current ones if omitted), so
        overlapping notes from different instruments never interfere — the engine
        is genuinely multi-timbral and polyphonic. Returns a handle (a tuple of
        voices) for note_off, or None."""
        if not self.available:
            return None
        key = _freq_to_key(freq)
        vel = velocity if velocity is not None else 100
        zones = self._zones_for(key, bank, program, vel)
        if not zones:
            return None
        # Gently balance this instrument's overall level by its GM program, so a
        # flat font (where every preset has the same attenuation) still plays a
        # flute softer than a trumpet. Applied on top of the font's own level.
        eff_prog = program if program is not None else self._program
        eff_bank = bank if bank is not None else self._bank
        bal = _gm_balance(eff_prog) if eff_bank != 128 else 1.0
        voice_pan = pan if pan is not None else getattr(self, "_extra_pan", 0.0)
        try:
            voices = self._make_voices(zones, freq, vel, bal, voice_pan,
                                       self._release_scale)
        except Exception:
            return None
        if self._bus_live():
            there = self._bus.samples(voices, bend=self._bend, timed=self._file_mode)
            if there is not None:
                return (there,)
        self._sync(voices)
        with self._lock:
            if self._bend:       # a note struck while the wheel is held
                for v in voices:
                    v.set_bend(self._bend)
            self._make_room(len(voices))
            self._voices.extend(voices)
        # return the group as the handle so note_off releases every part of it
        return voices

    def _make_room(self, incoming):
        """Free enough of the polyphony for `incoming` voices (lock held). Goes
        for voices already in their release tail, then percussion one-shots, then
        the quietest note. The drone (any no_bend voice) is NEVER a victim: being
        quiet and sustained it would always be first, and a fast passage would
        make it flutter. Victims fade in a few milliseconds instead of being cut,
        which would click, and take the rest of their own note with them."""
        live = [v for v in self._voices if not v._stolen]
        need = len(live) + incoming - MAX_VOICES
        if need <= 0:
            return
        victims = [v for v in live if not v.no_bend]
        victims.sort(key=lambda v: (0 if v._releasing else (1 if v.is_perc else 2),
                                    v.loudness()))
        for v in victims:
            if need <= 0:
                break
            for m in (v._mates or (v,)):
                if not m._stolen:
                    m._stolen = True
                    m.choke()
                    need -= 1

    def note_off(self, handle):
        if handle is None:
            return
        with self._lock:
            try:
                if isinstance(handle, tuple):
                    for v in handle:
                        v.begin_release()
                else:
                    handle.begin_release()
            except Exception:
                pass

    def stop_all(self):
        if self._bus is not None:
            self._bus.stop()
        # a few milliseconds of fade: silence all the same, without the click
        with self._lock:
            for v in self._voices:
                v._stolen = True
                v.choke()
        # flush the WASAPI device so a panic/stop silences promptly rather than
        # waiting for already-queued audio to drain
        if self._nvwave is not None:
            try:
                self._nvwave.stop()
            except Exception:
                pass

    def set_master(self, level):
        """Set the overall output level (0..1), applied at mix time to every block
        that goes to the speakers. Read fresh each block, so a change takes effect
        immediately on whatever is sounding, held notes included."""
        try:
            self._stage.master = max(0.05, min(1.0, float(level)))
        except Exception:
            pass
        if self._bus is not None:
            self._bus.push()

    def set_master_rack(self, rack):
        """Run an fx.Rack on everything this engine plays (None = no effects).
        Returns True: this engine can do it."""
        self._stage.set_rack(rack)
        if self._bus is not None:
            self._bus.set_rack(rack)
        return True

    def set_release_scale(self, scale):
        """Lengthen (or shorten) how long notes take to fade after release.
        1.0 keeps the soundfont's own release (floored to a musical minimum);
        a larger value gives a longer, smoother tail."""
        try:
            self._release_scale = max(0.25, min(8.0, float(scale)))
        except Exception:
            pass

    def set_pitch_bend(self, semitones):
        """Bend all sounding voices by semitones — the pitch wheel. Voices flagged
        no_bend (the drone/ison) are left alone, so bending a played note doesn't
        drag the drone with it."""
        if self._bus is not None:
            self._bus.bend(semitones)
        with self._lock:
            self._bend = float(semitones)    # also for notes struck from now on
            for v in self._voices:
                if getattr(v, "no_bend", False):
                    continue
                try:
                    v.set_bend(semitones)
                except Exception:
                    pass

    def set_handle_no_bend(self, handle):
        """Mark the voices behind a note handle so the pitch wheel won't bend them
        (used for the drone)."""
        if not handle:
            return
        try:
            voices = handle if isinstance(handle, (tuple, list)) else (handle,)
            for v in voices:
                try:
                    v.no_bend = True
                    v.set_bend(0.0)     # in case it began with the wheel held
                except Exception:
                    pass
        except Exception:
            pass

    def set_reverb(self, on, amount=None):
        self._reverb_on = bool(on)
        if amount is not None:
            try:
                self._reverb_mix = max(0.0, min(0.9, float(amount)))
            except Exception:
                pass
        if self._bus is not None:
            self._bus.push()

    # Percussion "choke" groups (GM exclusive classes): when a key in a group is
    # struck, any still-ringing voice from the SAME group is cut off, exactly as
    # on a real kit. The clearest case is the hi-hat — a closed or pedal hit
    # silences the open hi-hat — but the same is true for muted/open triangle,
    # cuica and short/long whistle and guiro. Each inner tuple is one group.
    _CHOKE_GROUPS = {
        42: 0, 44: 0, 46: 0,          # closed / pedal / open hi-hat
        80: 1, 81: 1,                 # mute / open triangle
        78: 2, 79: 2,                 # mute / open cuica
        71: 3, 72: 3,                 # short / long whistle
        73: 4, 74: 4,                 # short / long guiro
        86: 5, 87: 5,                 # mute / open surdo
    }

    def _choke(self, midi_key):
        """Cut off any ringing percussion voice in the same choke group as this
        key (e.g. a closed hi-hat silences the open hi-hat)."""
        self._choke_group_now(self._CHOKE_GROUPS.get(int(midi_key)))

    def _choke_group_now(self, grp):
        if grp is None:
            return
        with self._lock:
            for v in self._voices:
                if v.is_perc and v._choke_group == grp:
                    v.choke()

    def has_drum_kit(self):
        """True if the loaded soundfont has a percussion bank (bank 128) with at
        least one playable drum zone. Real General MIDI soundfonts (FluidR3,
        GeneralUser, MuseScore, etc.) all do; our small bundled font does not, so
        it uses the synthesised kit instead. Checked by actually resolving a few
        of the most common drum keys so we don't just trust a bank being listed."""
        if not self.available or self._sf is None:
            return False
        try:
            # the standard kit is bank 128 preset 0; some fonts also expose kits at
            # other presets, but bank 128 is the GM percussion bank. Probe several
            # common keys — kick, snare, hats, cymbal — and accept if ANY resolves.
            for k in (36, 38, 42, 46, 49, 35, 40, 51):
                try:
                    if self._sf.select_zone(128, 0, k, vel=100, exact_key=True) is not None:
                        return True
                except Exception:
                    pass
        except Exception:
            return False
        return False

    def play_drum(self, midi_key, velocity=100):
        """Play a General MIDI percussion sound by its MIDI key (35=kick,
        38=snare, 42=closed hi-hat, and so on), the way a real MIDI player does.
        Looks the key up in the soundfont's drum kit (bank 128, preset 0) and
        plays the matching sample AT ITS NATURAL PITCH — each drum is a distinct
        recorded sound, so the kick, snare, hi-hat and cymbals are all different.
        Returns the voice, or None if the soundfont has no drum bank (the caller
        then falls back to a synthesised drum)."""
        if not self.available:
            return None
        vel = max(1, min(127, int(velocity)))
        try:
            voices = self._drum_voices(midi_key, vel)
        except Exception:
            voices = ()
        if not voices:          # this kit has no such drum
            return None
        if self._bus_live():
            there = self._bus.samples(voices, perc=True, drum_key=int(midi_key),
                                      timed=self._file_mode)
            if there is not None:
                return there
        for grp in set(v._choke_group for v in voices):
            self._choke_group_now(grp)
        self._sync(voices)
        self._add_perc_voice(voices, drum_key=int(midi_key))
        return voices[0]

    def _add_perc_voice(self, voices, drum_key=None):
        """Insert the voices of one percussion hit. Percussion has its own budget
        (MAX_PERC_VOICES) so a busy drum track can never starve the melodic
        instruments: when the drum budget is full we steal the oldest/quietest
        DRUM voice, and we only touch melodic voices if the overall ceiling is
        hit. This is what keeps the piano from overloading under a dense beat.

        drum_key, when given, is the GM percussion key. Rapid repeats of the SAME
        key (buzz rolls, fast shakers) must not each spawn a full new voice that
        rings on top of the last — that piles up dozens of overlapping copies,
        which sounds like a glitchy machine-gun and loads the CPU. Instead, when a
        key retriggers while its previous voice is still near full level, we
        quickly fade that previous voice so at most a couple of copies overlap.
        The result is a smooth continuous roll rather than a stack of clicks."""
        for v in voices:
            v.is_perc = True
            v._drum_key = drum_key
        with self._lock:
            # fast-fade still-loud hits of the SAME drum key, so a rapid roll
            # replaces rather than stacks (the newest one stays)
            perc = [x for x in self._voices if x.is_perc and not x._stolen]
            if drum_key is not None:
                hits = []
                for x in perc:
                    if x._drum_key == drum_key and x._mates not in hits:
                        hits.append(x._mates)
                for hit in hits[:-1]:
                    for x in hit:
                        x._stolen = True
                        x.choke()
                perc = [x for x in perc if not x._stolen]
            # the percussion budget: the quietest drums make way
            over = len(perc) + len(voices) - MAX_PERC_VOICES
            perc.sort(key=lambda x: x.loudness())
            for x in perc:
                if over <= 0:
                    break
                for m in x._mates or (x,):
                    if not m._stolen:
                        m._stolen = True
                        m.choke()
                        over -= 1
            self._make_room(len(voices))
            self._voices.extend(voices)

    def play_perc(self, freq, gm_program, velocity=100):
        """Play a one-shot auxiliary tone using a SPECIFIC GM melodic program
        (used by the metronome and the rhythm click so they have their own sound
        without disturbing the selected instrument). For real drum kit sounds use
        play_drum instead. Fire and forget; the note decays on its own."""
        if not self.available:
            return None
        zones = self._zones_for(_freq_to_key(freq), 0, gm_program, velocity)
        if not zones:
            return None
        try:
            voices = self._make_voices(zones, freq, velocity)
        except Exception:
            return None
        # Nobody will release it, and a looped sample would never end by itself.
        for v in voices:
            if v.looping:
                v.rel = int(0.35 * SAMPLE_RATE)
                v._rel_mult = (1e-4) ** (1.0 / v.rel)
                v._rel_pending = True
        if self._bus_live():
            there = self._bus.samples(voices, perc=True, timed=self._file_mode)
            if there is not None:
                return there
        self._sync(voices)
        self._add_perc_voice(voices)
        return voices[0]

    def synth_drum(self, midi_key, velocity=100):
        """Play a PROPERLY SYNTHESISED drum sound (noise + tuned body) for a GM
        percussion key, used when the soundfont has no drum bank. This produces a
        real drum timbre — kick, snare, hi-hat, cymbal, tom — instead of a pitched
        melodic sample, so rhythm tracks sound like drums and don't glitch. Fire
        and forget."""
        if not self.available:
            return None
        # choke same-group percussion (hi-hat etc.) just like the sampled path
        self._choke(midi_key)
        spec = _DRUM_SYNTH.get(int(midi_key), _DRUM_SYNTH_DEFAULT)
        try:
            v = _SynthDrumVoice(spec, velocity, self._voice_gain)
            v._choke_group = self._CHOKE_GROUPS.get(int(midi_key))
        except Exception:
            return None
        v._mates = (v,)
        if self._bus_live():
            there = self._bus.drum(v, midi_key, v._choke_group, timed=self._file_mode)
            if there is not None:
                return there
        self._sync((v,))
        self._add_perc_voice((v,), drum_key=int(midi_key))
        return v

    # ---- audio output ----
    def _open_audio(self):
        # Prefer NVDA's WavePlayer (WASAPI on modern NVDA) when asked for; it can
        # lower latency and follows NVDA's chosen output device. If it isn't
        # available (older NVDA, or running outside NVDA), fall back cleanly to
        # the classic waveOut path so the engine always works.
        if self._want_wasapi and self._open_audio_nvwave():
            self._using_wasapi = True
            return
        self._open_audio_waveout()

    def _open_audio_nvwave(self):
        """Open output through NVDA's nvwave.WavePlayer, which uses WASAPI on
        NVDA 2024.4 and newer. Returns True on success, False to fall back."""
        try:
            import nvwave
        except Exception:
            return False
        try:
            # 16-bit stereo PCM at our sample rate, matching what _mix() produces.
            # No outputDevice: current NVDA hands it straight to native code,
            # which expects text, and None there is not "the default device".
            self._nvwave = nvwave.WavePlayer(CHANNELS, SAMPLE_RATE, BITS)
            self._thread = threading.Thread(target=self._run_nvwave)
            self._thread.daemon = True
            self._thread.start()
            return True
        except Exception as e:
            self.last_error = "nvwave: " + repr(e)
            self._nvwave = None
            return False

    def _run_nvwave(self):
        """Feed rendered blocks to NVDA's WavePlayer. WavePlayer.feed() blocks
        until the data is accepted, which paces us, so this loop stays simple. The
        adaptive depth still applies: under live play we feed small amounts and
        stay responsive; feed() itself manages the device buffer."""
        _out.raise_thread_priority()
        mmcss_handle = self._begin_mmcss()
        block_seconds = float(BLOCK) / float(SAMPLE_RATE)
        wp = self._nvwave
        try:
            while not self._stop.is_set():
                if self._resting():
                    self._stop.wait(0.1)
                    continue
                t0 = _now()
                block = self._mix()
                render = _now() - t0
                if render > block_seconds * 0.6:
                    self._slow_blocks += 1
                    if self._slow_blocks >= 2:
                        self._heavy_until = _now() + 0.5
                else:
                    self._slow_blocks = 0
                try:
                    wp.feed(bytes(block))
                except Exception:
                    # device hiccup: don't die, just retry on the next block
                    self._stop.wait(block_seconds * 0.25)
        except Exception as e:
            self.last_error = repr(e)
        finally:
            self._end_mmcss(mmcss_handle)

    # ---- audio output via waveOut (stereo) ----
    def _open_audio_waveout(self):
        self._winmm = ctypes.WinDLL("winmm")
        _out.bind_winmm(self._winmm)
        self._device = _out.WaveOutDevice(self._winmm, SAMPLE_RATE, BLOCK, NUM_BUFFERS)
        self._device.open()
        try:
            self._winmm.timeBeginPeriod(1)
            self._timer_raised = True
        except Exception:
            self._timer_raised = False
        self._thread = threading.Thread(target=self._run)
        self._thread.daemon = True
        self._thread.start()

    def _init_reverb(self):
        """A decorrelated stereo reverb (Freeverb-style comb + allpass). Kept
        deliberately LIGHT — four combs and two allpasses per channel rather than
        the classic eight-plus-four — because this runs inside the real-time audio
        callback in pure Python, and a heavier network starves the voice rendering
        and makes the sound glitch (buffer underruns) when reverb is on. Four combs
        still give a smooth, wide tail; left and right use slightly different delay
        lengths so the space is stereo, not a flat doubled echo."""
        base_comb = [25.3, 28.9, 32.2, 35.3]   # 4 combs (was 8)
        spread_ms = 0.9
        ap_ms = [5.0, 1.7]                       # 2 allpasses (was 4)

        def combs(offset):
            bufs, idxs, fbs = [], [], []
            for ms in base_comb:
                ln = max(1, int(SAMPLE_RATE * (ms + offset) / 1000.0))
                bufs.append([0.0] * ln); idxs.append(0); fbs.append(0.0)
            return bufs, idxs, fbs

        def aps(offset):
            bufs, idxs = [], []
            for ms in ap_ms:
                ln = max(1, int(SAMPLE_RATE * (ms + offset) / 1000.0))
                bufs.append([0.0] * ln); idxs.append(0)
            return bufs, idxs

        self._Lc, self._Lci, self._Lfb = combs(0.0)
        self._Rc, self._Rci, self._Rfb = combs(spread_ms)
        self._La, self._Lai = aps(0.0)
        self._Ra, self._Rai = aps(spread_ms * 0.5)
        self._rv_fb = 0.84
        self._rv_damp = 0.25
        self._rv_ap = 0.5

    def set_external_render(self, fn):
        """Register a callback fn(L, R, n) that mixes extra voices (the SFZ
        engine) into each audio block, so it shares this output device."""
        self._external_render = fn
        if self._bus is not None:
            host = self._bus.board
            if fn is not None:
                host.set_host(self._bus)
            elif host._host is self._bus:
                host.set_host(None)

    def _mix(self):
        L = [0.0] * BLOCK
        R = [0.0] * BLOCK
        self._block_t = _now()
        with self._lock:
            alive = []
            for v in self._voices:
                try:
                    v.render(L, R, BLOCK)
                except Exception as e:
                    # one bad sample must not silence the whole engine
                    self.last_error = "voice: " + repr(e)
                    continue
                if not v.done:
                    alive.append(v)
            self._voices = alive
        # let another engine (the SFZ multisampler) mix its voices into the same
        # block, so it shares this audio device instead of opening a second one.
        ext = self._external_render
        if ext is not None:
            try:
                ext(L, R, BLOCK)
            except Exception:
                pass
        if self._reverb_on:
            wet = self._reverb_mix
            dry = 1.0 - wet * 0.5
            feedback = self._rv_fb
            damp = self._rv_damp
            one_damp = 1.0 - damp
            apg = self._rv_ap
            Lc, Lci, Lfb = self._Lc, self._Lci, self._Lfb
            Rc, Rci, Rfb = self._Rc, self._Rci, self._Rfb
            La, Lai = self._La, self._Lai
            Ra, Rai = self._Ra, self._Rai
            ncomb = len(Lc)
            inv_nc = 1.0 / ncomb
            nap = len(La)
            # process the whole block with the reverb inlined (no per-sample method
            # call): combs in parallel, then allpasses in series, per channel.
            for i in range(BLOCK):
                # ---- left channel ----
                xl = L[i]
                out = 0.0
                for c in range(ncomb):
                    b = Lc[c]; idx = Lci[c]
                    y = b[idx]
                    fv = y * one_damp + Lfb[c] * damp
                    Lfb[c] = fv
                    b[idx] = xl + fv * feedback
                    idx += 1
                    if idx >= len(b):
                        idx = 0
                    Lci[c] = idx
                    out += y
                out *= inv_nc
                for a in range(nap):
                    b = La[a]; idx = Lai[a]
                    bo = b[idx]
                    b[idx] = out + bo * apg
                    out = bo - out * apg
                    idx += 1
                    if idx >= len(b):
                        idx = 0
                    Lai[a] = idx
                L[i] = xl * dry + out * wet
                # ---- right channel ----
                xr = R[i]
                out = 0.0
                for c in range(ncomb):
                    b = Rc[c]; idx = Rci[c]
                    y = b[idx]
                    fv = y * one_damp + Rfb[c] * damp
                    Rfb[c] = fv
                    b[idx] = xr + fv * feedback
                    idx += 1
                    if idx >= len(b):
                        idx = 0
                    Rci[c] = idx
                    out += y
                out *= inv_nc
                for a in range(nap):
                    b = Ra[a]; idx = Rai[a]
                    bo = b[idx]
                    b[idx] = out + bo * apg
                    out = bo - out * apg
                    idx += 1
                    if idx >= len(b):
                        idx = 0
                    Rai[a] = idx
                R[i] = xr * dry + out * wet
        return self._stage.finish(L, R)

    def _target_queue(self):
        """How many buffers to keep in flight right now.

        Three tiers. While a FILE is streaming (many overlapping tracks) we use the
        deep, glitch-proof queue — a few tens of ms of extra buffering is inaudible
        there but underruns would not be. For live keyboard play we use a short,
        low-latency queue so notes sound the instant they're pressed — BUT if the
        CPU is loaded and blocks start rendering slowly (detected in the audio
        loop), live play steps up to a medium queue so it stops glitching while
        staying responsive. The medium state is time-limited and falls back to the
        short queue automatically once the machine is idle again."""
        if self._file_mode or _now() < self._heavy_until:
            return QUEUE_HEAVY
        if _now() < self._busy_until:
            return QUEUE_BUSY
        if self._device is None:
            return QUEUE_LIVE
        return self._live_depth.look(self._device)

    def set_file_mode(self, on):
        """The MIDI/file player calls this while it streams a loaded file, so the
        engine uses the deep, glitch-proof queue for files and the short,
        low-latency queue for live keyboard play."""
        self._file_mode = bool(on)
        if on:
            self._heavy_until = _now() + 0.5
        else:
            # returning to live play: drop back to low latency immediately rather
            # than lingering in the deep queue.
            self._heavy_until = 0.0
            self._slow_blocks = 0

    def _run(self):
        _out.raise_thread_priority()
        # Register with the Multimedia Class Scheduler Service as pro-audio work.
        # This is what real audio applications use so Windows keeps scheduling the
        # thread even when other programs are hammering the CPU — the single most
        # effective thing for "don't glitch when the machine is busy". Harmless if
        # unavailable; we undo it when the loop exits.
        mmcss_handle = self._begin_mmcss()
        block_seconds = float(BLOCK) / float(SAMPLE_RATE)
        # poll often relative to a block so the queue is topped up long before it
        # can drain. A small fixed wait keeps latency low without busy-spinning;
        # at ~23 ms/block, waking every ~2 ms means we refill many times per block.
        poll = min(0.002, block_seconds * 0.1)
        dev = self._device
        try:
            while not self._stop.is_set():
                if self._resting():
                    dev.rest()
                    self._stop.wait(0.1)
                    continue
                depth = self._target_queue()
                # Refill every free buffer up to the target depth in one pass, so
                # after any thread stall we immediately restore the full cushion
                # rather than one buffer at a time.
                while dev.ready() and not self._stop.is_set():
                    free = dev.free()
                    if not free or NUM_BUFFERS - len(free) >= depth:
                        break
                    t0 = _now()
                    block = self._mix()
                    render = _now() - t0
                    # The deep-queue "we're under load" trip only matters while a
                    # file is streaming. During live play we never deepen the
                    # queue (latency matters more), so don't let a transient render
                    # spike there push us into high-latency mode.
                    if self._file_mode:
                        if render > block_seconds * 0.6:
                            self._slow_blocks += 1
                            if self._slow_blocks >= 2:
                                self._heavy_until = _now() + 0.5
                        else:
                            self._slow_blocks = 0
                    else:
                        # live play: if a block renders slowly (CPU contention),
                        # step up to the medium queue for a short while so the next
                        # dropout is absorbed. Recovers to low latency when idle.
                        if render > block_seconds * 0.5:
                            self._busy_until = _now() + 1.0
                    if not dev.write(free[0], block):
                        break
                # wait briefly before checking again; short enough that the queue
                # never empties between wake-ups.
                self._stop.wait(poll)
        except Exception as e:
            self.last_error = repr(e)
        finally:
            self._end_mmcss(mmcss_handle)

    def _begin_mmcss(self):
        """Join the 'Pro Audio' MMCSS task so Windows guarantees this thread gets
        scheduled promptly even under heavy system load. Returns an opaque handle
        (or None). Safe everywhere: any failure just means we fall back to ordinary
        thread priority."""
        try:
            avrt = ctypes.WinDLL("avrt")
            avrt.AvSetMmThreadCharacteristicsW.argtypes = [
                wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
            task_index = wintypes.DWORD(0)
            avrt.AvSetMmThreadCharacteristicsW.restype = wintypes.HANDLE
            h = avrt.AvSetMmThreadCharacteristicsW("Pro Audio",
                                                   ctypes.byref(task_index))
            if h and h != 0:
                return h
        except Exception:
            pass
        return None

    def _end_mmcss(self, handle):
        if not handle:
            return
        try:
            avrt = ctypes.WinDLL("avrt")
            avrt.AvRevertMmThreadCharacteristics.argtypes = [wintypes.HANDLE]
            avrt.AvRevertMmThreadCharacteristics(handle)
        except Exception:
            pass

    def forget_render_caches(self):
        """Clear the zone-lookup caches. These only hold small parameter dicts (not
        audio), but an offline render can add many entries for programs/keys that
        live playing never uses; clearing them afterwards keeps the caches small so
        live playback's lookups stay fast and predictable. Safe to call any time —
        the caches simply rebuild on demand."""
        try:
            self._zone_cache.clear()
        except Exception:
            self._zone_cache = {}

    def close(self):
        self._stop.set()
        self.available = False
        if self._bus is not None:
            self._bus.close()
        if self._thread:
            try:
                self._thread.join(timeout=1.0)
            except Exception:
                pass
        # shut down the WASAPI (nvwave) player if we were using one
        if self._nvwave is not None:
            try:
                self._nvwave.stop()
            except Exception:
                pass
            try:
                self._nvwave.close()
            except Exception:
                pass
            self._nvwave = None
        # Only once the audio thread is done with it: closing under a thread that is
        # still writing would crash. (It normally ends within a few ms.)
        if self._device is not None and not (self._thread and self._thread.is_alive()):
            self._device.close()
            self._device = None
        # release the raised 1 ms timer exactly once (balanced begin/end)
        try:
            if getattr(self, "_timer_raised", False):
                self._winmm.timeEndPeriod(1)
                self._timer_raised = False
        except Exception:
            pass

