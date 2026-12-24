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

import struct
import math
import threading
import time
import array as _arraymod

try:
    import ctypes
    from ctypes import wintypes
    _HAVE_CTYPES = True
except Exception:
    _HAVE_CTYPES = False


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
# 1024 samples at 44.1 kHz is ~23 ms per block. Keeping ~4 in flight for live play
# is ~93 ms of cushion — small enough to feel responsive, large enough to ride out
# GIL pauses without underrunning. Heavy multi-track files queue more still.
BLOCK = 1024
NUM_BUFFERS = 24           # size of the pre-allocated buffer pool (was 12); a
                           # larger pool lets the queue grow deep enough to ride
                           # out long thread stalls when the CPU is busy with
                           # other programs, without reallocating anything.
QUEUE_LIVE = 5             # buffers in flight for live play (~116 ms). A touch
                           # deeper than the old 4: on a musical keyboard the few
                           # extra ms are imperceptible, but they give the thread
                           # more slack so a busy CPU doesn't cause a dropout.
QUEUE_BUSY = 10            # live play when the CPU is loaded (~232 ms). Entered
                           # automatically when blocks start rendering slowly, so
                           # live play stops glitching under load while staying
                           # reasonably responsive.
QUEUE_HEAVY = 16           # buffers kept in flight under heavy load (~372 ms) —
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
GEN_attackVolEnv = 34
GEN_holdVolEnv = 36
GEN_decayVolEnv = 37
GEN_sustainVolEnv = 38
GEN_releaseVolEnv = 40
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
    # MIDI note-on velocity to initial filter cutoff: amount -2400 cents,
    # source = velocity, concave, max->min, unipolar  (0x0502)
    (0x0502, _MOD_DEST_FILTER_FC, -2400, 0, 0),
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
            x = -(20.0 / 96.0) * math.log10(1.0 - x) if x < 1.0 else 1.0
            if x > 1.0:
                x = 1.0
    elif curve == 2:    # convex
        if x <= 0.0:
            x = 0.0
        elif x >= 1.0:
            x = 1.0
        else:
            x = 1.0 + (20.0 / 96.0) * math.log10(x) if x > 0.0 else 0.0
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


def _merge_modulators(*mod_lists):
    """Combine the default modulators with any zone modulators. A zone modulator
    with the same (src, dest, amt_src, transform) as a default REPLACES it (per
    the SF2 spec); others are appended."""
    merged = list(_DEFAULT_MODULATORS)
    for mods in mod_lists:
        if not mods:
            continue
        for m in mods:
            key = (m[0], m[1], m[3], m[4])
            replaced = False
            for i, em in enumerate(merged):
                if (em[0], em[1], em[3], em[4]) == key:
                    merged[i] = m
                    replaced = True
                    break
            if not replaced:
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

    def select_zone(self, bank, preset, key, vel=64, exact_key=False):
        """Resolve (bank,preset) + a MIDI key (and velocity) into a concrete
        sample + the merged generator set. Returns a dict of useful parameters or
        None. Velocity is honoured so velocity-layered soundfonts pick the right
        sample for soft vs loud notes.

        exact_key controls ONLY the last-resort nearest-key fallback. For melodic
        notes (exact_key=False) an out-of-range key snaps to the closest sample, so
        every instrument still sounds. For percussion (exact_key=True) it does NOT:
        a drum key is a distinct instrument, so if no zone's key range actually
        covers it, we return None (the caller skips it) instead of snapping to a
        neighbouring drum — which would play the WRONG drum sound. Crucially the
        normal key-range matching (first and second try below) still runs either
        way, so drum kits that use multi-key ranges keep working; only the
        arbitrary nearest-key guess is suppressed for drums.
        """
        pzones = self.presets.get((bank, preset))
        if pzones is None and bank != 128:
            # fall back to the same preset in bank 0 — but NEVER for bank 128,
            # the percussion bank: a drum kit has nothing to do with melodic
            # program 0, so if the soundfont has no drum bank we must report that
            # (None) rather than silently playing a piano sample.
            pzones = self.presets.get((0, preset))
        if not pzones:
            return None
        # find a preset zone whose key range covers `key` and that points to an
        # instrument; merge global preset gens if present.
        global_pgens = {}
        chosen_inst = None
        preset_gens = {}
        chosen_pzone = None       # the preset zone we picked (for its modulators)
        global_pzone = None       # the global preset zone (for its modulators)
        for z in pzones:
            if GEN_instrument not in z.gens:
                # a zone without an instrument is the global zone
                global_pgens = z.gens
                global_pzone = z
                continue
            if GEN_keyRange in z.gens:
                lo, hi = self._as_range(z.gens[GEN_keyRange])
                if not (lo <= key <= hi):
                    continue
            if GEN_velRange in z.gens:
                vlo, vhi = self._as_range(z.gens[GEN_velRange])
                if not (vlo <= vel <= vhi):
                    continue
            chosen_inst = self._as_ushort(z.gens[GEN_instrument])
            preset_gens = z.gens
            chosen_pzone = z
            break
        if chosen_inst is None:
            # no preset zone covers this key/vel: pick the instrument-bearing
            # zone whose key range is nearest, so the note still plays (a close
            # instrument) rather than grabbing an arbitrary first zone.
            best = None; best_dist = None
            for z in pzones:
                if GEN_instrument not in z.gens:
                    continue
                if GEN_keyRange in z.gens:
                    lo, hi = self._as_range(z.gens[GEN_keyRange])
                    dist = (lo - key) if key < lo else ((key - hi) if key > hi else 0)
                else:
                    dist = 0
                if best_dist is None or dist < best_dist:
                    best_dist = dist; best = z
            if best is not None:
                chosen_inst = self._as_ushort(best.gens[GEN_instrument])
                preset_gens = best.gens
                chosen_pzone = best
        if chosen_inst is None or chosen_inst >= len(self.instruments):
            return None
        _, izones = self.instruments[chosen_inst]
        global_igens = {}
        chosen = None
        # first try: a zone whose key AND velocity ranges both cover this note
        for z in izones:
            if GEN_sampleID not in z.gens:
                global_igens = z.gens
                continue
            if GEN_keyRange in z.gens:
                lo, hi = self._as_range(z.gens[GEN_keyRange])
                if not (lo <= key <= hi):
                    continue
            if GEN_velRange in z.gens:
                vlo, vhi = self._as_range(z.gens[GEN_velRange])
                if not (vlo <= vel <= vhi):
                    continue
            chosen = z
            break
        # second try: ignore velocity, match key only (some fonts have vel gaps)
        if chosen is None:
            for z in izones:
                if GEN_sampleID not in z.gens:
                    continue
                if GEN_keyRange in z.gens:
                    lo, hi = self._as_range(z.gens[GEN_keyRange])
                    if not (lo <= key <= hi):
                        continue
                chosen = z
                break
        # third try: the zone whose key range is NEAREST to this key, so an
        # out-of-range note still plays a sensible (close) sample instead of going
        # silent or grabbing an arbitrary first zone. This is what makes every
        # instrument sound on soundfonts whose ranges don't cover the whole file.
        # For percussion (exact_key) we DON'T do this: a drum key with no covering
        # zone must stay silent rather than snap to the wrong drum.
        if chosen is None and not exact_key:
            best = None
            best_dist = None
            for z in izones:
                if GEN_sampleID not in z.gens:
                    continue
                if GEN_keyRange in z.gens:
                    lo, hi = self._as_range(z.gens[GEN_keyRange])
                    if key < lo:
                        dist = lo - key
                    elif key > hi:
                        dist = key - hi
                    else:
                        dist = 0
                else:
                    dist = 0  # no range => covers everything
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best = z
            chosen = best
        if chosen is None:
            return None

        def igen(op, default=None):
            if op in chosen.gens:
                return chosen.gens[op]
            if op in global_igens:
                return global_igens[op]
            return default

        sample_id = self._as_ushort(chosen.gens[GEN_sampleID])
        if sample_id >= len(self.samples):
            return None
        smp = self.samples[sample_id]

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

        start = smp.start + addr_off(GEN_startAddrsOffset, GEN_startAddrsCoarseOffset)
        end = smp.end + addr_off(GEN_endAddrsOffset, GEN_endAddrsCoarseOffset)
        startloop = smp.startloop + addr_off(GEN_startloopAddrsOffset, GEN_startloopAddrsCoarseOffset)
        endloop = smp.endloop + addr_off(GEN_endloopAddrsOffset, GEN_endloopAddrsCoarseOffset)

        # root key + tuning. Per the SF2 spec, preset-level tuning generators are
        # ADDED to the instrument-level ones (they are offsets), while the
        # overriding root key is an absolute instrument-level value. Missing any of
        # these — especially a preset coarseTune, or a non-default scaleTuning —
        # makes an instrument play a semitone or more off. FluidR3 and other real
        # soundfonts do use these, so we read them all.
        root = smp.original_pitch
        r = igen(GEN_overridingRootKey)
        if r is not None:
            ov = self._as_short(r)
            if 0 <= ov <= 127:
                root = ov

        def _pgen(op):
            # preset-level generator value (added on top of instrument level)
            if op in preset_gens:
                return self._as_short(preset_gens[op])
            if op in global_pgens:
                return self._as_short(global_pgens[op])
            return 0

        coarse = 0
        r = igen(GEN_coarseTune)
        if r is not None:
            coarse = self._as_short(r)
        coarse += _pgen(GEN_coarseTune)   # preset offset (semitones)
        fine = 0
        r = igen(GEN_fineTune)
        if r is not None:
            fine = self._as_short(r)
        fine += _pgen(GEN_fineTune)        # preset offset (cents)

        # scale tuning: cents of pitch change per semitone of key distance from the
        # root. Default is 100 (normal chromatic tuning). Instrument and preset
        # values are summed per the spec; if the result is 0 the font wants every
        # key to play the sample at its root pitch (rare, but valid).
        scale_tuning = 100
        r = igen(GEN_scaleTuning)
        if r is not None:
            scale_tuning = self._as_short(r)
        ps = _pgen(GEN_scaleTuning)
        if ps:
            scale_tuning += ps

        # loop mode
        loop_mode = 0
        r = igen(GEN_sampleModes)
        if r is not None:
            loop_mode = self._as_ushort(r) & 3  # 1 or 3 => looping

        # volume envelope (timecents -> seconds); sustain in centibels
        def tc_to_sec(op, default_tc):
            r = igen(op)
            tc = self._as_short(r) if r is not None else default_tc
            if tc <= -32768:
                return 0.0
            return 2.0 ** (tc / 1200.0)

        attack = tc_to_sec(GEN_attackVolEnv, -12000)
        hold = tc_to_sec(GEN_holdVolEnv, -12000)
        decay = tc_to_sec(GEN_decayVolEnv, -12000)
        release = tc_to_sec(GEN_releaseVolEnv, -12000)
        r = igen(GEN_sustainVolEnv)
        sustain_cb = self._as_short(r) if r is not None else 0
        sustain = 10.0 ** (-sustain_cb / 200.0)  # centibels of attenuation
        if sustain > 1.0:
            sustain = 1.0

        # pan (-500..500 => -1..1)
        pan = 0.0
        r = igen(GEN_pan)
        if r is not None:
            pan = max(-1.0, min(1.0, self._as_short(r) / 500.0))

        # Build the effective modulator set for this note: the SF2 default
        # modulators, overlaid with any modulators the instrument and preset zones
        # define. This is what lets velocity actually shape the sound the way the
        # soundfont's author intended (e.g. FluidR3's velocity->filter, which is
        # why some of its bright instruments sounded muffled before — we were
        # ignoring it). Evaluated at this note's velocity and key.
        izone_mods = getattr(chosen, "mods", None)
        gizone_mods = None
        for z in izones:
            if GEN_keyRange not in z.gens and GEN_sampleID not in z.gens:
                gizone_mods = getattr(z, "mods", None)
                break
        gpzone_mods = getattr(global_pzone, "mods", None) if global_pzone is not None else None
        pzone_mods = getattr(chosen_pzone, "mods", None) if chosen_pzone is not None else None
        # order matters: defaults first, then global instrument, instrument zone,
        # global preset, preset zone — later ones override earlier same-target mods
        mods = _merge_modulators(gizone_mods, izone_mods, gpzone_mods, pzone_mods)

        # initial attenuation: SF2 stores centibels of ATTENUATION (positive =
        # quieter). The velocity->attenuation modulator is added here so soft notes
        # are quieter, as on real hardware. Convert the total to a linear gain.
        atten_cb = 0.0
        r = igen(GEN_initialAttenuation)
        if r is not None:
            cb = self._as_short(r)
            if cb > 0:
                atten_cb = float(cb)
        atten_cb += _eval_modulators(mods, vel, key, _MOD_DEST_ATTENUATION)
        if atten_cb < 0.0:
            atten_cb = 0.0
        atten = 10.0 ** (-atten_cb / 200.0)
        if atten > 1.0:
            atten = 1.0

        # SF2 low-pass filter: initialFilterFc is the cutoff in absolute cents
        # (8.176 Hz reference), initialFilterQ is resonance in centibels. The
        # velocity->filter modulator (default -2400 cents at zero velocity) is
        # added to the cutoff cents here, so louder notes open the filter and
        # softer notes close it — the core of a soundfont's expressive tone.
        fc_cents = 13500  # default: wide open (~20 kHz)
        r = igen(GEN_initialFilterFc)
        if r is not None:
            fc_cents = self._as_short(r)
        fc_cents += _eval_modulators(mods, vel, key, _MOD_DEST_FILTER_FC)
        # clamp to the valid SF2 range so a big modulator swing can't send the
        # cutoff to nonsense
        if fc_cents < 1500:
            fc_cents = 1500      # ~20 Hz floor
        elif fc_cents > 13500:
            fc_cents = 13500
        filter_hz = 0.0
        if fc_cents < 13500:
            filter_hz = 8.176 * (2.0 ** (fc_cents / 1200.0))
        filter_q_db = 0.0
        r = igen(GEN_initialFilterQ)
        if r is not None:
            filter_q_db = self._as_short(r) / 10.0  # centibels -> dB

        # Stereo sample handling: SF2 marks a sample as left (4) or right (2);
        # mono is 1. A stereo pair is two samples that should play to their own
        # channels. We expose the type and the linked sample's data range so the
        # voice can play a true stereo pair instead of collapsing to one side.
        stype = smp.sample_type
        link_range = None
        if stype in (2, 4) and getattr(smp, "sample_link", 0):
            li = smp.sample_link
            if 0 <= li < len(self.samples):
                lsmp = self.samples[li]
                link_range = (lsmp.start, lsmp.end, lsmp.startloop, lsmp.endloop)

        return {
            "data_start": start, "data_end": end,
            "loop_start": startloop, "loop_end": endloop,
            "loop_mode": loop_mode,
            "root": root, "coarse": coarse, "fine": fine,
            "scale_tuning": scale_tuning, "key": key,
            "sample_rate": smp.sample_rate, "pitch_correction": smp.pitch_correction,
            "attack": max(0.0, attack), "hold": max(0.0, hold),
            "decay": max(0.0, decay), "release": max(0.001, release),
            "sustain": sustain, "pan": pan, "atten": atten,
            "sample_type": stype, "link_range": link_range,
            "filter_hz": filter_hz, "filter_q_db": filter_q_db,
        }


# ---------------------------------------------------------------------------
# Voice: plays one sample with pitch shifting + a volume envelope
# ---------------------------------------------------------------------------

class _SFVoice(object):
    __slots__ = ("data", "pos", "ratio", "ratio_base", "data_end", "loop_start", "loop_end",
                 "looping", "loop_len", "gainL", "gainR",
                 "atk", "hold_s", "dec", "sus", "rel",
                 "_env", "_stage", "_stage_pos",
                 "_releasing", "_rel_env", "_atk_inc", "_dec_mult", "_rel_mult",
                 "done", "data2_off", "is_perc", "_choke_group", "_drum_key",
                 "_lp_a", "_lp_z1", "_lp_z2", "_lp_on", "no_bend")

    def __init__(self, data, params, freq, velocity=100, master_gain=1.0,
                 release_scale=1.0):
        self.data = data
        self.data_end = params["data_end"]
        self.loop_start = params["loop_start"]
        self.loop_end = params["loop_end"]
        self.loop_len = self.loop_end - self.loop_start
        self.looping = params["loop_mode"] in (1, 3) and self.loop_len > 1
        self.pos = float(params["data_start"])

        # pitch ratio: how fast to step through the sample so it sounds at the
        # right pitch. The SF2 pitch model is:
        #   pitch(semitones) = root + (key-root)*scaleTuning/100
        #                      + coarse + (fine + pitch_correction)/100
        # We want to honour the caller's exact `freq` (so quarter tones are exact),
        # then apply only the soundfont's tuning ADJUSTMENTS on top: the coarse/
        # fine/pitch-correction offsets, plus any deviation of scaleTuning from the
        # normal 100 cents-per-key. Most fonts use scaleTuning=100, so that term is
        # zero and `freq` is used directly; but when a font sets coarse/fine or a
        # non-standard scaleTuning (as some FluidR3 presets do), this keeps the
        # instrument in tune instead of a semitone off.
        scale = params.get("scale_tuning", 100)
        key = params.get("key", params["root"])
        root_note = params["root"]
        # semitone offset the soundfont asks for, beyond plain equal temperament
        offset_semis = (params["coarse"]
                        + (params["fine"] + params["pitch_correction"]) / 100.0)
        # scaleTuning deviation: (scale-100)/100 cents per semitone of key travel
        if scale != 100:
            offset_semis += (key - root_note) * (scale - 100) / 100.0
        adj = 2.0 ** (offset_semis / 12.0)
        sr_ratio = params["sample_rate"] / float(SAMPLE_RATE)
        # base pitch from the caller's frequency vs the sample's root frequency,
        # then the soundfont tuning adjustment, then the sample-rate correction.
        root_freq = 440.0 * (2.0 ** ((root_note - 69) / 12.0))
        if root_freq <= 0:
            root_freq = 440.0
        self.ratio = (freq / root_freq) * adj * sr_ratio
        # keep the un-bent ratio so the pitch wheel can set an absolute bend
        self.ratio_base = self.ratio

        # ---- gain & stereo placement ----
        # Loudness comes from the soundfont attenuation, which now already includes
        # the velocity->attenuation modulator (soft notes quieter, loud notes
        # louder) computed per the SF2 spec in select_zone. We therefore do NOT
        # apply a second hand-rolled velocity curve here — that would double the
        # velocity response and make soft notes far too quiet. A master gain lifts
        # the overall level; the 0.5-ish headroom leaves room for polyphony.
        base_gain = 0.75 * params["atten"] * master_gain

        stype = params.get("sample_type", 1)
        link_range = params.get("link_range")
        pan = params["pan"]
        if stype in (2, 4) and link_range is not None:
            # True stereo sample: this voice carries ONE side fully on its own
            # channel; the engine spawns the partner for the other side. Left
            # type = 4, right type = 2.
            if stype == 4:   # left sample -> left channel
                self.gainL = base_gain
                self.gainR = 0.0
            else:            # right sample -> right channel
                self.gainL = 0.0
                self.gainR = base_gain
        else:
            # Mono sample placed by the pan generator with an equal-power law so
            # centre isn't louder than the sides. pan -1=left .. +1=right.
            ang = (pan + 1.0) * (math.pi / 4.0)
            self.gainL = base_gain * math.cos(ang)
            self.gainR = base_gain * math.sin(ang)
        self.data2_off = 0  # (reserved) interleave offset, unused for mono pool
        self.is_perc = False  # set True for one-shot percussion voices
        self._choke_group = None  # GM exclusive class for hi-hat etc. choke
        self._drum_key = None
        self.no_bend = False  # drone voices set this so the pitch wheel skips them
        # SF2 low-pass filter (one-pole per channel). A simple exponential
        # smoothing whose coefficient comes from the cutoff frequency: this is
        # what rounds off the harsh high end of raw samples and gives the warm
        # tone a proper soundfont player produces. Skipped when the cutoff is open.
        self._lp_on = False
        self._lp_z1 = 0.0
        self._lp_z2 = 0.0
        self._lp_a = 1.0
        try:
            fhz = params.get("filter_hz", 0.0)
            # The stored cutoff is for the sample at its own root pitch. When the
            # sample is played higher (ratio > 1) its spectrum shifts up, so a
            # fixed cutoff would swallow the note and leave only a faint, muffled
            # sound (this is exactly what made bright one-shots like birdtweet
            # almost inaudible). Track the cutoff with the playback pitch so a
            # shifted-up sample keeps its brightness, and never filter below a
            # sensible floor.
            if fhz:
                r = self.ratio if self.ratio and self.ratio > 0 else 1.0
                if r > 1.0:
                    fhz *= r
                if fhz < 200.0:
                    fhz = 200.0
                if fhz < (SAMPLE_RATE * 0.48):
                    self._lp_a = 1.0 - math.exp(-2.0 * math.pi * fhz / SAMPLE_RATE)
                    if self._lp_a < 1.0:
                        self._lp_on = True
        except Exception:
            self._lp_on = False

        # ---- volume envelope ----
        self.atk = max(1, int(params["attack"] * SAMPLE_RATE))
        self.hold_s = max(0, int(params["hold"] * SAMPLE_RATE))
        self.dec = max(1, int(params["decay"] * SAMPLE_RATE))
        self.sus = max(0.0, min(1.0, params["sustain"]))
        # Release: never shorter than a musical minimum, so releasing a key
        # fades the note smoothly instead of chopping it off. Many soundfonts
        # store a very short release; we floor it. `release_scale` lets the host
        # lengthen the release (e.g. a longer, more natural tail when the user
        # has sustain on).
        rel_seconds = max(params["release"], MIN_RELEASE_SEC) * release_scale
        self.rel = max(1, int(rel_seconds * SAMPLE_RATE))
        self._env = 0.0
        self._stage = 0  # 0 attack, 1 hold, 2 decay, 3 sustain
        self._stage_pos = 0
        self._releasing = False
        self._rel_env = 0.0
        self._atk_inc = 1.0 / self.atk
        # decay glides toward the sustain level; release glides toward silence
        self._dec_mult = (max(1e-4, self.sus)) ** (1.0 / self.dec)
        self._rel_mult = (1e-4) ** (1.0 / self.rel)
        self.done = False

    def set_bend(self, semitones):
        """Bend this voice by semitones (the pitch wheel), recomputed from the
        un-bent base so repeated sets don't drift."""
        self.ratio = self.ratio_base * (2.0 ** (semitones / 12.0))

    def begin_release(self):
        if not self._releasing:
            self._releasing = True
            self._rel_env = self._env if self._env > 1e-4 else 1e-4

    def choke(self):
        """Cut the voice off quickly (used when another drum in the same choke
        group is struck, e.g. a closed hi-hat silencing the open one). A fast
        multiplicative fade instead of a hard stop, so there is no click."""
        self._releasing = True
        if self._rel_env <= 1e-4:
            self._rel_env = self._env if self._env > 1e-4 else 1e-4
        # a short choke fade (~5 ms): multiply the release envelope down fast
        self._rel_mult = min(self._rel_mult, 0.986)

    def _step_env(self):
        """Advance the volume envelope by one sample and return its current level
        (0..1). Mirrors the inline envelope in the main render paths, for use by
        the filtered path."""
        if self._releasing:
            self._rel_env *= self._rel_mult
            if self._rel_env <= 1e-4:
                self._rel_env = 0.0
            return self._rel_env
        st = self._stage
        env = self._env
        if st == 0:      # attack
            env += self._atk_inc
            if env >= 1.0:
                env = 1.0
                self._stage = 1
                self._stage_pos = 0
        elif st == 1:    # hold
            env = 1.0
            self._stage_pos += 1
            if self._stage_pos >= self.hold_s:
                self._stage = 2
        elif st == 2:    # decay
            env *= self._dec_mult
            if env <= self.sus:
                env = self.sus
                self._stage = 3
        else:            # sustain
            env = self.sus
        self._env = env
        return env

    def _render_filtered(self, outL, outR, n):
        """Render with the SF2 low-pass filter applied. A single-pole filter per
        output channel: y += a * (x - y). This is the general (correct) path;
        it steps the envelope each sample like the slow path, so it stays right
        for attack/decay/release, just with the extra filter multiply."""
        data = self.data
        pos = self.pos
        ratio = self.ratio
        dend = self.data_end
        ls = self.loop_start
        le = self.loop_end
        loop_len = self.loop_len
        looping = self.looping
        gL = self.gainL
        gR = self.gainR
        inv = 1.0 / 32768.0
        a = self._lp_a
        z1 = self._lp_z1  # filter memory, left
        z2 = self._lp_z2  # filter memory, right
        for i in range(n):
            # advance / loop the sample position
            ipos = int(pos)
            if looping:
                if pos >= le:
                    pos -= loop_len
                    ipos = int(pos)
                if ipos + 1 >= dend:
                    pos = float(ls); ipos = ls
            else:
                if ipos + 1 >= dend:
                    self.done = True
                    break
            s0 = data[ipos]
            # wrap the interpolation's next sample at the loop seam (see the note
            # in render()) so a held note doesn't click once per loop cycle.
            if looping and ipos + 1 >= le:
                s1 = data[ls]
            else:
                s1 = data[ipos + 1]
            s = s0 + (s1 - s0) * (pos - ipos)
            pos += ratio
            # step the amplitude envelope one sample
            env = self._step_env()
            if env <= 0.0 and self._releasing:
                self.done = True
                break
            base = s * env * inv
            # one-pole low-pass per channel
            z1 += a * (base * gL - z1)
            z2 += a * (base * gR - z2)
            outL[i] += z1
            outR[i] += z2
        self.pos = pos
        self._lp_z1 = z1
        self._lp_z2 = z2
        return n

    def render(self, outL, outR, n):
        # When an SF2 low-pass filter is active, use a dedicated path that applies
        # the one-pole filter per sample. Kept separate so the common unfiltered
        # case still uses the tight fast paths below with no added cost.
        if self._lp_on:
            return self._render_filtered(outL, outR, n)
        data = self.data
        pos = self.pos
        ratio = self.ratio
        dend = self.data_end
        ls = self.loop_start
        le = self.loop_end
        loop_len = self.loop_len
        looping = self.looping
        gL = self.gainL
        gR = self.gainR
        env = self._env
        inv = 1.0 / 32768.0
        releasing = self._releasing

        # ---- fast path: steady sustain (not releasing, envelope already at the
        # sustain level and staying there). This is the common case for a held
        # chord, and it lets us skip the whole per-sample envelope branch tree,
        # which is the single biggest cost in pure-Python mixing. We precompute
        # the constant gain and run a tight loop.
        if (not releasing) and self._stage == 3:
            gLe = gL * env * inv
            gRe = gR * env * inv
            if looping:
                for i in range(n):
                    if pos >= le:
                        pos -= loop_len
                    ipos = int(pos)
                    if ipos + 1 >= dend:
                        pos = float(ls)
                        ipos = ls
                    s0 = data[ipos]
                    # wrap the next-sample read at the loop seam so a sustained
                    # note doesn't click once per loop (see note in render()).
                    if ipos + 1 >= le:
                        s1 = data[ls]
                    else:
                        s1 = data[ipos + 1]
                    s = s0 + (s1 - s0) * (pos - ipos)
                    outL[i] += s * gLe
                    outR[i] += s * gRe
                    pos += ratio
                self.pos = pos
                return n
            else:
                for i in range(n):
                    ipos = int(pos)
                    if ipos + 1 >= dend:
                        self.done = True
                        self.pos = pos
                        return i
                    s0 = data[ipos]
                    s = s0 + (data[ipos + 1] - s0) * (pos - ipos)
                    outL[i] += s * gLe
                    outR[i] += s * gRe
                    pos += ratio
                self.pos = pos
                return n

        rel_mult = self._rel_mult
        for i in range(n):
            # ---- envelope ----
            if releasing:
                env = self._rel_env
                self._rel_env = env * rel_mult
                if env < 0.0004:
                    self.done = True
                    self.pos = pos
                    self._env = env
                    return i
            else:
                st = self._stage
                if st == 0:
                    env += self._atk_inc
                    if env >= 1.0:
                        env = 1.0
                        self._stage = 1
                        self._stage_pos = 0
                elif st == 1:
                    env = 1.0
                    self._stage_pos += 1
                    if self._stage_pos >= self.hold_s:
                        self._stage = 2
                elif st == 2:
                    env *= self._dec_mult
                    if env <= self.sus:
                        env = self.sus
                        self._stage = 3
                else:
                    env = self.sus

            # ---- sample read with linear interpolation ----
            ipos = int(pos)
            # wrap into the loop while sustaining; otherwise stop at sample end
            if looping:
                if pos >= le:
                    pos -= loop_len
                    ipos = int(pos)
            if ipos + 1 >= dend:
                if looping and loop_len > 1:
                    # safety wrap (e.g. ratio overshoot)
                    pos = ls + (pos - le if pos > le else 0.0)
                    ipos = int(pos)
                    if ipos + 1 >= dend:
                        ipos = ls
                        pos = float(ls)
                else:
                    self.done = True
                    self.pos = pos
                    self._env = env
                    return i

            frac = pos - ipos
            s0 = data[ipos]
            # the NEXT sample for interpolation must wrap back to the loop start
            # when we're on the loop's last sample — otherwise the interpolation
            # reads the sample just PAST the loop (a very different value), which
            # puts a step at the seam and clicks once per loop cycle (faster for
            # higher notes, since they run the loop faster).
            if looping and ipos + 1 >= le:
                s1 = data[ls]
            else:
                s1 = data[ipos + 1]
            s = (s0 + (s1 - s0) * frac) * inv * env
            outL[i] += s * gL
            outR[i] += s * gR
            pos += ratio
        self.pos = pos
        self._env = env
        return n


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
                 "_env_min", "_rng")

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
        for i in range(n):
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
        self._master = 0.9
        # which output backend to use. WASAPI (via NVDA's nvwave.WavePlayer) can
        # offer lower latency on modern NVDA; the classic waveOut path is the
        # always-available fallback. We record what was requested and what we
        # actually got (nvwave may be unavailable on older NVDA / non-NVDA).
        self._want_wasapi = bool(use_wasapi)
        self._using_wasapi = False
        # a fixed gain applied to every voice, lifting the overall output to a
        # healthy level (soundfonts are mastered conservatively).
        self._voice_gain = 1.6
        # how much to lengthen note releases (1.0 = the soundfont's own release,
        # floored at the musical minimum; higher = longer, smoother tails).
        self._release_scale = 1.0
        self._zone_cache = {}
        self._drum_zone_cache = {}   # (drum key, vel bucket) -> params or False
        # studio reverb (decorrelated stereo), off by default
        self._reverb_on = False
        self._reverb_mix = 0.25
        self._init_reverb()
        # audio output (waveOut) members
        self._winmm = None
        self._hwaveout = None
        self._buffers = []
        self._headers = []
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
        try:
            self._sf = SoundFont(path_or_bytes)
        except Exception as e:
            self.last_error = "soundfont: " + repr(e)
            return
        if not _HAVE_CTYPES:
            self.last_error = "no audio (not Windows)"
            return
        try:
            self._open_audio()
            self.available = True
        except Exception as e:
            self.last_error = "audio: " + repr(e)
            self.available = False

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

    def _zone_for(self, key, bank=None, program=None, vel=64):
        b = self._bank if bank is None else bank
        p = self._program if program is None else program
        # bucket velocity into coarse layers so the cache stays small while still
        # honouring velocity-split soundfonts (soft / medium / loud samples).
        vbucket = 0 if vel < 48 else (1 if vel < 96 else 2)
        cache_key = (b, p, key, vbucket)
        z = self._zone_cache.get(cache_key)
        if z is not None:
            return z if z != "miss" else None
        params = None
        try:
            params = self._sf.select_zone(b, p, key, vel=vel)
        except TypeError:
            # older select_zone without velocity
            try:
                params = self._sf.select_zone(b, p, key)
            except Exception:
                params = None
        except Exception:
            params = None
        # keep the cache bounded so it can never grow without limit over a long
        # session (which would slowly use more memory and could hurt lookups). If
        # it gets large, clear it — the few entries in active use rebuild at once.
        if len(self._zone_cache) > 4096:
            self._zone_cache.clear()
        self._zone_cache[cache_key] = params if params is not None else "miss"
        return params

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
                try:
                    self._sf.select_zone(128, 0, k, vel=100, exact_key=True)
                except Exception:
                    pass
        except Exception:
            pass

    def render_note_offline(self, buf, start_sample, dur_samples, freq,
                            velocity, pan, program, is_perc, midi_key,
                            out_sr=44100):
        """Render a single note straight into an interleaved stereo float buffer
        (buf[2i]=L, buf[2i+1]=R), for offline file rendering. This does NOT touch
        the audio device or the live voice list — it builds one voice, runs it to
        its natural end (note held for dur_samples, then its release tail), and
        mixes it into buf starting at start_sample. Used by the MIDI->audio export
        so the rendered file matches this soundfont's sound."""
        if not self.available or self._sf is None:
            return
        total_pairs = len(buf) // 2
        if start_sample >= total_pairs:
            return
        try:
            if is_perc:
                params = self._sf.select_zone(128, 0, int(midi_key), vel=velocity or 100, exact_key=True)
                if params is None:
                    return
                # drums play at their own root pitch
                root = (params["root"] + params["coarse"]
                        + (params["fine"] + params["pitch_correction"]) / 100.0)
                play_freq = 440.0 * (2.0 ** ((root - 69) / 12.0))
            else:
                params = self._zone_for(_freq_to_key(freq), bank=0,
                                        program=program, vel=velocity or 100)
                if params is None:
                    return
                play_freq = freq
            voice = _SFVoice(self._sf.sample_data, params, play_freq,
                             velocity or 100, self._voice_gain)
        except Exception:
            return
        # apply pan as simple L/R gains on top of the voice's own gains
        try:
            pl = 0.5 * (1.0 - pan) + 0.5
            pr = 0.5 * (1.0 + pan) + 0.5
            voice.gainL *= pl
            voice.gainR *= pr
        except Exception:
            pass
        # render in blocks: hold for dur_samples, then let it release and ring out
        BLK = 1024
        rendered = 0
        released = False
        tail_limit = dur_samples + int(2.0 * out_sr)  # safety cap on the tail
        L = [0.0] * BLK
        R = [0.0] * BLK
        while rendered < tail_limit:
            if not released and rendered >= dur_samples:
                try:
                    voice.begin_release()
                except Exception:
                    pass
                released = True
            for k in range(BLK):
                L[k] = 0.0
                R[k] = 0.0
            voice.render(L, R, BLK)
            base = start_sample + rendered
            for k in range(BLK):
                idx = base + k
                if idx >= total_pairs:
                    break
                j = idx * 2
                buf[j] += L[k]
                buf[j + 1] += R[k]
            rendered += BLK
            if getattr(voice, "done", False):
                break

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
        params = self._zone_for(key, bank=bank, program=program, vel=vel)
        if params is None:
            return None
        # Gently balance this instrument's overall level by its GM program, so a
        # flat font (where every preset has the same attenuation) still plays a
        # flute softer than a trumpet. Applied on top of the font's own level, so
        # a well-balanced font is barely changed. Drums (percussion bank) are left
        # alone.
        eff_prog = program if program is not None else getattr(self, "_program", 0)
        eff_bank = bank if bank is not None else getattr(self, "_bank", 0)
        if eff_bank != 128:
            bal = _gm_balance(eff_prog)
            if bal != 1.0:
                params = dict(params)
                params["atten"] = params.get("atten", 1.0) * bal
        # apply this voice's stereo pan (explicit, else the host-set instrument
        # pan) on top of the zone's own pan, so each instrument can sit in its
        # own place in the stereo image without affecting any other voice.
        voice_pan = pan if pan is not None else getattr(self, "_extra_pan", 0.0)
        if voice_pan:
            params = dict(params)
            base = params.get("pan", 0.0)
            params["pan"] = max(-1.0, min(1.0, base + voice_pan))
        rs = self._release_scale
        try:
            v = _SFVoice(self._sf.sample_data, params, freq, vel,
                         self._voice_gain, rs)
        except Exception:
            return None
        voices_added = [v]
        # True stereo sample: spawn the partner side so both channels sound.
        if params.get("sample_type", 1) in (2, 4) and params.get("link_range"):
            try:
                ls, le_, lsl, lel = params["link_range"]
                p2 = dict(params)
                p2["data_start"] = ls
                p2["data_end"] = le_
                p2["loop_start"] = lsl
                p2["loop_end"] = lel
                # flip the channel: if this voice was left (4), partner is right (2)
                p2["sample_type"] = 2 if params["sample_type"] == 4 else 4
                v2 = _SFVoice(self._sf.sample_data, p2, freq, vel,
                              self._voice_gain, rs)
                voices_added.append(v2)
            except Exception:
                pass
        with self._lock:
            # keep polyphony in check, but protect sounding melodic notes. Drop,
            # in order of preference: voices already in their release tail, then
            # percussion one-shots (short and least missed), then the quietest
            # remaining voice. This means a melodic note never gets cut for
            # another melodic note while drums or releasing tails could go first.
            # The drone (ison) — any no_bend voice — is NEVER a steal victim: it is
            # a quiet sustained loop, so it would otherwise sort as "quietest" and
            # be culled the moment polyphony fills up during a fast passage, which
            # is heard as the drone dropping out or fluttering.
            def _stealable(x):
                return not getattr(x, "no_bend", False)
            need = len(self._voices) + len(voices_added) - MAX_VOICES
            if need > 0:
                releasing = [x for x in self._voices
                             if getattr(x, "_releasing", False) and _stealable(x)]
                releasing.sort(key=lambda x: x._env)
                while need > 0 and releasing:
                    victim = releasing.pop(0)
                    try:
                        self._voices.remove(victim)
                    except ValueError:
                        pass
                    need -= 1
                if need > 0:
                    perc = [x for x in self._voices
                            if getattr(x, "is_perc", False) and _stealable(x)]
                    perc.sort(key=lambda x: x._env)
                    while need > 0 and perc:
                        victim = perc.pop(0)
                        try:
                            self._voices.remove(victim)
                        except ValueError:
                            pass
                        need -= 1
                if need > 0:
                    stealable = [x for x in self._voices if _stealable(x)]
                    stealable.sort(key=lambda x: x._env)
                    while need > 0 and stealable:
                        victim = stealable.pop(0)
                        try:
                            self._voices.remove(victim)
                        except ValueError:
                            pass
                        need -= 1
            self._voices.extend(voices_added)
        # return the group as the handle so note_off releases both sides
        return tuple(voices_added)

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
        with self._lock:
            self._voices = []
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
            self._master = max(0.05, min(1.0, float(level)))
        except Exception:
            pass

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
        with self._lock:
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
        grp = self._CHOKE_GROUPS.get(int(midi_key))
        if grp is None:
            return
        with self._lock:
            for v in self._voices:
                if getattr(v, "is_perc", False) and getattr(v, "_choke_group", None) == grp:
                    try:
                        v.choke()
                    except Exception:
                        pass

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
        # choke any ringing voice in the same group (hi-hat, triangle, etc.)
        self._choke(midi_key)
        # cache the drum-zone lookup per (key, velocity bucket). A busy rhythm hits
        # the same key hundreds of times; without a cache each hit — especially a
        # MISSING key — would re-scan the kit's zones and spike the CPU. We store
        # the resolved params (or False for "not in this kit") so repeats are free.
        mk = int(midi_key)
        vbucket = 0 if velocity < 48 else (1 if velocity < 96 else 2)
        dcache = self._drum_zone_cache
        ckey = (mk, vbucket)
        if ckey in dcache:
            params = dcache[ckey]
        else:
            try:
                params = self._sf.select_zone(128, 0, mk, vel=velocity, exact_key=True)
            except Exception:
                params = None
            dcache[ckey] = params if params is not None else False
            # bound the drum cache too (there are at most ~128 keys x 3 buckets,
            # but guard anyway so nothing accumulates without limit)
            if len(dcache) > 512:
                dcache.clear()
                dcache[ckey] = params if params is not None else False
            params = dcache[ckey]
        if not params:   # None or False => key not in this kit
            return None
        # Play the sample at its own root pitch (no stretching): a drum key is not
        # a melodic pitch. Derive the root's frequency and hand that to the voice,
        # which then steps through the sample at its natural rate.
        try:
            root = (params["root"] + params["coarse"]
                    + (params["fine"] + params["pitch_correction"]) / 100.0)
            root_freq = 440.0 * (2.0 ** ((root - 69) / 12.0))
        except Exception:
            root_freq = 440.0
        try:
            v = _SFVoice(self._sf.sample_data, params, root_freq, velocity,
                         self._voice_gain)
            v._choke_group = self._CHOKE_GROUPS.get(int(midi_key))
        except Exception:
            return None
        self._add_perc_voice(v, drum_key=mk)
        return v

    def _add_perc_voice(self, v, drum_key=None):
        """Insert a one-shot percussion voice. Percussion has its own budget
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
        v.is_perc = True
        if drum_key is not None:
            try:
                v._drum_key = drum_key
            except Exception:
                pass
        with self._lock:
            # fast-fade any still-loud voice of the SAME drum key, so a rapid roll
            # replaces rather than stacks. We only fade ones still near their peak
            # (just struck); older, already-decaying hits are left to ring out.
            if drum_key is not None:
                same = 0
                for x in self._voices:
                    if (getattr(x, "is_perc", False)
                            and getattr(x, "_drum_key", None) == drum_key
                            and not getattr(x, "_releasing", False)):
                        same += 1
                if same >= 2:
                    # more than a couple already overlapping: cut the loudest old
                    # ones quickly (keep the newest so the roll stays present)
                    loud = [x for x in self._voices
                            if getattr(x, "is_perc", False)
                            and getattr(x, "_drum_key", None) == drum_key]
                    loud.sort(key=lambda x: -x._env)  # loudest first
                    for x in loud[:max(0, same - 1)]:
                        try:
                            x.choke()
                        except Exception:
                            pass
            perc = [x for x in self._voices if getattr(x, "is_perc", False)]
            if len(perc) >= MAX_PERC_VOICES:
                # steal the quietest existing drum voice
                perc.sort(key=lambda x: x._env)
                try:
                    self._voices.remove(perc[0])
                except ValueError:
                    pass
            elif len(self._voices) >= MAX_VOICES and self._voices:
                # overall ceiling: prefer to drop a releasing then quietest voice
                releasing = [x for x in self._voices if getattr(x, "_releasing", False)]
                if releasing:
                    releasing.sort(key=lambda x: x._env)
                    try:
                        self._voices.remove(releasing[0])
                    except ValueError:
                        pass
                else:
                    self._voices.sort(key=lambda x: x._env)
                    self._voices.pop(0)
            self._voices.append(v)

    def play_perc(self, freq, gm_program, velocity=100):
        """Play a one-shot auxiliary tone using a SPECIFIC GM melodic program
        (used by the metronome and the rhythm click so they have their own sound
        without disturbing the selected instrument). For real drum kit sounds use
        play_drum instead. Fire and forget; the note decays on its own."""
        if not self.available:
            return None
        key = _freq_to_key(freq)
        params = None
        try:
            params = self._zone_for(key, bank=0, program=gm_program)
        except Exception:
            params = None
        if params is None:
            return None
        try:
            v = _SFVoice(self._sf.sample_data, params, freq, velocity, self._voice_gain)
        except Exception:
            return None
        self._add_perc_voice(v)
        return v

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
        self._add_perc_voice(v, drum_key=int(midi_key))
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
            try:
                # newer signature uses keyword args and an outputDevice of None
                self._nvwave = nvwave.WavePlayer(
                    channels=CHANNELS, samplesPerSec=SAMPLE_RATE,
                    bitsPerSample=BITS, outputDevice=None)
            except TypeError:
                # older positional signature
                self._nvwave = nvwave.WavePlayer(CHANNELS, SAMPLE_RATE, BITS, None)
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
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 15)
        except Exception:
            pass
        mmcss_handle = self._begin_mmcss()
        block_seconds = float(BLOCK) / float(SAMPLE_RATE)
        wp = self._nvwave
        try:
            while not self._stop.is_set():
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
        import array  # noqa
        self._winmm = ctypes.windll.winmm
        _bind_winmm(self._winmm)
        try:
            self._winmm.timeBeginPeriod(1)
            self._timer_raised = True
        except Exception:
            self._timer_raised = False

        class WAVEFORMATEX(ctypes.Structure):
            _fields_ = [
                ("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD)]
        fmt = WAVEFORMATEX()
        fmt.wFormatTag = 1
        fmt.nChannels = CHANNELS
        fmt.nSamplesPerSec = SAMPLE_RATE
        fmt.wBitsPerSample = BITS
        fmt.nBlockAlign = CHANNELS * BITS // 8
        fmt.nAvgBytesPerSec = SAMPLE_RATE * fmt.nBlockAlign
        fmt.cbSize = 0
        h = ctypes.c_void_p()
        res = self._winmm.waveOutOpen(ctypes.byref(h), 0xFFFFFFFF,
                                      ctypes.byref(fmt), None, None, 0)
        if res != 0:
            raise RuntimeError("waveOutOpen failed %d" % res)
        self._hwaveout = h
        nbytes = BLOCK * CHANNELS * (BITS // 8)
        for _ in range(NUM_BUFFERS):
            data = ctypes.create_string_buffer(nbytes)
            hdr = _WAVEHDR()
            hdr.lpData = ctypes.cast(data, ctypes.c_char_p)
            hdr.dwBufferLength = nbytes
            hdr.dwFlags = 0
            self._winmm.waveOutPrepareHeader(h, ctypes.byref(hdr), ctypes.sizeof(hdr))
            hdr.dwFlags |= 0x00000001  # WHDR_DONE so the thread fills it first
            self._buffers.append(data)
            self._headers.append(hdr)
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

    def _mix(self):
        L = [0.0] * BLOCK
        R = [0.0] * BLOCK
        with self._lock:
            alive = []
            for v in self._voices:
                v.render(L, R, BLOCK)
                if not v.done:
                    alive.append(v)
            self._voices = alive
        # let another engine (the SFZ multisampler) mix its voices into the same
        # block, so it shares this audio device instead of opening a second one.
        ext = getattr(self, "_external_render", None)
        if ext is not None:
            try:
                ext(L, R, BLOCK)
            except Exception:
                pass
        m = self._master
        ints = [0] * (BLOCK * 2)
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
                k = i + i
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
                l = (xl * dry + out * wet) * m
                if l > 1.0: l = 1.0
                elif l < -1.0: l = -1.0
                ints[k] = int(l * 32767)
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
                r = (xr * dry + out * wet) * m
                if r > 1.0: r = 1.0
                elif r < -1.0: r = -1.0
                ints[k + 1] = int(r * 32767)
        else:
            # tight output loop: scale, clamp, write interleaved int16
            k = 0
            for i in range(BLOCK):
                l = L[i] * m
                r = R[i] * m
                if l > 1.0: l = 1.0
                elif l < -1.0: l = -1.0
                if r > 1.0: r = 1.0
                elif r < -1.0: r = -1.0
                ints[k] = int(l * 32767)
                ints[k + 1] = int(r * 32767)
                k += 2
        return _arraymod.array("h", ints).tobytes()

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
        return QUEUE_LIVE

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
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 15)
        except Exception:
            pass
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
        try:
            while not self._stop.is_set():
                depth = self._target_queue()
                wrote_any = False
                # Refill every free buffer up to the target depth in one pass, so
                # after any thread stall we immediately restore the full cushion
                # rather than one buffer at a time.
                while not self._stop.is_set():
                    in_flight = 0
                    free_idx = -1
                    for i, hdr in enumerate(self._headers):
                        if hdr.dwFlags & 0x00000001:  # WHDR_DONE -> free
                            if free_idx < 0:
                                free_idx = i
                        else:
                            in_flight += 1
                    if in_flight >= depth or free_idx < 0:
                        break
                    hdr = self._headers[free_idx]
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
                    ctypes.memmove(self._buffers[free_idx], block, len(block))
                    hdr.dwFlags &= ~0x00000001
                    res = self._winmm.waveOutWrite(self._hwaveout,
                                                   ctypes.byref(hdr),
                                                   ctypes.sizeof(hdr))
                    if res != 0:
                        hdr.dwFlags |= 0x00000001
                        break
                    wrote_any = True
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
            avrt = ctypes.windll.avrt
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
            ctypes.windll.avrt.AvRevertMmThreadCharacteristics(handle)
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
        try:
            self._drum_zone_cache.clear()
        except Exception:
            self._drum_zone_cache = {}

    def close(self):
        self._stop.set()
        self.available = False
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
        if self._hwaveout is not None:
            try:
                self._winmm.waveOutReset(self._hwaveout)
                for hdr in self._headers:
                    self._winmm.waveOutUnprepareHeader(self._hwaveout,
                                                       ctypes.byref(hdr),
                                                       ctypes.sizeof(hdr))
                self._winmm.waveOutClose(self._hwaveout)
            except Exception:
                pass
            self._hwaveout = None
        # release the raised 1 ms timer exactly once (balanced begin/end)
        try:
            if getattr(self, "_timer_raised", False):
                self._winmm.timeEndPeriod(1)
                self._timer_raised = False
        except Exception:
            pass


# ---- waveOut ctypes plumbing (kept local to this module) ----
if _HAVE_CTYPES:
    class _WAVEHDR(ctypes.Structure):
        pass
    _WAVEHDR._fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_void_p),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_void_p),
    ]

    def _bind_winmm(winmm):
        winmm.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                      ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_uint]
        winmm.waveOutOpen.restype = ctypes.c_uint
        winmm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveOutPrepareHeader.restype = ctypes.c_uint
        winmm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveOutWrite.restype = ctypes.c_uint
        winmm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.waveOutUnprepareHeader.restype = ctypes.c_uint
        winmm.waveOutReset.argtypes = [ctypes.c_void_p]
        winmm.waveOutReset.restype = ctypes.c_uint
        winmm.waveOutClose.argtypes = [ctypes.c_void_p]
        winmm.waveOutClose.restype = ctypes.c_uint
else:
    class _WAVEHDR(object):
        pass

    def _bind_winmm(winmm):
        pass
