# -*- coding: UTF-8 -*-
"""The project: tracks, clips, takes, notes, automation, tempo. Pure data.

Musical positions are beats, one beat being a quarter note, as in the engine.
Pitch is a MIDI key plus cents, so a quarter tone is exact everywhere.

A clip is a window onto one of its takes. The take owns the material (notes or
an audio file) and where in it the window begins; the clip owns the place on
the timeline, the fades and the gain. Splitting a clip keeps every take in both
halves, which is all that comping needs.
"""

import bisect
import copy
import re
import uuid

from .i18n import _, lib

MASTER = "master"
MIN_LEN = 1.0 / 128
SILENCE = -150.0
MAX_VOL = 12.0
RIPPLE_OFF, RIPPLE_TRACK, RIPPLE_ALL = "off", "track", "all"


def new_id(prefix):
    # Random rather than counted: an id brought back by redo must never
    # collide with one handed out since.
    return prefix + uuid.uuid4().hex[:10]


def clean(value):
    """Beats without binary dust, so that equal places compare equal."""
    return round(float(value), 6)


class Note(object):
    __slots__ = ("p", "len", "key", "cents", "vel")

    def __init__(self, p, length, key, cents=0.0, vel=0.8):
        self.p = clean(p)
        self.len = max(MIN_LEN, clean(length))
        self.key = int(key)
        self.cents = round(float(cents), 3)
        self.vel = max(0.01, min(1.0, round(float(vel), 4)))

    @property
    def end(self):
        return self.p + self.len

    @property
    def pitch(self):
        """Absolute pitch in cents above MIDI key 0."""
        return self.key * 100.0 + self.cents

    def set_pitch(self, cents):
        """Take an absolute pitch. A quarter tone is written as the upper key
        minus 50, the way maqam notation names it (E half-flat)."""
        cents = max(0.0, min(12700.0, cents))
        key = int((cents + 50.0) // 100)
        if key > 127:
            key = 127
        self.key = key
        self.cents = round(cents - key * 100.0, 3)

    def copy(self):
        return Note(self.p, self.len, self.key, self.cents, self.vel)

    def data(self):
        return (self.p, self.len, self.key, self.cents, self.vel)


class Take(object):
    """Material for a clip: MIDI notes or an audio file."""

    def __init__(self, kind="midi", name=""):
        self.kind = kind
        self.name = name
        self.offset = 0.0          # midi: beats; audio: source seconds, in play direction
        self.notes = []
        self.ccs = []              # [p, cc, value]
        self.transpose = 0.0       # semitones, halves allowed
        self.period = 0.0          # midi: length of the loop, beats
        self.file = ""
        self.seconds = 0.0         # audio: length of the file
        self.reverse = False
        self.rate = 1.0            # audio: faster is also higher
        self.stretch = 1.0         # audio: longer at the same pitch
        self.pitch = 0.0           # audio: cents, at the same length

    @property
    def speed(self):
        """Seconds of the recording that pass in one second of the project."""
        return self.rate / self.stretch

    def data(self):
        d = {"kind": self.kind, "name": self.name, "offset": self.offset}
        if self.kind == "midi":
            d.update(notes=[n.data() for n in self.notes],
                     ccs=[tuple(c) for c in self.ccs],
                     transpose=self.transpose, period=self.period)
        else:
            d.update(file=self.file, seconds=self.seconds,
                     reverse=self.reverse, rate=self.rate,
                     stretch=self.stretch, pitch=self.pitch)
        return d

    @classmethod
    def load(cls, d):
        t = cls(d.get("kind", "midi"), d.get("name", ""))
        t.offset = float(d.get("offset", 0.0))
        t.notes = [Note(*n[:5]) for n in d.get("notes", ())]
        t.ccs = [[float(c[0]), int(c[1]), float(c[2])] for c in d.get("ccs", ())]
        t.transpose = float(d.get("transpose", 0.0))
        t.period = float(d.get("period", 0.0))
        t.file = d.get("file", "")
        t.seconds = float(d.get("seconds", 0.0))
        t.reverse = bool(d.get("reverse", False))
        t.rate = float(d.get("rate", 1.0)) or 1.0
        t.stretch = max(0.25, min(4.0, float(d.get("stretch", 1.0)) or 1.0))
        t.pitch = max(-2400.0, min(2400.0, float(d.get("pitch", 0.0))))
        return t

    def sort(self):
        self.notes.sort(key=lambda n: (n.p, n.key, n.cents))
        self.ccs.sort(key=lambda c: c[0])


def _again(name, made):
    """A name Maqamusic gave, in the language of today, with its number."""
    if not made:
        return name
    number = re.search(r" \d+$", name)
    said = lib("saynames").say(made)
    return said + number.group() if number and not re.search(r"\d$", made) else said


class Clip(object):
    def __init__(self, take=None, pos=0.0, length=4.0, name="", made=""):
        self.id = new_id("c")
        self.name = name
        self.made = made           # its internal name, if Maqamusic named it
        self.pos = clean(pos)
        self.len = max(MIN_LEN, clean(length))
        self.gain = 0.0
        self.fade_in = 0.0
        self.fade_out = 0.0
        self.mute = False
        self.loop = False
        self.takes = [take or Take()]
        self.active = 0

    @property
    def take(self):
        return self.takes[self.active]

    @property
    def kind(self):
        return self.take.kind

    @property
    def end(self):
        return self.pos + self.len

    def data(self):
        return {"id": self.id, "name": self.name, "made": self.made, "pos": self.pos, "len": self.len,
                "gain": self.gain, "fade_in": self.fade_in, "fade_out": self.fade_out,
                "mute": self.mute, "loop": self.loop, "active": self.active,
                "takes": [t.data() for t in self.takes]}

    @classmethod
    def load(cls, d):
        made = d.get("made") or ""
        c = cls(None, d.get("pos", 0.0), d.get("len", 4.0), _again(d.get("name", ""), made), made)
        c.id = d.get("id") or c.id
        for field in ("gain", "fade_in", "fade_out"):
            setattr(c, field, float(d.get(field, 0.0)))
        c.mute = bool(d.get("mute", False))
        c.loop = bool(d.get("loop", False))
        c.takes = [Take.load(t) for t in d.get("takes", ())] or [Take()]
        c.active = max(0, min(len(c.takes) - 1, int(d.get("active", 0))))
        return c

    def copy(self):
        c = Clip.load(self.data())
        c.id = new_id("c")
        return c

    def tidy(self):
        """Keep the fades inside the clip after its length changed."""
        self.pos = clean(max(0.0, self.pos))
        self.len = max(MIN_LEN, clean(self.len))
        self.fade_in = clean(max(0.0, min(self.fade_in, self.len)))
        self.fade_out = clean(max(0.0, min(self.fade_out, self.len - self.fade_in)))


class Fx(object):
    """One plug-in on a track. `state` is the plug-in's own opaque data;
    `params` are values set by hand since that state was taken, by the
    parameter's own id: its position in the list changes between versions."""

    def __init__(self, desc=None, name=""):
        self.id = new_id("f")
        self.desc = dict(desc or {})
        self.name = name or self.desc.get("name", "")
        self.bypass = False
        self.isolated = True       # in a process of its own: a crash takes only itself
        self.state = ""
        self.params = {}
        self.preset = ""
        self.tuning = "auto"        # how quarter tones reach it; auto = host decides
        self.snapshots = {}         # "A"/"B" -> [state, params]
        self.favourites = []        # ids of parameters kept at the top

    @property
    def instrument(self):
        return bool(self.desc.get("instrument"))

    @property
    def builtin(self):
        return self.desc.get("format") == "builtin"

    FIELDS = ("desc", "name", "bypass", "isolated", "state", "params", "preset",
              "tuning", "snapshots", "favourites")

    def data(self):
        d = {"id": self.id}
        for field in self.FIELDS:
            d[field] = copy.deepcopy(getattr(self, field))
        return d

    @classmethod
    def load(cls, d):
        f = cls(d.get("desc"), d.get("name", ""))
        if f.builtin:
            # Our own are called what they are called in the language of today.
            from . import plugins
            try:
                f.name = f.desc["name"] = plugins.builtin(f.desc.get("uid"))["name"]
            except KeyError:
                pass            # from a newer version
        f.id = d.get("id") or f.id
        f.bypass = bool(d.get("bypass", False))
        f.isolated = bool(d.get("isolated", True))
        f.state = d.get("state") or ""
        f.params = {str(k): float(v) for k, v in (d.get("params") or {}).items()}
        f.preset = d.get("preset") or ""
        f.tuning = d.get("tuning") or "auto"
        f.snapshots = copy.deepcopy(d.get("snapshots") or {})
        f.favourites = list(d.get("favourites") or ())
        return f

    def copy(self):
        f = Fx.load(self.data())
        f.id = new_id("f")
        return f


class Track(object):
    # Fields that are plain values: stored, compared and undone one by one.
    FIELDS = ("name", "made", "kind", "vol", "pan", "width", "mute", "solo", "arm",
              "monitor", "input", "output", "sends", "automation", "frozen")

    def __init__(self, name="", kind="track", made=""):
        self.id = MASTER if kind == "master" else new_id("t")
        self.name = name
        self.made = made            # its internal name, if Maqamusic named it
        self.kind = kind
        self.vol = 0.0
        self.pan = 0.0
        self.width = 1.0
        self.mute = False
        self.solo = False
        self.arm = False
        self.monitor = kind == "track"
        self.input = {"kind": "midi", "channel": 0}
        self.output = MASTER
        self.sends = []             # {"to", "level", "pre"}
        self.automation = []        # {"target", "points": [[beat, value, shape]]}
        self.frozen = None          # what the track held before it was frozen
        self.clips = []
        self.fx = []

    @property
    def instrument(self):
        for f in self.fx:
            if f.instrument:
                return f
        return None

    def sort(self):
        self.clips.sort(key=lambda c: (c.pos, c.id))

    def clip(self, cid):
        for c in self.clips:
            if c.id == cid:
                return c
        return None

    def lane(self, target, create=False):
        for lane in self.automation:
            if lane["target"] == target:
                return lane
        if not create:
            return None
        lane = {"target": target, "points": []}
        self.automation.append(lane)
        return lane

    def data(self):
        d = {"id": self.id}
        for field in self.FIELDS:
            d[field] = copy.deepcopy(getattr(self, field))
        d["clips"] = [c.data() for c in self.clips]
        d["fx"] = [f.data() for f in self.fx]
        return d

    @classmethod
    def load(cls, d):
        t = cls(d.get("name", ""), d.get("kind", "track"))
        t.id = d.get("id") or t.id
        for field in cls.FIELDS:
            if field in d:
                setattr(t, field, copy.deepcopy(d[field]))
        t.name = _again(t.name, t.made)
        t.clips = [Clip.load(c) for c in d.get("clips", ())]
        t.fx = [Fx.load(f) for f in d.get("fx", ())]
        t.sort()
        return t


class Project(object):
    # Same idea as Track.FIELDS, for the project as a whole.
    FIELDS = ("name", "tempo", "meter", "markers", "regions", "loop", "punch",
              "metronome", "count_in", "a4", "maqams", "intonation", "ripple", "grid", "notes",
              "sample_rate")

    def __init__(self, name=""):
        self.id = uuid.uuid4().hex
        self.name = name
        self.tempo = [[0.0, 100.0]]             # beat, bpm
        self.meter = [[0.0, 4, 4]]              # beat, numerator, denominator
        self.markers = []                       # {"id", "pos", "name"}
        self.regions = []                       # {"id", "start", "end", "name"}
        self.loop = {"on": False, "start": 0.0, "end": 0.0}
        self.punch = {"on": False, "start": 0.0, "end": 0.0}
        self.metronome = {"on": False, "volume": -10.0, "accents": []}
        self.count_in = 0                       # bars
        self.a4 = 440.0
        # The maqam from each place on, like the tempo: beat, name, tonic key,
        # cents. Snapping, naming degrees and the drone follow it. It never
        # retunes notes by itself.
        self.maqams = [[0.0, "Rast", 60, 0.0]]
        # Which school's quarter tones: a key of maqamat.INTONATIONS.
        self.intonation = "24tet"
        self.ripple = RIPPLE_OFF
        self.grid = 1.0
        self.notes = ""
        self.sample_rate = 0                    # 0 = whatever the device runs at
        self.tracks = []
        self.master = Track("Master", "master")

    # ---- finding things ----
    def all_tracks(self):
        return self.tracks + [self.master]

    def track(self, tid):
        if tid == MASTER:
            return self.master
        for t in self.tracks:
            if t.id == tid:
                return t
        return None

    def index(self, tid):
        for i, t in enumerate(self.tracks):
            if t.id == tid:
                return i
        return -1

    def find_clip(self, cid):
        for t in self.tracks:
            c = t.clip(cid)
            if c is not None:
                return t, c
        return None, None

    def find_fx(self, fid):
        for t in self.all_tracks():
            for f in t.fx:
                if f.id == fid:
                    return t, f
        return None, None

    def end(self):
        return max([c.end for t in self.tracks for c in t.clips] or [0.0])

    def buses(self):
        return [t for t in self.tracks if t.kind == "bus"]

    def feeds(self, source, target):
        """Would sound from track `source` ever reach `target`? Used to refuse
        routes that would run in a circle."""
        seen, todo = set(), [source]
        while todo:
            tid = todo.pop()
            if tid == target:
                return True
            if tid in seen:
                continue
            seen.add(tid)
            t = self.track(tid)
            if t is not None and t.kind != "master":
                todo.append(t.output)
                todo.extend(s["to"] for s in t.sends)
        return False

    # ---- time ----
    def bpm_at(self, beat):
        i = bisect.bisect_right([e[0] for e in self.tempo], beat + 1e-9) - 1
        return self.tempo[max(0, i)][1]

    def seconds(self, beat):
        total = 0.0
        for i, (start, bpm) in enumerate(self.tempo):
            stop = self.tempo[i + 1][0] if i + 1 < len(self.tempo) else None
            if stop is None or beat <= stop:
                return total + (beat - start) * 60.0 / bpm
            total += (stop - start) * 60.0 / bpm
        return total

    def beat_at(self, seconds):
        total = 0.0
        for i, (start, bpm) in enumerate(self.tempo):
            if i + 1 == len(self.tempo):
                return clean(start + (seconds - total) * bpm / 60.0)
            span = (self.tempo[i + 1][0] - start) * 60.0 / bpm
            if seconds <= total + span:
                return clean(start + (seconds - total) * bpm / 60.0)
            total += span
        return 0.0

    def beats_after(self, beat, seconds):
        """How many beats `seconds` last when they begin at `beat`."""
        return clean(self.beat_at(self.seconds(beat) + seconds) - beat)

    def maqam_at(self, beat):
        """(name, tonic in absolute cents) in force at a place."""
        found = self.maqams[0]
        for event in self.maqams:
            if event[0] <= beat + 1e-9:
                found = event
        return found[1], found[2] * 100.0 + found[3]

    def degrees(self, name):
        """Cents of a maqam's degrees above its tonic, ascending from 0, in
        the project's intonation."""
        maqamat = lib("maqamat")
        maqam = maqam_named(name) or maqamat.MAQAMS[0]
        return sorted(set(d % 1200 for d in maqamat.tuned_degrees(maqam, self.intonation)))

    def meter_at(self, beat):
        """(beat where this meter begins, its first bar number, num, den)."""
        bar = 1
        for i, (start, num, den) in enumerate(self.meter):
            stop = self.meter[i + 1][0] if i + 1 < len(self.meter) else None
            if stop is None or beat < stop - 1e-9:
                return start, bar, num, den
            bar += max(1, int(round((stop - start) / (num * 4.0 / den))))
        return 0.0, 1, 4, 4

    def bar_beat(self, beat):
        """(bar from 1, beat of the bar from 1.0); beats as the meter counts them."""
        start, bar, num, den = self.meter_at(beat)
        length = num * 4.0 / den
        inside = beat - start
        n = int((inside + 1e-6) // length)
        return bar + n, round(max(0.0, inside - n * length) * den / 4.0 + 1.0, 4)

    def bar_start(self, bar):
        """The position of a bar given by number."""
        bar = max(1, int(bar))
        first = 1
        for i, (start, num, den) in enumerate(self.meter):
            length = num * 4.0 / den
            if i + 1 < len(self.meter):
                count = max(1, int(round((self.meter[i + 1][0] - start) / length)))
                if bar >= first + count:
                    first += count
                    continue
            return clean(start + (bar - first) * length)
        return 0.0

    def bar_length(self, beat):
        _start, _bar, num, den = self.meter_at(beat)
        return num * 4.0 / den

    # ---- whole ----
    def data(self):
        d = {"id": self.id}
        for field in self.FIELDS:
            d[field] = copy.deepcopy(getattr(self, field))
        d["tracks"] = [t.data() for t in self.tracks]
        d["master"] = self.master.data()
        return d

    @classmethod
    def load(cls, d):
        p = cls()
        p.id = d.get("id") or p.id
        for field in cls.FIELDS:
            if field in d:
                value = copy.deepcopy(d[field])
                default = getattr(p, field)
                if isinstance(default, dict):   # a file from an older version
                    value = dict(default, **value)
                setattr(p, field, value)
        p.tracks = [Track.load(t) for t in d.get("tracks", ())]
        if d.get("master"):
            p.master = Track.load(d["master"])
        return p


# ---------------------------------------------------------------------------
# Speaking about it
# ---------------------------------------------------------------------------

def number(value, digits=2):
    """A number as it should be spoken: no trailing zeros, no minus zero."""
    text = ("%.*f" % (digits, value)).rstrip("0").rstrip(".") if digits else "%d" % round(value)
    return "0" if text in ("-0", "") else text


def pitch_name(cents_absolute):
    """Name a pitch given in cents above MIDI key 0: "E half-flat 4"."""
    quarter = round(cents_absolute / 50.0) * 50.0
    rest = cents_absolute - quarter
    name = lib("maqamat").note_name_for_cents(quarter)
    octave = int((quarter + 50.0) // 100) // 12 - 1
    text = "%s %d" % (name, octave)
    if abs(rest) >= 1.0:
        if rest > 0:
            # Translators: a pitch a little above a named note.
            text = _("{note} plus {cents} cents").format(note=text, cents=number(rest, 0))
        else:
            # Translators: a pitch a little below a named note.
            text = _("{note} minus {cents} cents").format(note=text, cents=number(-rest, 0))
    return text


def db_text(value):
    if value <= SILENCE + 1:
        # Translators: a level of nothing at all.
        return _("silent")
    # Translators: a level in decibels.
    return _("{level} dB").format(level=number(value, 1))


def pan_text(pan):
    percent = int(round(abs(pan) * 100))
    if percent == 0:
        # Translators: pan position in the middle.
        return _("centre")
    if pan < 0:
        # Translators: pan position to the left, in percent.
        return _("{percent} percent left").format(percent=percent)
    # Translators: pan position to the right, in percent.
    return _("{percent} percent right").format(percent=percent)


def count_text(n, one, many):
    """`one` and `many` are already translated; `many` holds {n}."""
    return one if n == 1 else many.format(n=n)


def beats_text(beats):
    # Translators: a length of exactly one beat.
    return count_text(1 if abs(beats - 1) < 1e-6 else 2, _("1 beat"),
                      # Translators: a length in beats; {n} may be a fraction.
                      _("{n} beats").replace("{n}", number(beats, 3)))


def seconds_text(seconds):
    minutes, rest = divmod(max(0.0, seconds), 60.0)
    if minutes >= 1:
        # Translators: a time on the timeline.
        return _("{minutes} minutes {seconds} seconds").format(
            minutes=int(minutes), seconds=number(rest, 1))
    # Translators: a time on the timeline.
    return _("{seconds} seconds").format(seconds=number(rest, 2))


def position_text(project, beat):
    bar, inside = project.bar_beat(beat)
    # Translators: a musical position; the beat may be a fraction, like 2.5.
    return _("bar {bar}, beat {beat}").format(bar=bar, beat=number(inside, 3))


def maqam_named(name):
    for m in lib("maqamat").MAQAMS:
        if m["n"].lower() == lib("saynames").internal(str(name)).lower():
            return m
    return None


def degree_of(pitch, tonic, degrees):
    """(octave, index of the nearest degree, cents away from it)."""
    octave, within = divmod(pitch - tonic, 1200.0)
    # The tonic of the next octave is a neighbour of the highest degree.
    ladder = degrees + [1200.0]
    index = min(range(len(ladder)), key=lambda i: abs(ladder[i] - within))
    away = within - ladder[index]
    if index == len(degrees):
        octave, index = octave + 1, 0
    return int(octave), index, away


def default_tonic(maqam):
    """Where a maqam customarily sits, in absolute cents around middle C."""
    maqamat = lib("maqamat")
    name = maqamat.FLAT_TO_SHARP.get(maqam["tonic"], maqam["tonic"])
    pc = maqamat.PC_ORDER.index(name)
    return (60 + pc - (12 if pc > 9 else 0)) * 100.0 + maqam.get("tonicCents", 0)
