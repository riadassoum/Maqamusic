# -*- coding: UTF-8 -*-
"""Keyboard sound sets behind the "Load sounds" window: the remembered library,
the background worker that opens and converts them, and the player that keeps a
keyboard style going as an accompaniment.

No wx and no NVDA here: soundsdialog.py is the window, and the plug-in hands in
what makes sound. The formats themselves are read by the soundsets package.
"""

import heapq
import json
import math
import os
import re
import threading
import time

try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def shifted_sfz(path, octaves):
    """A copy of an exported .sfz beside it, whose keys play what stood `octaves`
    higher. The key map moves and not the tuning, so that each key still gets the
    recording made nearest to it. The outermost ranges go on to the last key."""
    if not octaves:
        return path
    with open(path, encoding="utf-8") as fp:
        text = fp.read()

    by, kept = 12 * octaves, []
    head, *regions = text.split("<region>")
    for region in regions:
        # the line soundsets.export writes; a sample's name cannot pass for it
        m = re.search(r"^lokey=(\d+) hikey=(\d+) pitch_keycenter=(\d+)$", region, re.M)
        if m is None:
            raise ValueError("no key range")
        low, high, root = (int(x) for x in m.groups())
        low = low - by if low > 0 else 0
        high = high - by if high < 127 else 127
        if high < 0 or low > 127:
            continue                    # pushed off the keyboard
        root -= by
        near = max(0, min(127, root))
        line = "lokey=%d hikey=%d pitch_keycenter=%d" % (max(0, low), min(127, high), near)
        if near != root:                # a root must be a key: tune the rest
            line += " transpose=%d" % (near - root)
        kept.append(region[:m.start()] + line + region[m.end():])
    text = "<region>".join([head] + kept)
    out = "%s octave %+d.sfz" % (os.path.splitext(path)[0], octaves)
    with open(out + ".tmp", "w", encoding="utf-8") as fp:
        fp.write(text)
    os.replace(out + ".tmp", out)
    return out


def _measured_octave(render, rate=44100):
    """How many octaves away from its key a note sounds, as a fraction, or None
    if it has no clear pitch. render(key, n) -> n samples."""
    found = []
    for key in (48, 60, 72):
        # An eighth of a second is left for the attack. A quarter of the rate is
        # plenty to tell octaves apart, and 16 times less work.
        x = render(key, 12800)[5512:]
        x = [sum(x[i:i + 4]) for i in range(0, len(x) - 3, 4)]
        size = 900
        mean = sum(x) / len(x)
        x = [v - mean for v in x]
        first = sum(v * v for v in x[:size])
        if first < 1e-6:
            continue
        likeness, moving = [], first
        for lag in range(1, 420):       # up to 11 kHz, down to 26 Hz
            moving += x[lag + size - 1] ** 2 - x[lag - 1] ** 2
            likeness.append(sum(a * b for a, b in zip(x, x[lag:lag + size])) /
                            math.sqrt(first * max(moving, 1e-9)))
        top = max(likeness[4:])
        if top < 0.85:
            continue
        for i in range(4, len(likeness) - 1):
            if likeness[i] >= 0.94 * top and likeness[i - 1] <= likeness[i] >= likeness[i + 1]:
                hz = rate / 4.0 / (i + 1)
                found.append(math.log(hz / (440.0 * 2 ** ((key - 69) / 12.0)), 2))
                break
    if len(found) < 2 or max(found) - min(found) > 0.15:
        return None
    return sorted(found)[len(found) // 2]


class _NoBus(object):
    """In place of a sampler's way into the audio engine: nothing is sent there."""
    live = False

    def __getattr__(self, name):
        return self if name == "board" else lambda *args, **kwargs: None


def suggested_shift(engine_class, instrument):
    """The octave shift that would bring a sound to its keys: 0 when it is there
    already, or when that cannot be told for certain."""
    def render(key, n):
        engine = engine_class()         # its own, so that nothing is heard
        bus, engine._bus = engine._bus, _NoBus()
        bus.close()
        engine.inst, engine.available = instrument, True
        engine._switch = instrument.sw_default
        engine.note_on(440.0 * 2 ** ((key - 69) / 12.0), velocity=100, key=key)
        left, right = [0.0] * n, [0.0] * n
        engine.render(left, right, n)
        return left
    away = _measured_octave(render)
    if away is None or abs(away - round(away)) > 0.12 or not 1 <= abs(round(away)) <= 3:
        return 0
    return -int(round(away))


class Library(object):
    """The sets the user has loaded, with the names of all that is in them, so
    that they can be listed and searched without opening any file."""

    def __init__(self, folder):
        self._file = os.path.join(folder, "soundsets.json")
        self.sets, self.favourites = [], []
        self.octaves = {}               # (set, item id) -> octaves the user moved it by
        try:
            with open(self._file, encoding="utf-8") as fp:
                data = json.load(fp)
            for s in data["sets"]:
                # only what has the shape we write; a list of names is no reason to fail
                if os.path.basename(s["path"]) is not None and all(
                        i["id"] and i["kind"] and isinstance(i["name"], str) for i in s["items"]):
                    self.sets.append(s)
            self.favourites = [tuple(f) for f in data.get("favourites", ()) if len(f) == 2]
            self.octaves = {(p, i): max(-3, min(3, int(n))) for p, i, n in data.get("octaves", ())}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass                # nothing loaded yet, or a damaged list

    def save(self):
        """Raises OSError if the disk refuses."""
        os.makedirs(os.path.dirname(self._file), exist_ok=True)
        with open(self._file + ".tmp", "w", encoding="utf-8") as fp:
            json.dump({"sets": self.sets, "favourites": self.favourites,
                       "octaves": [k + (n,) for k, n in self.octaves.items()]}, fp,
                      ensure_ascii=False)
        os.replace(self._file + ".tmp", self._file)

    def add(self, opened):
        """Remember an opened SoundSet, or bring its entry up to date."""
        entry = {"path": os.path.abspath(opened.path), "name": opened.name,
                 "format": opened.format_name, "items": [
                     {"id": i.id, "kind": i.kind, "name": i.name,
                      "problem": i.problem or "", "details": i.details or ""}
                     for i in opened.items]}
        for n, s in enumerate(self.sets):
            if _key(s["path"]) == _key(entry["path"]):
                self.sets[n] = entry
                break
        else:
            self.sets.append(entry)
        self.save()
        return entry

    def remove(self, entry):
        """Forget a set. Its files are the user's own and stay where they are."""
        self.sets = [s for s in self.sets if s is not entry]
        self.favourites = [f for f in self.favourites if f[0] != _key(entry["path"])]
        self.octaves = {k: n for k, n in self.octaves.items() if k[0] != _key(entry["path"])}
        self.save()

    def octave(self, entry, item):
        return self.octaves.get((_key(entry["path"]), item["id"]), 0)

    def set_octave(self, entry, item, octaves):
        self.octaves[_key(entry["path"]), item["id"]] = octaves
        self.save()

    def is_favourite(self, entry, item):
        return (_key(entry["path"]), item["id"]) in self.favourites

    def toggle_favourite(self, entry, item):
        mark = (_key(entry["path"]), item["id"])
        if mark in self.favourites:
            self.favourites.remove(mark)
        else:
            self.favourites.append(mark)
        self.save()
        return mark in self.favourites

    def search(self, words="", kind="", entry=None):
        """[(set, item)], favourites first, what cannot be used last, otherwise in
        the keyboard's own order. kind: "program", "kit", "style", "favourite" or "" for all."""
        words = words.lower().split()
        marks = set(self.favourites)
        first, rest, useless = [], [], []
        for s in ([entry] if entry is not None else self.sets):
            path = _key(s["path"])
            for item in s["items"]:
                marked = (path, item["id"]) in marks
                if kind and (not marked if kind == "favourite" else item["kind"] != kind):
                    continue
                text = "%s %s %s" % (item["name"], item["details"], s["name"])
                if words and not all(w in text.lower() for w in words):
                    continue
                (first if marked else useless if item["problem"] else rest).append((s, item))
        return first + rest + useless


class Worker(object):
    """Runs one long job at a time on a thread and speaks how far it is.

    post(fn) runs fn on the main thread; say(text) speaks."""

    def __init__(self, soundsets, post, say):
        self._sets, self._post, self._say = soundsets, post, say
        self._stop = threading.Event()
        self._opened = None         # the last set opened stays open, for the next item
        self.busy = False
        self.progress = None        # callable(fraction, text), on the main thread

    def start(self, work, done):
        """work(self) on the thread, then done(result, error) on the main thread.
        error is "" or a sentence; None when the user cancelled. False if busy."""
        if self.busy:
            return False
        self.busy = True
        self._stop = threading.Event()
        self._told, self._began = 0, time.monotonic()

        def run():
            result, error = None, ""
            try:
                result = work(self)
                if self._stop.is_set():
                    error = None
            except Exception as e:
                if self._stop.is_set() or getattr(e, "code", "") == "cancelled":
                    error = None
                elif isinstance(e, self._sets.SoundSetError):
                    error = str(e)
                else:
                    # Translators: a sound set could not be used; reason is technical
                    error = _("Something went wrong with these sounds: {reason}").format(
                        reason=e or type(e).__name__)

            def finish():
                self.busy = False
                if self._stop.is_set():
                    self.close()    # nobody is waiting for the file any more
                done(result, error)
            self._post(finish)
        threading.Thread(target=run, daemon=True).start()
        return True

    def cancel(self):
        self._stop.set()

    @property
    def cancelled(self):
        return self._stop.is_set()

    def _step(self, done, total, text=""):
        """How far a job is. Every quarter is spoken, once a job proves long."""
        part = max(0.0, min(1.0, done / float(total))) if total else 0.0
        quarter = int(part * 4)
        if quarter > self._told and quarter < 4:
            if time.monotonic() - self._began > 1.5:
                self._told = quarter
                # Translators: how far loading is
                self._say(_("{n} percent").format(n=quarter * 25))
        shown = self.progress
        if shown is not None:
            self._post(lambda: shown(part, text))

    # ---- for use inside work() ----
    def open(self, path):
        """The SoundSet at path, opened now or still open from the last job."""
        if self._opened is not None and _key(self._opened.path) == _key(path):
            return self._opened
        self.close()
        self._opened = self._sets.open(path, progress=self._step,
                                       cancelled=self._stop.is_set)
        return self._opened

    def item(self, path, item_id):
        """(set, item), or a SoundSetError the user can understand."""
        opened = self.open(path)
        item = opened.find(item_id)
        if item is None:
            # Translators: a sound that was in a set is no longer in its file
            raise self._sets.SoundSetError(_("That sound is no longer in the file."))
        if item.problem:
            raise self._sets.SoundSetError(item.problem)
        return opened, item

    def sfz(self, path, item_id, folder=None):
        """Convert a program or kit into an SFZ instrument and return its path."""
        opened, item = self.item(path, item_id)
        self._told, self._began = 0, time.monotonic()
        return opened.export_sfz(item, folder=folder, progress=self._step,
                                 cancelled=self._stop.is_set)

    def style(self, path, item_id):
        opened, item = self.item(path, item_id)
        return opened.style(item)

    def close(self):
        opened, self._opened = self._opened, None
        if opened is not None:
            try:
                opened.close()
            except Exception:
                pass


def chord_of(degrees):
    """(chord name for the style, drop the third?) that suits a maqam. A style
    knows major and minor only. Under a neutral third the third is left out: the
    melody has it, and either of theirs would grind against it."""
    third = min(degrees, key=lambda d: abs(d - 350))
    return ("min" if third < 340 else "maj"), 340 <= third <= 390


class StylePlayer(object):
    """Keeps a keyboard style playing until it is told to end.

    sink: note_on(channel info, key, cents, velocity) -> handle, note_off(handle)
    tempo(): beats a minute, asked again at every step, so tempo keys work
    harmony(): (root 0..11, cents, chord name, drop the third?)
    parts: "drums", "bass" (drums and bass) or "all"
    """

    def __init__(self, style, sink, tempo, harmony, parts="drums", on_end=None, stop=None):
        self.style, self.parts = style, parts
        self._sink, self._tempo, self._harmony = sink, tempo, harmony
        self._on_end = on_end
        self.error = None           # what broke, if the player had to give up
        # an empty section would be played over and over without ever waiting
        sections = [s for s in style.sections if s.length > 0]
        self.mains = [s for s in sections if s.kind == "main"] or sections[:1]
        self._main = 0
        self._queue = []            # sections to play before going back to the main one
        self._stop = stop or threading.Event()
        self._ending = False

    @property
    def section(self):
        return self.mains[self._main] if self.mains else None

    def _of(self, kind, letter=None):
        found = [s for s in self.style.sections if s.kind == kind and s.length > 0]
        for s in found:
            if s.letter == letter:
                return s
        return found[0] if found else None

    def start(self):
        if not self.mains:
            return False
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._stop.set()

    def next_part(self):
        """The next variation, with the fill that leads into it."""
        self._main = (self._main + 1) % len(self.mains)
        fill = self._of("fill", self.section.letter)
        self._queue = [fill] if fill is not None else []
        return self.section

    def finish(self):
        """Play the ending, then stop. False when the style has none."""
        ending = self._of("ending", self.section.letter if self.section else None)
        self._ending = True
        self._queue = [ending] if ending is not None else []
        return ending is not None

    def notes(self, section):
        """The notes of a section for the harmony now: [(beat, length, channel
        info, key, cents, velocity)]."""
        root, cents, chord, drop = self._harmony()
        channels = section.channels or self.style.channels
        out = []
        for beat, length, ch, key, vel in self.style.render(section, root=root, chord=chord):
            info = channels.get(ch) or self.style.channels.get(ch)
            if info is None or beat >= section.length:
                continue
            if not info.drums:
                if self.parts == "drums" or (self.parts == "bass" and info.part != "bass"):
                    continue
                if drop and (key - root) % 12 in (3, 4):
                    continue
            out.append((beat, min(length, section.length - beat), info, key,
                        0.0 if info.drums else cents, vel))
        out.sort(key=lambda n: n[0])
        return out

    def _run(self):
        ringing, count = [], 0          # heap of (end beat, count, handle)
        now, due = 0.0, time.perf_counter()

        def until(beat):
            """Wait for a beat. The tempo may change on the way."""
            nonlocal now, due
            while now < beat - 1e-9 and not self._stop.is_set():
                step = min(beat - now, 0.25)
                now += step
                due += step * 60.0 / max(20.0, float(self._tempo()))
                late = time.perf_counter() - due
                if late > 0.5:
                    due += late         # the computer slept: go on from here
                self._stop.wait(max(0.0, due - time.perf_counter()))

        def let_go(upto):
            while ringing and ringing[0][0] <= upto and not self._stop.is_set():
                until(ringing[0][0])
                self._quiet(heapq.heappop(ringing)[2])
        try:
            while not self._stop.is_set():
                if self._queue:
                    section = self._queue.pop(0)
                elif self._ending:
                    break
                else:
                    section = self.section
                start = now
                for beat, length, info, key, cents, vel in self.notes(section):
                    let_go(start + beat)
                    until(start + beat)
                    if self._stop.is_set():
                        break
                    handle = self._sink.note_on(info, key, cents, vel)
                    if handle is not None:
                        count += 1
                        heapq.heappush(ringing, (start + beat + max(0.02, length), count, handle))
                let_go(start + section.length)
                until(start + section.length)
        except Exception as e:
            self.error = e
        finally:
            for _end, _n, handle in ringing:
                self._quiet(handle)
            if self._on_end is not None:
                self._on_end(self)

    def _quiet(self, handle):
        try:
            self._sink.note_off(handle)
        except Exception:
            pass


def style_score(style, score_module, bpm=None, harmony=(0, 0.0, "maj", False)):
    """The whole style as a Score, its sections one after another and each
    channel a track, for the studio. Returns (score, [(beat, section name)])."""
    score = score_module.Score()
    score.set_tempo(float(bpm or style.tempo))
    tpq = score.ticks_per_quarter
    try:
        score.time_signatures[0].numerator = int(style.meter[0])
        score.time_signatures[0].denominator = int(style.meter[1])
    except (AttributeError, IndexError):
        pass
    player = StylePlayer(style, None, None, lambda: harmony, parts="all")
    tracks, marks, at = {}, [], 0.0
    for section in style.sections:
        if section.length <= 0:
            continue
        marks.append((at, section.name))
        for beat, length, info, key, cents, vel in player.notes(section):
            t = tracks.get(info.ch)
            if t is None:
                t = tracks[info.ch] = score.new_track(name=info.name, program=info.program,
                                                      channel=9 if info.drums else info.ch % 9)
                t.sound = getattr(style, "sounds", {}).get(getattr(info, "item", ""), "")
                t.is_percussion = bool(info.drums)
            t.add(score_module.Note(key, int(round((at + beat) * tpq)),
                                    max(1, int(round(length * tpq))), vel, cents,
                                    9 if info.drums else info.ch % 9))
        at += section.length
    return score, marks


class SamplerGroup(object):
    """Every sampled instrument that may sound now, behind the one hook a sound
    output has for them: the one on the keys, those of the layers, a preview."""

    def __init__(self):
        self._engines = {}          # path of the .sfz -> SFZEngine

    def render(self, left, right, n):
        for engine in list(self._engines.values()):
            engine.render(left, right, n)

    def get(self, path):
        return self._engines.get(_key(path)) if path else None

    def add(self, path, engine):
        # a new dict, so that render never meets one that is changing
        self._engines = dict(self._engines, **{_key(path): engine})

    def keep_only(self, paths):
        """Let go of the instruments nobody uses: each holds its samples in memory."""
        paths = set(_key(p) for p in paths if p)
        self._engines = {p: e for p, e in self._engines.items() if p in paths}

    def stop_all(self):
        for engine in list(self._engines.values()):
            engine.stop_all()


class LayerEngine(object):
    """A player engine in which some parts have a sampled instrument. All else
    goes to `base`, the engine that would have played the score alone."""

    FIRST = 1000                    # programs from here on are sampled parts

    def __init__(self, base, samplers):
        self.base, self._samplers = base, samplers

    @classmethod
    def dress(cls, score, base, group, copy_score):
        """(score, engine) to play, with every part that names a sound in the
        group given a program of its own."""
        samplers = {}
        for n, t in enumerate(score.tracks):
            sampler = group.get(getattr(t, "sound", ""))
            if sampler is not None:
                samplers[n] = sampler
        if not samplers:
            return score, base
        dressed = copy_score(score)
        for n in samplers:
            t = dressed.tracks[n]
            t.program = cls.FIRST + n
            # a sampled kit has its drums on its keys, so it plays like the rest
            t.is_percussion, t.channel = False, 0
            for note in t.notes:
                if getattr(note, "channel", None) == 9:
                    note.channel = 0
        return dressed, cls(base, {cls.FIRST + n: s for n, s in samplers.items()})

    def __getattr__(self, name):
        return getattr(self.base, name)

    def set_program(self, program):
        if program < self.FIRST and hasattr(self.base, "set_program"):
            self.base.set_program(program)

    def prewarm_program(self, program, *args, **kwargs):
        warm = getattr(self.base, "prewarm_program", None)
        if program < self.FIRST and warm is not None:
            return warm(program, *args, **kwargs)

    def note_on(self, freq, velocity=100, program=None, bank=None, pan=None):
        sampler = self._samplers.get(program)
        if sampler is not None:
            return ("sampled", sampler, sampler.note_on(freq, velocity=velocity))
        return self.base.note_on(freq, velocity, program=program, bank=bank, pan=pan)

    def note_off(self, handle):
        if isinstance(handle, tuple) and len(handle) == 3 and handle[0] == "sampled":
            handle[1].note_off(handle[2])
        else:
            self.base.note_off(handle)


def base_engine(engine):
    return engine.base if isinstance(engine, LayerEngine) else engine


class StyleSink(object):
    """Plays a style's notes, tuned by the cent: on the sounds of its own set
    where it has them, and on a General MIDI engine otherwise."""

    def __init__(self, engine, volume, a4, samplers=None):
        self._engine, self._volume, self._a4 = engine, volume, a4
        self._samplers = samplers or {}     # id of an item of the set -> SFZEngine

    def note_on(self, info, key, cents, vel):
        part = 100 if info.volume is None else info.volume
        vel = int(max(1, min(127, vel * part / 100.0 * self._volume() / 0.7)))
        freq = self._a4 * 2 ** ((key - 69 + cents / 100.0) / 12.0)
        sampler = self._samplers.get(getattr(info, "item", ""))
        if sampler is not None:
            return ("sampled", sampler, sampler.note_on(freq, velocity=vel, key=key))
        if info.drums:
            self._engine.play_drum(key, velocity=vel)
            return None             # a drum ends by itself
        return self._engine.note_on(freq, velocity=vel, program=info.program,
                                    pan=max(-1.0, min(1.0, (info.pan - 64) / 63.0)))

    def note_off(self, handle):
        if isinstance(handle, tuple) and len(handle) == 3 and handle[0] == "sampled":
            handle[1].note_off(handle[2])
        else:
            self._engine.note_off(handle)


class Sounds(object):
    """What the "Load sounds" window can do, for the running add-on."""

    def __init__(self, plugin, soundsets, sfz, folder, post, say):
        self._plugin, self.soundsets, self._sfz = plugin, soundsets, sfz
        self._folder = os.path.join(folder, "sounds")
        soundsets.set_cache_folder(os.path.join(folder, "soundcache"))
        self.library = Library(folder)
        self.worker = Worker(soundsets, post, say)
        self._post, self._say = post, say
        self._preview = threading.Event()   # set to end what is being heard
        self._preview.set()
        self._suggested = {}            # (set, item id) -> octave shift, measured once

    # ---- jobs: each calls done(result, error) on the main thread ----
    def load(self, path, done):
        """Open a file or folder and remember it. result: (library entry, warnings)."""
        def work(w):
            w.close()               # it may have changed since it was last open
            opened = w.open(path)
            return self.library.add(opened), list(opened.warnings)
        return self.worker.start(work, done)

    def _engine(self, w, entry, item):
        """(path, SFZEngine) of a program or kit, ready to play."""
        path = w.sfz(entry["path"], item["id"])
        if item.get("kind") == "program":
            path = shifted_sfz(path, self.library.octave(entry, item))
        engine = self._plugin._samplers.get(path)
        if engine is None:
            engine = self._sfz.SFZEngine()
            if not engine.load(path):
                raise RuntimeError(engine.error)
        return path, engine

    def _style(self, w, entry, item, folder=None, play=True):
        """A Style with .sounds {item id: .sfz} for the parts made for a sound of
        the same set. A sound that fails is left to General MIDI."""
        style = w.style(entry["path"], item["id"])
        style.sounds = {}
        wanted = set()
        for channels in [style.channels] + [s.channels for s in style.sections]:
            wanted.update(getattr(c, "item", "") for c in channels.values())
        for sound in sorted(wanted - {""}):
            try:
                if play:
                    path, engine = self._engine(w, entry, {"id": sound})
                    style.sounds[sound] = path
                    self._plugin._add_sampler(path, engine, list(style.sounds.values()))
                else:
                    style.sounds[sound] = w.sfz(entry["path"], sound, folder=folder)
            except Exception:
                if w.cancelled:
                    raise
        return style

    def suggestion(self, entry, item, engine):
        """The octave shift to offer for a sound just loaded, or 0. Never applied
        by itself. A sound the user has already moved is left alone."""
        mark = (_key(entry["path"]), item["id"])
        if item["kind"] != "program" or mark in self.library.octaves:
            return 0
        if mark not in self._suggested:
            self._suggested[mark] = suggested_shift(self._sfz.SFZEngine, engine.inst)
        return self._suggested[mark]

    def use(self, entry, item, done):
        """Put a program or kit on the keyboard, or make a style the rhythm."""
        def work(w):
            if item["kind"] == "style":
                return self._style(w, entry, item)
            path, engine = self._engine(w, entry, item)
            self._plugin._use_sampler(engine, path, item["name"], item["kind"] == "kit")
            return self.suggestion(entry, item, engine)
        return self.worker.start(work, done)

    def give_layer(self, index, entry, item, done):
        def work(w):
            path, engine = self._engine(w, entry, item)
            self._plugin._give_layer_sound(index, path, engine, item["name"])
            return self.suggestion(entry, item, engine)
        return self.worker.start(work, done)

    def for_studio(self, entry, item, done):
        """result: the .sfz of a program, or the Style. The files go to a folder
        that lasts, because projects point at them."""
        def work(w):
            folder = os.path.join(self._folder, "".join(
                c if c.isalnum() or c in " -_" else "_" for c in entry["name"]).strip() or "_")
            os.makedirs(folder, exist_ok=True)
            if item["kind"] == "style":
                return self._style(w, entry, item, folder, play=False)
            path = w.sfz(entry["path"], item["id"], folder=folder)
            return shifted_sfz(path, self.library.octave(entry, item)
                               if item["kind"] == "program" else 0)
        return self.worker.start(work, done)

    def preview(self, entry, item, done):
        """Hear it without putting it anywhere: five notes of the maqam, four
        drums, or a style's main part until something else is done."""
        self.stop_preview()
        if self.worker.busy:
            return False
        stop = self._preview = threading.Event()

        def work(w):
            if item["kind"] == "style":
                style = self._style(w, entry, item)
                player = self._plugin._style_player(style, "all", stop,
                                                    tempo=lambda: style.tempo)
                if not player.start():
                    raise self.soundsets.SoundSetError(_("This style has no notes."))
                return
            path, engine = self._engine(w, entry, item)
            self._plugin._add_sampler(path, engine)
            if stop.is_set():
                return
            if item["kind"] == "kit":
                notes = [(440.0 * 2 ** ((k - 69) / 12.0), k) for k in (36, 38, 42, 46, 36, 38)]
            else:
                notes = [(f, None) for f in self._plugin._phrase_for_preview()]
            threading.Thread(target=self._play, args=(engine, notes, stop),
                             daemon=True).start()
            return self.suggestion(entry, item, engine)

        def finished(result, error):
            if error != "":
                stop.set()
            done(result, error)
        return self.worker.start(work, finished)

    @staticmethod
    def _play(engine, notes, stop):
        for freq, key in notes:
            if stop.is_set():
                return
            handle = engine.note_on(freq, velocity=96, key=key)
            stop.wait(0.35)
            engine.note_off(handle)
        stop.set()

    @property
    def previewing(self):
        return not self._preview.is_set()

    def stop_preview(self):
        self._preview.set()

    def close(self):
        self.stop_preview()
        self.worker.cancel()
        if not self.worker.busy:
            self.worker.close()
