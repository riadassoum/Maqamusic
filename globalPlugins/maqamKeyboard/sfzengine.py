# -*- coding: UTF-8 -*-
"""A native SFZ multisample engine.

SFZ is a plain-text sampler format: an instrument is a list of <region>s, each
mapping a WAV sample onto a range of keys and velocities with opcodes for tuning,
envelopes, filtering and looping. It's the most common free/open format for
sample instruments (oud, qanun, ney libraries and many others ship as SFZ).

This engine parses SFZ, loads the referenced WAV files, and plays them by reusing
the SoundFont engine's voice renderer (_SFVoice) — which already does pitch
shifting, envelopes, a low-pass filter, looping and equal-power panning. So SFZ
instruments get the same quarter-tone-accurate playback as everything else,
because the caller passes an exact frequency.

Only the standard library is used. Samples must be WAV (8 to 32 bit, integer or
float, mono or stereo).

Supported opcodes:
  sample, default_path, key/lokey/hikey, lovel/hivel, pitch_keycenter,
  pitch_keytrack, tune/pitch, transpose, note_offset, octave_offset, offset, end,
  loop_mode/loop_start/loop_end/loop_crossfade (and the loop stored in the WAV),
  volume, amplitude, pan, amp_veltrack, ampeg_delay/attack/hold/decay/sustain/
  release, cutoff (low-pass only), group/off_by/off_mode, trigger=release with
  rt_decay, seq_length/seq_position, lorand/hirand, sw_lokey/sw_hikey/sw_last/
  sw_default, loccN/hiccN against the instrument's default controllers, #define,
  #include, and <control>/<global>/<master>/<group>/<region> inheritance.
Anything unknown is ignored gracefully.
"""

import array
import os
import random
import re
import threading
import time

try:
    from . import sfengine as _sf
    from . import audiodsp as _dsp
    from . import livesound as _live
except Exception:
    import sfengine as _sf
    import audiodsp as _dsp
    import livesound as _live


SAMPLE_RATE = _sf.SAMPLE_RATE


# ---------------------------------------------------------------------------
# Samples
# ---------------------------------------------------------------------------

class _SampleData(object):
    """One loaded WAV. Stereo is stored as the whole left side followed by the
    whole right side, so a pair of ordinary voices plays it, each reading its own
    half. 16-bit arrays take a tenth of the memory that lists of numbers would."""
    __slots__ = ("data", "rate", "frames", "stereo", "loop", "root")

    def __init__(self, path, max_bytes):
        w = _dsp.read_wav_raw(path, max_bytes)
        chans = w["channels"]
        self.frames = w["frames"]
        if self.frames < 2:
            raise ValueError("empty sample")
        self.stereo = len(chans) >= 2
        self.data = chans[0] + chans[1] if self.stereo else chans[0]
        self.rate = w["rate"]
        self.loop = w["loop"]
        self.root = w["root"]


def _crossfade_loop(smp, start, end, length):
    """A copy of the sample whose loop [start, end) flows into its own beginning:
    the last `length` samples fade into those that precede the loop start."""
    length = min(length, start, end - start)
    if length < 2:
        return smp.data
    data = array.array("h", smp.data)
    for base in ((0, smp.frames) if smp.stereo else (0,)):
        for i in range(length):
            w = (i + 1) / float(length + 1)
            a = base + end - length + i
            b = base + start - length + i
            data[a] = int(data[a] * (1.0 - w) + smp.data[b] * w)
    return data


# ---------------------------------------------------------------------------
# SFZ parsing
# ---------------------------------------------------------------------------

_NOTE_RE = re.compile(r"^([a-gA-G])(#|b)?(-?\d+)$")
_NOTE_BASE = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
_MARK_RE = re.compile(r"<\w+>|[a-zA-Z0-9_]+=")
_DEFINE_RE = re.compile(r"^[ \t]*#define[ \t]+(\$\w+)[ \t]+(\S+)[ \t]*$", re.M)
_INCLUDE_RE = re.compile(r'^[ \t]*#include[ \t]+"([^"]+)"[ \t]*$', re.M)

# other spellings of the same opcode
_ALIASES = {"loopmode": "loop_mode", "loopstart": "loop_start",
            "loopend": "loop_end", "pitch": "tune", "tune_cents": "tune",
            "offby": "off_by"}


def _note_to_midi(tok):
    """Accept either a MIDI number or a note name like c4, f#3, Bb2. Middle C
    (c4) = 60, the common SFZ convention."""
    tok = (tok or "").strip()
    if not tok:
        return None
    try:
        return int(float(tok))
    except ValueError:
        pass
    m = _NOTE_RE.match(tok)
    if not m:
        return None
    letter, acc, octv = m.group(1).lower(), m.group(2), int(m.group(3))
    semi = _NOTE_BASE[letter]
    if acc == "#":
        semi += 1
    elif acc == "b":
        semi -= 1
    return (octv + 1) * 12 + semi


def _strip_comments(text):
    # remove // line comments and /* */ block comments
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # older Windows editors saved these in the local code page
        text = raw.decode("cp1252", "replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _expand(text, base, depth=0):
    """Resolve #include and #define."""
    text = _strip_comments(text)

    def include(m):
        if depth >= 8:
            return ""
        try:
            sub = _read_text(os.path.join(base, m.group(1).replace("\\", "/")))
        except Exception:
            return ""
        return "\n" + _expand(sub, base, depth + 1) + "\n"
    text = _INCLUDE_RE.sub(include, text)
    if depth == 0 and "#define" in text:
        names = {}
        for m in _DEFINE_RE.finditer(text):
            names[m.group(1)] = m.group(2)
        text = _DEFINE_RE.sub("", text)
        for k in sorted(names, key=len, reverse=True):      # $KEY1 before $KEY
            text = text.replace(k, names[k])
    return text


def _put(scope, key, val):
    key = _ALIASES.get(key, key)
    if key == "key":
        # key= is shorthand for three opcodes. Expanded on the spot, so that a
        # later or more specific lokey/hikey/pitch_keycenter still wins.
        scope["lokey"] = scope["hikey"] = scope["pitch_keycenter"] = val
    else:
        scope[key] = val


def parse_sfz(text, base=""):
    """Parse SFZ text into a list of region dicts (opcode -> value string), with
    <control>/<global>/<master>/<group> opcodes inherited."""
    text = _expand(text, base)
    regions = []
    control, cur_global, cur_master, cur_group = {}, {}, {}, {}
    scope = {}
    # Values can contain spaces (file paths), so a value runs to the next marker.
    marks = list(_MARK_RE.finditer(text))
    for i, mk in enumerate(marks):
        tok = mk.group(0)
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        val = text[mk.end():end].strip()
        if not tok.startswith("<"):
            _put(scope, tok[:-1].lower(), val)
            continue
        hdr = tok[1:-1].lower()
        if hdr == "control":
            # separate from <global>, which normally follows it and starts afresh
            scope = control
        elif hdr == "global":
            cur_global, cur_master, cur_group = {}, {}, {}
            scope = cur_global
        elif hdr == "master":
            cur_master, cur_group = {}, {}
            scope = cur_master
        elif hdr == "group":
            cur_group = {}
            scope = cur_group
        elif hdr == "region":
            scope = {}
            for level in (control, cur_global, cur_master, cur_group):
                scope.update(level)
            regions.append(scope)
        else:
            scope = {}          # <curve>, <effect>...: not ours, and not a region's
    return regions


# ---------------------------------------------------------------------------
# Region -> playable zone (params dict for _SFVoice)
# ---------------------------------------------------------------------------

class _Region(object):
    __slots__ = ("lokey", "hikey", "lovel", "hivel", "keycenter", "tune_cents",
                 "params_template", "sample_path", "group", "off_by", "data",
                 "sample_rate", "frames", "off_fast", "release_trigger",
                 "rt_decay", "one_shot", "veltrack", "seq_length", "seq_position",
                 "seq_count", "lorand", "hirand", "sw_last", "stereo")

    def __init__(self):
        self.sample_path = ""
        self.group = self.off_by = 0
        self.off_fast = True
        self.release_trigger = self.one_shot = self.stereo = False
        self.rt_decay = 0.0
        self.veltrack = 1.0
        self.seq_length = self.seq_position = 1
        self.seq_count = 0
        self.lorand, self.hirand = 0.0, 1.0
        self.sw_last = None

    def matches(self, key, vel):
        return (self.lokey <= key <= self.hikey and
                self.lovel <= vel <= self.hivel)

    def velocity_gain(self, vel):
        """Loudness follows velocity squared, as SFZ prescribes, measured from
        velocity 100 so that the default velocity plays at the region's own
        level."""
        def g(v):
            return max(0.0, 1.0 - self.veltrack * (1.0 - (v / 127.0) ** 2))
        return g(vel) / max(0.05, g(100))


def _f(d, k, default):
    try:
        return float(d[k])
    except (KeyError, ValueError, TypeError):
        return default


def _i(d, k, default):
    try:
        return int(float(d[k]))
    except (KeyError, ValueError, TypeError, OverflowError):
        return default


class SFZInstrument(object):
    """A parsed, sample-loaded SFZ instrument ready to play."""

    def __init__(self):
        self.regions = []
        self.name = ""
        self.error = ""
        self.skipped = 0            # regions whose sample was missing or unreadable
        self.sw_range = None        # (low, high) of the key switches
        self.sw_default = None

    def region_count(self):
        return len(self.regions)

    def select(self, key, vel):
        """All regions matching a key+velocity (SFZ can layer several)."""
        return [r for r in self.regions if r.matches(key, vel)]


class _Loader(object):
    """Loads each WAV once and keeps the total within a limit, so a pathological
    library can't exhaust memory."""

    def __init__(self, max_bytes):
        self.cache = {}
        self.left = max_bytes

    def get(self, path):
        if path not in self.cache:
            smp = None
            try:
                size = os.path.getsize(path)
                if size <= self.left:
                    smp = _SampleData(path, self.left)
                    self.left -= size
            except Exception:
                smp = None
            self.cache[path] = smp
        return self.cache[path]


def _voice_params(smp, start, end, loop, loop_mode, root, fine, keytrack, env,
                  pan, atten, cutoff=0.0):
    """The dict _SFVoice plays. `end` and loop end are exclusive here, as in SF2;
    both file formats count them inclusively."""
    end = max(1, min(smp.frames, end))
    ls, le = loop if loop else (0, 0)
    p = {
        "data_start": max(0, min(start, end - 1)), "data_end": end,
        "loop_start": ls, "loop_end": min(le, end), "loop_mode": loop_mode if loop else 0,
        "root": root, "coarse": 0, "fine": fine,
        "scale_tuning": keytrack, "key": root,
        "sample_rate": smp.rate, "pitch_correction": 0,
        "pan": pan, "atten": atten,
        "sample_type": 1, "link_range": None,
        "filter_hz": cutoff, "filter_q_db": 0.0,
    }
    p.update(env)
    if smp.stereo:
        n = smp.frames
        p["sample_type"] = 4
        p["link_range"] = (p["data_start"] + n, p["data_end"] + n,
                           p["loop_start"] + n, p["loop_end"] + n)
    return p


# what a controller reads before anyone has moved it
_CC_DEFAULTS = {7: 100, 10: 64, 11: 127}


def _cc_allows(rr):
    """Would this region sound with every controller at its default? A region for
    "pedal down" or "vibrato up" must not play on top of the plain one."""
    for k in rr:
        if k.startswith(("on_locc", "on_hicc", "start_locc", "start_hicc")):
            return False        # sounded by a controller, not by a key
        if k.startswith(("locc", "hicc")) and k[4:].isdigit():
            cc = int(k[4:])
            now = _f(rr, "set_cc%d" % cc, _CC_DEFAULTS.get(cc, 0))
            if k[0] == "l" and now < _f(rr, k, 0):
                return False
            if k[0] == "h" and now > _f(rr, k, 127):
                return False
    return True


def _region_from_opcodes(rr, smp):
    """Build one _Region from inherited opcodes, or None if it can never play."""
    reg = _Region()
    shift = _i(rr, "note_offset", 0) + 12 * _i(rr, "octave_offset", 0)

    def note(op, default):
        k = _note_to_midi(rr.get(op))
        return default if k is None else k + shift
    reg.lokey = note("lokey", 0)
    reg.hikey = note("hikey", 127)
    if (rr.get("pitch_keycenter") or "").strip().lower() == "sample":
        reg.keycenter = smp.root if smp.root is not None else 60
    else:
        reg.keycenter = note("pitch_keycenter", 60)
    reg.lovel = _i(rr, "lovel", 0)
    reg.hivel = _i(rr, "hivel", 127)
    trigger = rr.get("trigger", "attack").strip().lower()
    if trigger in ("release", "release_key"):
        reg.release_trigger = True
    elif trigger == "legato" or "sw_down" in rr or not _cc_allows(rr):
        return None
    reg.rt_decay = _f(rr, "rt_decay", 0.0)
    reg.tune_cents = _f(rr, "tune", 0.0) + _f(rr, "transpose", 0.0) * 100.0
    reg.group = _i(rr, "group", 0)
    reg.off_by = _i(rr, "off_by", 0)
    reg.off_fast = rr.get("off_mode", "fast").strip().lower() != "normal"
    reg.seq_length = max(1, _i(rr, "seq_length", 1))
    reg.seq_position = _i(rr, "seq_position", 1)
    reg.lorand = _f(rr, "lorand", 0.0)
    reg.hirand = _f(rr, "hirand", 1.0)
    if "sw_last" in rr:
        reg.sw_last = note("sw_last", None)
    reg.veltrack = max(-1.0, min(1.0, _f(rr, "amp_veltrack", 100.0) / 100.0))

    end = _i(rr, "end", smp.frames - 1)
    if end < 0:                 # end=-1 is how SFZ disables a region
        return None
    mode = rr.get("loop_mode", "").strip().lower()
    if not mode:                # unstated: loop if the sample itself carries one
        mode = "loop_continuous" if smp.loop else "no_loop"
    reg.one_shot = mode == "one_shot"
    lm = {"loop_continuous": 1, "loop_sustain": 3}.get(mode, 0)
    ls, le = smp.loop or (0, end)
    ls = max(0, _i(rr, "loop_start", ls))
    le = min(_i(rr, "loop_end", le), end) + 1
    loop = (ls, le) if lm and le - ls > 1 else None

    env = {
        "delay": max(0.0, _f(rr, "ampeg_delay", 0.0) + _f(rr, "delay", 0.0)),
        "attack": max(0.001, _f(rr, "ampeg_attack", 0.001)),
        "hold": max(0.0, _f(rr, "ampeg_hold", 0.0)),
        "decay": max(0.0, _f(rr, "ampeg_decay", 0.0)),
        "sustain": max(0.0, min(1.0, _f(rr, "ampeg_sustain", 100.0) / 100.0)),
        "release": max(0.001, _f(rr, "ampeg_release", 0.15)),
    }
    db = sum(_f(rr, k, 0.0) for k in
             ("volume", "group_volume", "master_volume", "global_volume"))
    atten = 10.0 ** (min(24.0, db) / 20.0) * max(0.0, _f(rr, "amplitude", 100.0)) / 100.0
    pan = max(-1.0, min(1.0, _f(rr, "pan", 0.0) / 100.0))
    fil = rr.get("fil_type", "lpf_2p").strip().lower()
    cutoff = _f(rr, "cutoff", 0.0) if fil.startswith("lpf") else 0.0

    reg.data = smp.data
    xf = _f(rr, "loop_crossfade", 0.0)
    if loop and xf > 0:
        reg.data = _crossfade_loop(smp, ls, le, int(xf * smp.rate))
    reg.sample_rate = smp.rate
    reg.frames = smp.frames
    reg.stereo = smp.stereo
    reg.params_template = _voice_params(
        smp, _i(rr, "offset", 0), end + 1, loop, lm, reg.keycenter,
        reg.tune_cents, _f(rr, "pitch_keytrack", 100.0), env, pan, atten, cutoff)
    return reg


def load_sfz(path, max_bytes=64 * 1024 * 1024):
    """Parse an .sfz file and load its samples. Returns an SFZInstrument; on
    failure its .error is set and .regions is empty."""
    inst = SFZInstrument()
    inst.name = os.path.splitext(os.path.basename(path))[0]
    base = os.path.dirname(path)
    try:
        text = _read_text(path)
    except Exception as e:
        inst.error = "could not read SFZ: %s" % e
        return inst
    regions_raw = parse_sfz(text, base)
    if not regions_raw:
        inst.error = "no regions found in SFZ"
        return inst
    loader = _Loader(max_bytes)
    switches = []
    for rr in regions_raw:
        sample = rr.get("sample", "").strip()
        if not sample or sample.startswith("*"):    # *sine etc.: generators
            inst.skipped += 1
            continue
        sample = sample.replace("\\", "/")
        # default_path is a plain prefix, not necessarily a folder ("wavs/Oud_")
        prefix = rr.get("default_path", "").replace("\\", "/")
        smp = None
        for rel in (prefix + sample, os.path.join(prefix, sample), sample):
            full = os.path.normpath(os.path.join(base, rel))
            if os.path.isfile(full):
                smp = loader.get(full)
                break
        if smp is None:
            inst.skipped += 1
            continue
        reg = _region_from_opcodes(rr, smp)
        if reg is None:
            continue
        reg.sample_path = full
        if reg.sw_last is not None:
            switches.append(reg.sw_last)
            lo, hi = _note_to_midi(rr.get("sw_lokey")), _note_to_midi(rr.get("sw_hikey"))
            if lo is not None and hi is not None:
                inst.sw_range = (lo, hi)
            d = _note_to_midi(rr.get("sw_default"))
            if d is not None:
                inst.sw_default = d
        inst.regions.append(reg)
    if switches:
        if inst.sw_range is None:
            inst.sw_range = (min(switches), max(switches))
        if inst.sw_default not in switches:
            # Without a default nothing would sound until a key switch is pressed,
            # and those usually lie outside the keyboard's reach.
            inst.sw_default = min(switches)
    if not inst.regions:
        inst.error = "no playable regions (samples missing or unreadable)"
    return inst


# ---------------------------------------------------------------------------
# The engine: holds one instrument, plays notes through _SFVoice
# ---------------------------------------------------------------------------

# An instrument's samples are held a second time by the audio engine, which plays
# them. Past this many bytes that would be a burden on a small computer, and it
# is played from here, a little later.
LIVE_BYTES = 600000000


class _Note(tuple):
    """A note's voices, plus what its release samples need to know."""


class SFZEngine(object):
    """Plays a loaded SFZ instrument. API mirrors the parts of the SoundFont
    engine the add-on already calls: note_on(freq,...) -> handle, note_off(handle),
    render(outL,outR,n), set_pitch_bend, stop_all, close."""

    def __init__(self, output=None, voice_gain=0.9):
        self.inst = None
        self._voices = []
        self._lock = threading.Lock()
        self._voice_gain = voice_gain
        self.available = False
        self.error = ""
        self._bend = 0.0
        self._switch = None
        self._offs = {}         # voice -> (off_by group, fast)
        self._bus = _live.board().bus(self, _live.GUEST)

    def load(self, path):
        inst = load_instrument_file(path)
        if inst.error and not inst.regions:
            self.error = inst.error
            self.available = False
            return False
        self.inst = inst
        self._switch = inst.sw_default
        self.available = True
        self.error = ""
        self._bus.board.load(self._bus)
        return True

    # ---- the audio engine plays instead (livesound.py) ----
    def live_state(self):
        return {}

    def live_banks(self):
        inst, seen = self.inst, {}
        for r in (inst.regions if inst is not None else ()):
            seen[id(r.data)] = r.data
        if sum(len(d) * d.itemsize for d in seen.values()) > LIVE_BYTES:
            return ()
        return [(d, None) for d in seen.values()]

    def live_changed(self, on):
        pass

    def live_adopt(self, groups):
        with self._lock:
            for g in groups:
                if self._bend:
                    g.set_bend(self._bend)
                self._voices.extend(g.voices)

    def _start_live(self, made):
        """The same voices, sounding in the engine: [(handle, region)], or None."""
        out = []
        for one_shot in (False, True):
            part = [(v, r) for v, r in made if bool(r.one_shot) == one_shot]
            for i in range(0, len(part), 8):
                there = self._bus.samples([v for v, _r in part[i:i + 8]], bend=self._bend)
                if there is None:
                    if not out:
                        return None
                    continue
                reg = part[i][1]
                out.append((there, reg))
                if reg.off_by:
                    while len(self._offs) > 128:        # nobody tells when they end
                        self._offs.pop(next(iter(self._offs)))
                    self._offs[there] = (reg.off_by, reg.off_fast)
        return out

    def _pick(self, key, vel, release=False):
        """The regions to sound for a key, after round robin, random layers and
        key switches."""
        roll = random.random()
        out = []
        for r in self.inst.regions:
            if r.release_trigger != release or not r.matches(key, vel):
                continue
            if r.sw_last is not None and r.sw_last != self._switch:
                continue
            turn = r.seq_count % r.seq_length
            r.seq_count += 1
            if turn == r.seq_position - 1 and r.lorand <= roll < r.hirand:
                out.append(r)
        return out

    def _start(self, regions, key, vel, freq, gain=1.0):
        """Create and queue the voices for some regions (lock held)."""
        made = []
        for reg in regions:
            p = dict(reg.params_template, key=key)
            p["atten"] = p["atten"] * reg.velocity_gain(vel) * gain
            sides = [p]
            if reg.stereo:
                a, b, c, d = p["link_range"]
                sides.append(dict(p, data_start=a, data_end=b, loop_start=c,
                                  loop_end=d, sample_type=2))
            for q in sides:
                v = _sf._SFVoice(reg.data, q, freq, vel, self._voice_gain)
                if self._bend:
                    v.set_bend(self._bend)
                made.append((v, reg))
        mates = tuple(v for v, _r in made)
        for v in mates:
            v._mates = mates
        if self._bus.live and made:
            there = self._start_live(made)
            if there is not None:
                return there
        self._bus.board.want()
        _sf.SFEngine._make_room(self, len(made))
        self._voices.extend(mates)
        for v, reg in made:
            if reg.off_by:
                self._offs[v] = (reg.off_by, reg.off_fast)
        return made

    def note_on(self, freq, velocity=100, key=None):
        if not self.available or self.inst is None:
            return None
        freq = float(freq)
        if key is None:
            key = _sf._freq_to_key(freq)
        vel = int(max(1, min(127, velocity)))
        with self._lock:
            sw = self.inst.sw_range
            if sw is not None and sw[0] <= key <= sw[1] and \
                    any(r.sw_last == key for r in self.inst.regions):
                self._switch = key
            regions = self._pick(key, vel)
            if not regions:
                return None
            groups = set(r.group for r in regions if r.group)
            if groups:
                for v, (off_by, fast) in list(self._offs.items()):
                    if off_by in groups:
                        v.choke() if fast else v.begin_release()
            try:
                made = self._start(regions, key, vel, freq)
            except Exception as e:
                self.error = str(e)
                return None
        note = _Note(v for v, r in made if not r.one_shot)
        note.key, note.vel, note.freq, note.t0 = key, vel, freq, time.monotonic()
        return note

    def note_off(self, handle):
        if handle is None:
            return
        with self._lock:
            for v in (handle if isinstance(handle, tuple) else [handle]):
                v.begin_release()
            if isinstance(handle, _Note) and self.inst is not None:
                regions = self._pick(handle.key, handle.vel, release=True)
                held = time.monotonic() - handle.t0
                for r in regions:
                    try:
                        self._start([r], handle.key, handle.vel, handle.freq,
                                    10.0 ** (-r.rt_decay * held / 20.0))
                    except Exception:
                        pass

    def set_pitch_bend(self, semitones):
        self._bend = semitones
        self._bus.bend(semitones)
        with self._lock:
            for v in self._voices:
                if not v.no_bend:
                    v.set_bend(semitones)

    def render(self, outL, outR, n):
        with self._lock:
            live = []
            for v in self._voices:
                try:
                    v.render(outL, outR, n)
                except Exception:
                    v.done = True
                if not v.done:
                    live.append(v)
                else:
                    self._offs.pop(v, None)
            self._voices = live

    def stop_all(self):
        self._bus.stop()
        with self._lock:
            for v in self._voices:
                v._stolen = True
                v.choke()

    def close(self):
        self._bus.close()
        with self._lock:
            self._voices = []
            self._offs = {}
            self.inst = None
            self.available = False


class SFZOutput(object):
    """A sound output for an SFZEngine when no SoundFont engine is running to
    share one."""

    def __init__(self, engine):
        self._engine = engine
        self._out = None
        self.last_error = ""

    @property
    def available(self):
        return self._out is not None and self._out.available

    def start(self):
        if self.available:
            return True
        self.close()
        out = _sf.SFEngine(None)
        self.last_error = out.last_error
        if not out.available:
            return False
        out.set_external_render(self._engine.render)
        self._out = out
        return True

    def set_master(self, level):
        if self._out is not None:
            self._out.set_master(level)

    def set_reverb(self, on, amount=None):
        if self._out is not None:
            self._out.set_reverb(on, amount)

    def set_master_rack(self, rack):
        return self._out.set_master_rack(rack) if self._out is not None else False

    def close(self):
        out, self._out = self._out, None
        if out is not None:
            out.close()


def load_dspreset(path, max_bytes=64 * 1024 * 1024):
    """Load a DecentSampler .dspreset instrument. It is XML with attributes close
    to SFZ opcodes, inherited from <groups> to <group> to <sample>. Mapped onto the
    same _Region structure the SFZ path uses, so playback is shared."""
    import xml.etree.ElementTree as ET
    inst = SFZInstrument()
    inst.name = os.path.splitext(os.path.basename(path))[0]
    try:
        root = ET.parse(path).getroot()
    except Exception as e:
        inst.error = "could not parse .dspreset XML: %s" % e
        return inst
    base = os.path.dirname(path)
    loader = _Loader(max_bytes)

    def volume(text):
        text = (text or "").strip()
        try:
            if text.lower().endswith("db"):
                return 10.0 ** (float(text[:-2]) / 20.0)
            return float(text) if text else 1.0
        except ValueError:
            return 1.0

    top = root.find(".//groups")
    groups = root.findall(".//group") or [root]
    for g in groups:
        outer = dict(top.attrib) if top is not None else {}
        outer.update(g.attrib)
        for el in g.findall("sample"):
            a = dict(outer)
            a.update(el.attrib)
            spath = (el.get("path") or el.get("sample") or "").replace("\\", "/")
            smp = loader.get(os.path.normpath(os.path.join(base, spath))) if spath else None
            if smp is None:
                inst.skipped += 1
                continue
            reg = _Region()
            reg.sample_path = spath

            def note(name, default):
                k = _note_to_midi(a.get(name))
                return default if k is None else k
            reg.keycenter = note("rootNote", 60)
            reg.lokey, reg.hikey = note("loNote", 0), note("hiNote", 127)
            reg.lovel, reg.hivel = _i(a, "loVel", 0), _i(a, "hiVel", 127)
            reg.tune_cents = _f(a, "tuning", 0.0) * 100.0
            reg.release_trigger = a.get("trigger", "attack") == "release"
            reg.veltrack = max(-1.0, min(1.0, _f(a, "ampVelTrack", 1.0)))
            if a.get("seqMode", "always") in ("round_robin", "true_random", "random"):
                reg.seq_length = max(1, _i(a, "seqLength", 1))
                reg.seq_position = _i(a, "seqPosition", 1)
            last = _i(a, "end", smp.frames - 1)
            loop = None
            if a.get("loopEnabled", "false").strip().lower() in ("true", "1"):
                ls = max(0, _i(a, "loopStart", 0))
                le = min(last, _i(a, "loopEnd", last)) + 1
                if le - ls > 1:
                    loop = (ls, le)
            gain = volume(el.get("volume")) * volume(g.get("volume"))
            if top is not None:
                gain *= volume(top.get("volume"))
            env = {"attack": max(0.001, _f(a, "attack", 0.001)), "hold": 0.0,
                   "decay": max(0.0, _f(a, "decay", 0.0)),
                   "sustain": max(0.0, min(1.0, _f(a, "sustain", 1.0))),
                   "release": max(0.001, _f(a, "release", 0.2))}
            reg.data = smp.data
            xf = _i(a, "loopCrossfade", 0)
            if loop and xf > 0:
                reg.data = _crossfade_loop(smp, loop[0], loop[1], xf)
            reg.sample_rate, reg.frames, reg.stereo = smp.rate, smp.frames, smp.stereo
            reg.params_template = _voice_params(
                smp, _i(a, "start", 0), last + 1, loop, 1, reg.keycenter,
                reg.tune_cents, _f(a, "pitchKeyTrack", 1.0) * 100.0, env,
                max(-1.0, min(1.0, _f(a, "pan", 0.0) / 100.0)), gain)
            inst.regions.append(reg)
    if not inst.regions:
        inst.error = "no playable samples found in .dspreset"
    return inst


def load_instrument_file(path):
    """Load either an .sfz or a .dspreset by file extension."""
    if path.lower().endswith(".dspreset"):
        return load_dspreset(path)
    return load_sfz(path)
