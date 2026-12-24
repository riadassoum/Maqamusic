# -*- coding: UTF-8 -*-
"""A native SFZ multisample engine.

SFZ is a plain-text sampler format: an instrument is a list of <region>s, each
mapping a WAV sample onto a range of keys and velocities with opcodes for tuning,
envelopes, filtering and looping. It's the most common free/open format for
sample instruments (oud, qanun, ney libraries and many others ship as SFZ).

This engine parses SFZ, loads the referenced WAV files, and plays them by reusing
the SoundFont engine's voice renderer (_SFVoice) — which already does pitch
shifting, ADSHR envelopes, a low-pass filter, looping and equal-power panning.
So SFZ instruments get the same quarter-tone-accurate playback as everything else,
and the pitch wheel / maqam offsets work identically because the caller passes an
exact frequency.

Only the standard library is used: `wave` and `struct` read the samples, so no
external dependency is added.

Supported opcodes (the ones that matter for the free instruments people use):
  sample, lokey/hikey/key, lovel/hivel, pitch_keycenter, tune/transpose,
  loop_mode/loop_start/loop_end, volume, pan, ampeg_attack/hold/decay/
  sustain/release, cutoff, group/off_by (choke), seq_length/seq_position (basic),
  default_path, and <global>/<master>/<group>/<region> header inheritance.
Anything unknown is ignored gracefully.
"""

import os
import re
import struct
import wave

try:
    from . import sfengine as _sf
except Exception:
    import sfengine as _sf


SAMPLE_RATE = _sf.SAMPLE_RATE


# ---------------------------------------------------------------------------
# WAV loading -> float32 mono/stereo frames at the sample's own rate
# ---------------------------------------------------------------------------

def _load_wav(path):
    """Return (data, sample_rate, channels, frame_count). data is a flat list of
    interleaved samples as INT16-range numbers (-32768..32767), because the
    SoundFont voice renderer (_SFVoice) multiplies samples by 1/32768 internally
    — it expects raw int16 sample values, not normalised floats. Kept simple and
    dependency-free."""
    with wave.open(path, "rb") as w:
        nch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        count = len(raw) // 2
        data = list(struct.unpack("<%dh" % count, raw[:count * 2]))
    elif sw == 1:
        # 8-bit WAV is unsigned; scale up to int16 range
        data = [((b - 128) << 8) for b in raw]
    elif sw == 3:
        # 24-bit little-endian -> take the top 16 bits
        data = []
        for i in range(0, len(raw) - 2, 3):
            v = raw[i] | (raw[i + 1] << 8) | (raw[i + 2] << 16)
            if v & 0x800000:
                v -= 0x1000000
            data.append(v >> 8)
    elif sw == 4:
        count = len(raw) // 4
        ints = struct.unpack("<%di" % count, raw[:count * 4])
        data = [s >> 16 for s in ints]
    else:
        raise ValueError("unsupported WAV sample width: %d bytes" % sw)
    return data, sr, nch, n


def _to_mono(data, nch):
    """The SoundFont voice pool renders from a mono sample buffer. If the WAV is
    stereo, fold it to mono (average) — the region's pan still places it. Values
    stay in int16 range."""
    if nch <= 1:
        return data
    out = []
    step = nch
    for i in range(0, len(data) - step + 1, step):
        s = 0
        for c in range(step):
            s += data[i + c]
        out.append(int(s / step))
    return out


# ---------------------------------------------------------------------------
# SFZ parsing
# ---------------------------------------------------------------------------

_NOTE_RE = re.compile(r"^([a-gA-G])(#|b)?(-?\d+)$")
_NOTE_BASE = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}


def _note_to_midi(tok):
    """Accept either a MIDI number or a note name like c4, f#3, Bb2. Middle C
    (c4) = 60, the common SFZ convention."""
    tok = tok.strip()
    if not tok:
        return None
    try:
        return int(tok)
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
    out = []
    for line in text.splitlines():
        i = line.find("//")
        if i >= 0:
            line = line[:i]
        out.append(line)
    return "\n".join(out)


def parse_sfz(text):
    """Parse SFZ text into a list of region dicts (opcode -> value string), with
    <global>/<master>/<group> opcodes inherited. Header/opcode tokens can share a
    line, which the tokeniser below handles."""
    text = _strip_comments(text)
    # tokenise into <header> tokens and key=value opcodes. Values can contain
    # spaces (file paths), so we split on the next token boundary, not whitespace.
    tokens = re.findall(r"<\w+>|[a-zA-Z0-9_]+=", text)
    # find spans between opcode markers to capture full values
    regions = []
    cur_global, cur_master, cur_group = {}, {}, {}
    scope = None
    # Walk the text opcode by opcode using positions of the markers.
    marks = list(re.finditer(r"<\w+>|[a-zA-Z0-9_]+=", text))
    for i, mk in enumerate(marks):
        tok = mk.group(0)
        start = mk.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        val = text[start:end].strip()
        if tok.startswith("<"):
            hdr = tok[1:-1].lower()
            if hdr == "global":
                cur_global, cur_master, cur_group, scope = {}, {}, {}, "global"
            elif hdr == "master":
                cur_master, cur_group, scope = {}, {}, "master"
            elif hdr == "group":
                cur_group, scope = {}, "group"
            elif hdr == "region":
                r = {}
                r.update(cur_global)
                r.update(cur_master)
                r.update(cur_group)
                regions.append(r)
                scope = "region"
            elif hdr == "control":
                scope = "control"
            else:
                scope = hdr
        else:
            key = tok[:-1].lower()
            if scope == "region" and regions:
                regions[-1][key] = val
            elif scope == "group":
                cur_group[key] = val
            elif scope == "master":
                cur_master[key] = val
            elif scope in ("global", "control"):
                cur_global[key] = val
    return regions


# ---------------------------------------------------------------------------
# Region -> playable zone (params dict for _SFVoice)
# ---------------------------------------------------------------------------

class _Region(object):
    __slots__ = ("lokey", "hikey", "lovel", "hivel", "keycenter", "tune_cents",
                 "params_template", "sample_path", "group", "off_by", "data",
                 "sample_rate", "frames")

    def matches(self, key, vel):
        return (self.lokey <= key <= self.hikey and
                self.lovel <= vel <= self.hivel)


def _f(d, k, default):
    try:
        return float(d[k])
    except (KeyError, ValueError, TypeError):
        return default


def _i(d, k, default):
    try:
        return int(float(d[k]))
    except (KeyError, ValueError, TypeError):
        return default


class SFZInstrument(object):
    """A parsed, sample-loaded SFZ instrument ready to play."""

    def __init__(self):
        self.regions = []
        self.name = ""
        self.error = ""

    def region_count(self):
        return len(self.regions)

    def select(self, key, vel):
        """All regions matching a key+velocity (SFZ can layer several)."""
        return [r for r in self.regions if r.matches(key, vel)]


def load_sfz(path, max_bytes=64 * 1024 * 1024):
    """Parse an .sfz file and load its samples. Returns an SFZInstrument; on
    failure its .error is set and .regions is empty. Sample loading is bounded by
    max_bytes so a pathological library can't exhaust memory."""
    inst = SFZInstrument()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception as e:
        inst.error = "could not read SFZ: %s" % e
        return inst
    base = os.path.dirname(path)
    regions_raw = parse_sfz(text)
    if not regions_raw:
        inst.error = "no regions found in SFZ"
        return inst

    default_path = ""
    # default_path may appear as a control/global opcode inherited into regions
    for r in regions_raw:
        if "default_path" in r and not default_path:
            default_path = r["default_path"].replace("\\", "/")

    loaded_cache = {}
    total = 0
    for rr in regions_raw:
        sample = rr.get("sample")
        if not sample:
            continue
        sample = sample.replace("\\", "/")
        rel = os.path.join(base, default_path, sample) if default_path else \
            os.path.join(base, sample)
        rel = os.path.normpath(rel)
        if not os.path.isfile(rel):
            # try without default_path as a fallback
            alt = os.path.normpath(os.path.join(base, sample))
            if os.path.isfile(alt):
                rel = alt
            else:
                continue
        if rel not in loaded_cache:
            try:
                sz = os.path.getsize(rel)
                if total + sz > max_bytes:
                    continue
                data, sr, nch, n = _load_wav(rel)
                data = _to_mono(data, nch)
                loaded_cache[rel] = (data, sr, len(data))
                total += sz
            except Exception:
                continue
        data, sr, framecount = loaded_cache[rel]

        reg = _Region()
        # key mapping: explicit key= sets lokey=hikey=keycenter
        if "key" in rr:
            k = _note_to_midi(rr["key"])
            reg.lokey = reg.hikey = k if k is not None else 60
            reg.keycenter = k if k is not None else 60
        else:
            lo = _note_to_midi(rr.get("lokey", "0"))
            hi = _note_to_midi(rr.get("hikey", "127"))
            reg.lokey = lo if lo is not None else 0
            reg.hikey = hi if hi is not None else 127
            kc = _note_to_midi(rr.get("pitch_keycenter", rr.get("lokey", "60")))
            reg.keycenter = kc if kc is not None else 60
        reg.lovel = _i(rr, "lovel", 0)
        reg.hivel = _i(rr, "hivel", 127)
        # tuning: tune/tune_cents + transpose(semitones)
        tune = _f(rr, "tune", _f(rr, "tune_cents", 0.0))
        transpose = _f(rr, "transpose", 0.0)
        reg.tune_cents = tune + transpose * 100.0
        reg.group = _i(rr, "group", 0)
        reg.off_by = _i(rr, "off_by", 0)
        reg.data = data
        reg.sample_rate = sr
        reg.frames = framecount

        # loop
        loop_mode = rr.get("loop_mode", "no_loop")
        lm = 1 if loop_mode in ("loop_continuous", "loop_sustain") else 0
        loop_start = _i(rr, "loop_start", 0)
        loop_end = _i(rr, "loop_end", max(0, framecount - 1))

        # amp envelope (SFZ ampeg_*), seconds
        atk = _f(rr, "ampeg_attack", 0.001)
        hold = _f(rr, "ampeg_hold", 0.0)
        dec = _f(rr, "ampeg_decay", 0.0)
        sus = _f(rr, "ampeg_sustain", 100.0) / 100.0
        rel = _f(rr, "ampeg_release", 0.15)

        # volume(dB) -> linear attenuation multiplier; pan -100..100 -> -1..1
        vol_db = _f(rr, "volume", 0.0)
        atten = 10.0 ** (vol_db / 20.0)
        pan = max(-1.0, min(1.0, _f(rr, "pan", 0.0) / 100.0))

        cutoff = _f(rr, "cutoff", 0.0)  # Hz; 0 = open

        reg.params_template = {
            "data_start": 0, "data_end": framecount - 1,
            "loop_start": loop_start, "loop_end": loop_end,
            "loop_mode": lm,
            "root": reg.keycenter, "coarse": 0,
            "fine": reg.tune_cents,       # cents, honoured by _SFVoice's fine/100
            "scale_tuning": 100, "key": reg.keycenter,
            "sample_rate": sr, "pitch_correction": 0,
            "attack": atk, "hold": hold, "decay": dec,
            "release": max(0.001, rel), "sustain": sus,
            "pan": pan, "atten": atten,
            "sample_type": 1, "link_range": None,
            "filter_hz": cutoff, "filter_q_db": 0.0,
        }
        inst.regions.append(reg)

    if not inst.regions:
        inst.error = "no playable regions (samples missing or unreadable)"
    inst.name = os.path.splitext(os.path.basename(path))[0]
    return inst


# ---------------------------------------------------------------------------
# The engine: holds one instrument, plays notes through _SFVoice
# ---------------------------------------------------------------------------

class SFZEngine(object):
    """Plays a loaded SFZ instrument. API mirrors the parts of the SoundFont
    engine the add-on already calls: note_on(freq,...) -> handle, note_off(handle),
    render(outL,outR,n), set_pitch_bend, stop_all, close."""

    def __init__(self, output=None, voice_gain=0.9):
        self.inst = None
        self._voices = []
        self._lock = __import__("threading").Lock()
        self._voice_gain = voice_gain
        self.available = False
        self.error = ""
        self._bend = 0.0

    def load(self, path):
        inst = load_instrument_file(path)
        if inst.error and not inst.regions:
            self.error = inst.error
            self.available = False
            return False
        self.inst = inst
        self.available = True
        self.error = ""
        return True

    def note_on(self, freq, velocity=100, key=None):
        if not self.available or self.inst is None:
            return None
        if key is None:
            key = _sf._freq_to_key(freq) if hasattr(_sf, "_freq_to_key") else 60
        vel = int(max(1, min(127, velocity)))
        regions = self.inst.select(key, vel)
        if not regions:
            return None
        made = []
        with self._lock:
            for reg in regions:
                try:
                    v = _sf._SFVoice(reg.data, reg.params_template, float(freq),
                                     vel, self._voice_gain)
                    if self._bend:
                        v.set_bend(self._bend)
                    self._voices.append(v)
                    made.append(v)
                except Exception:
                    pass
        return tuple(made) if made else None

    def note_off(self, handle):
        if handle is None:
            return
        with self._lock:
            try:
                for v in (handle if isinstance(handle, tuple) else [handle]):
                    v.begin_release()
            except Exception:
                pass

    def set_pitch_bend(self, semitones):
        self._bend = semitones
        with self._lock:
            for v in self._voices:
                if not getattr(v, "no_bend", False):
                    try:
                        v.set_bend(semitones)
                    except Exception:
                        pass

    def render(self, outL, outR, n):
        with self._lock:
            live = []
            for v in self._voices:
                try:
                    v.render(outL, outR, n)
                    if not v.done:
                        live.append(v)
                except Exception:
                    pass
            self._voices = live

    def stop_all(self):
        with self._lock:
            self._voices = []

    def close(self):
        self.stop_all()
        self.inst = None
        self.available = False


def load_dspreset(path, max_bytes=64 * 1024 * 1024):
    """Load a DecentSampler .dspreset instrument. It is XML with attributes close
    to SFZ opcodes (rootNote, loNote/hiNote, loVel/hiVel, tuning, start/end,
    loopStart/loopEnd, volume, pan, path). Mapped onto the same _Region structure
    the SFZ path uses, so playback is shared. Standard library only."""
    import xml.etree.ElementTree as ET
    inst = SFZInstrument()
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception as e:
        inst.error = "could not parse .dspreset XML: %s" % e
        return inst
    base = os.path.dirname(path)
    loaded_cache = {}
    total = 0

    def _n(el, name, default=None):
        v = el.get(name)
        return v if v is not None else default

    groups = root.findall(".//group") or [root]
    for g in groups:
        g_vol = _n(g, "volume")
        g_tuning = _n(g, "tuning")
        for smp in g.findall("sample"):
            spath = _n(smp, "path") or _n(smp, "sample")
            if not spath:
                continue
            spath = spath.replace("\\", "/")
            rel = os.path.normpath(os.path.join(base, spath))
            if not os.path.isfile(rel):
                continue
            if rel not in loaded_cache:
                try:
                    sz = os.path.getsize(rel)
                    if total + sz > max_bytes:
                        continue
                    data, sr, nch, n = _load_wav(rel)
                    data = _to_mono(data, nch)
                    loaded_cache[rel] = (data, sr, len(data))
                    total += sz
                except Exception:
                    continue
            data, sr, framecount = loaded_cache[rel]

            reg = _Region()
            root_note = _note_to_midi(_n(smp, "rootNote", "60")) or 60
            lo = _note_to_midi(_n(smp, "loNote", "0"))
            hi = _note_to_midi(_n(smp, "hiNote", "127"))
            reg.lokey = lo if lo is not None else 0
            reg.hikey = hi if hi is not None else 127
            reg.keycenter = root_note
            reg.lovel = int(float(_n(smp, "loVel", "0")))
            reg.hivel = int(float(_n(smp, "hiVel", "127")))
            tuning = _n(smp, "tuning", g_tuning) or "0"
            try:
                reg.tune_cents = float(tuning) * 100.0
            except ValueError:
                reg.tune_cents = 0.0
            reg.group = 0
            reg.off_by = 0
            reg.data = data
            reg.sample_rate = sr
            reg.frames = framecount

            start = int(float(_n(smp, "start", "0")))
            end = int(float(_n(smp, "end", str(framecount - 1))))
            loop_start = int(float(_n(smp, "loopStart", "0")))
            loop_end = int(float(_n(smp, "loopEnd", str(max(0, framecount - 1)))))
            loop_enabled = (_n(smp, "loopEnabled", "false") or "").lower() == "true"

            vol = _n(smp, "volume", g_vol)
            atten = 1.0
            if vol:
                try:
                    if vol.endswith("dB"):
                        atten = 10.0 ** (float(vol[:-2]) / 20.0)
                    else:
                        atten = float(vol)
                except ValueError:
                    atten = 1.0
            try:
                pan = max(-1.0, min(1.0, float(_n(smp, "pan", "0")) / 100.0))
            except ValueError:
                pan = 0.0

            reg.params_template = {
                "data_start": start, "data_end": end,
                "loop_start": loop_start, "loop_end": loop_end,
                "loop_mode": 1 if loop_enabled else 0,
                "root": root_note, "coarse": 0,
                "fine": reg.tune_cents,
                "scale_tuning": 100, "key": root_note,
                "sample_rate": sr, "pitch_correction": 0,
                "attack": 0.001, "hold": 0.0, "decay": 0.0,
                "release": 0.2, "sustain": 1.0,
                "pan": pan, "atten": atten,
                "sample_type": 1, "link_range": None,
                "filter_hz": 0.0, "filter_q_db": 0.0,
            }
            inst.regions.append(reg)

    if not inst.regions:
        inst.error = "no playable samples found in .dspreset"
    inst.name = os.path.splitext(os.path.basename(path))[0]
    return inst


def load_instrument_file(path):
    """Load either an .sfz or a .dspreset by file extension."""
    if path.lower().endswith(".dspreset"):
        return load_dspreset(path)
    return load_sfz(path)
