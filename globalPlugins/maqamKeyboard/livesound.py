# -*- coding: UTF-8 -*-
"""The live keyboard's sounds played by the audio engine instead of by Python.

mixer.py, sfengine.py, sfzengine.py and fluidengine.py go on deciding everything
about a note: the sample, the pitch, the level. When the engine is there they
hand the finished voice to it (engine/src/dsp/liveboard.cpp holds the same
formulas) and Python renders nothing. That takes the queue from 50 to 116
milliseconds down to a few, because it no longer has to outlast Python's pauses.
When the engine is missing or stops they simply play themselves again, held
notes included.

    board()                 the one Board of this process
    board().start(link)     look for the engine in the background; returns at once
    board().hold(True)      the keyboard is on: keep the sound device open
    board().live            True while notes go to the engine
    board().shutdown()

Each of the four engines owns a Bus. bus.live says where its notes go. The
threads: notes come from any thread, everything slow happens on the board's own.
"""

import itertools
import os
import sys
import tempfile
import threading
import time
import types
import weakref

try:
    from logHandler import log
except Exception:
    import logging
    log = logging.getLogger("maqamusic")

MIXER, FONT, GUEST, FLUID = 0, 1, 2, 3
# The device stays open this long after the last note with the keyboard off:
# opening takes a moment, but a sound card kept awake costs battery.
IDLE_SECONDS = 90.0
HELD_MAX = 256

_now_ns = time.perf_counter_ns          # the clock the engine reads too


class RemoteVoice(object):
    """What a note sounding in the engine is to the rest of the add-on. Stands in
    for mixer.Voice and _SFVoice as a handle."""
    __slots__ = ("bus", "id", "local", "_build", "_no_bend", "released", "_mates",
                 "_stolen", "is_perc", "__weakref__")

    def __init__(self, bus, number, build):
        self.bus, self.id = bus, number
        self.local = None           # the Python voice, should the engine go away
        self._build = build
        self._no_bend = False
        self.released = False
        self._mates = (self,)
        self._stolen = self.is_perc = False

    @property
    def no_bend(self):
        return self._no_bend

    @no_bend.setter
    def no_bend(self, value):
        self._no_bend = bool(value)
        if self.local is not None:
            self.local.no_bend = self._no_bend
        elif value:
            self.bus.send({"o": "n", "v": self.id})

    def set_bend(self, semitones):
        if self.local is not None:
            self.local.set_bend(semitones)

    def begin_release(self):
        self.released = True
        self.bus._held.pop(self.id, None)
        if self.local is not None:
            self.local.begin_release()
        else:
            self.bus.send({"o": "r", "v": self.id})

    def choke(self):
        self.released = True
        self.bus._held.pop(self.id, None)
        if self.local is not None:
            getattr(self.local, "choke", self.local.begin_release)()
        else:
            self.bus.send({"o": "c", "v": self.id})

    def come_home(self):
        """The engine is gone: the Python voice for a note still held, or None."""
        if self.released or self._build is None:
            return None
        v = self._build()
        v.no_bend = self._no_bend
        self.local = v
        return v


class Bus(object):
    """One engine's way into the board. `owner` answers live_state() with its
    settings, live_banks() with the samples it plays from, live_adopt(voices)
    when notes come back, and live_changed(on)."""

    def __init__(self, board, owner, kind):
        self.board, self.kind = board, kind
        self._owner = weakref.ref(owner)
        self.id = next(board._numbers)
        self.live = False
        self._held = {}             # id -> RemoteVoice, notes only a release ends
        self._banks = {}            # id(sample array) -> (bank number, array)
        self._rack = None
        self._rack_sent = None

    def send(self, op):
        if not self.live:
            return False
        op["b"] = self.id
        return self.board.send(op)

    def _new(self, build, held):
        v = RemoteVoice(self, next(self.board._voices), build)
        if held:
            if len(self._held) >= HELD_MAX:
                self._held.pop(next(iter(self._held)), None)
            self._held[v.id] = v
        return v

    # -- notes ---------------------------------------------------------------
    def tone(self, args, partials, bend, build):
        """args: freq decay sustain noise amp loop attack breath bright detune
        swell vibrato vibDepth pan. A RemoteVoice, or None: play it yourself."""
        if not self.live:
            return None
        v = self._new(build, bool(args[5]))
        op = {"o": "m", "v": v.id, "a": args, "pt": partials, "t": _now_ns()}
        if bend:
            op["x"] = bend
        return v if self.send(op) else self._forget(v)

    def samples(self, voices, perc=False, drum_key=None, bend=0.0, timed=False):
        """voices: the _SFVoice of one note. A RemoteVoice, or None."""
        if not self.live or not voices:
            return None
        rows = []
        for s in voices[:8]:
            bank = self._banks.get(id(s.data))
            if bank is None:
                return None         # not loaded there yet
            group = s._choke_group
            if isinstance(group, tuple):
                group = 1000 + int(group[1])
            rows.append([s.pos, s.data_end, s.loop_start, s.loop_end, s.loop_mode,
                         s.ratio_base, s.gainL, s.gainR, s.atk, s.hold_s, s._dec_mult,
                         s.sus, s._rel_mult, s._delay, s._lp_a if s._lp_on else 0,
                         1 if s._rel_pending else 0, -1 if group is None else group,
                         bank[0]])
        first = voices[0]
        held = not perc and any(s.looping for s in voices)
        v = self._new((lambda: _Group(voices)) if held else None, held)
        v.is_perc = perc
        op = {"o": "s", "v": v.id, "vs": rows, "t": _now_ns()}
        if perc:
            op["p"] = 1
            op["d"] = -1 if drum_key is None else drum_key
        elif first.no_bend:
            op["x"] = 0.0
        elif bend:
            op["x"] = bend
        if timed:
            op["f"] = 1
        return v if self.send(op) else self._forget(v)

    def drum(self, voice, drum_key, choke, timed=False):
        """A _SynthDrumVoice."""
        if not self.live:
            return None
        v = self._new(None, False)
        v.is_perc = True
        op = {"o": "y", "v": v.id, "d": int(drum_key), "c": -1 if choke is None else choke,
              "a": [voice._decay_k, voice._amp, voice._noise_amt, voice._rng & 0xFFFFFFFF],
              "pt": [[p[0], p[2]] for p in voice._partials], "t": _now_ns()}
        if timed:
            op["f"] = 1
        return v if self.send(op) else self._forget(v)

    def _forget(self, v):
        self._held.pop(v.id, None)
        return None

    def bend(self, semitones):
        self.send({"o": "w", "x": float(semitones)})

    def stop(self):
        self._held.clear()
        self.send({"o": "x"})

    # -- settings --------------------------------------------------------------
    def push(self):
        """Tell the engine the owner's settings as they are now."""
        owner = self._owner()
        if owner is not None and self.live:
            self.send(dict(owner.live_state(), o="set"))

    def set_rack(self, rack):
        self._rack = rack
        self._rack_sent = None
        self.check_rack()
        self.board._wake.set()

    def check_rack(self):
        """The rack is changed in place by whoever edits it, so it is compared."""
        if not self.live:
            return
        now = rack_settings(self._rack)
        if now != self._rack_sent:
            if self.send({"o": "rack", "rack": now}):
                self._rack_sent = now

    # -- coming and going (board thread) -----------------------------------------
    def _attach(self, request):
        owner = self._owner()
        if owner is None:
            return
        if self.kind == FLUID:
            self.live = True
            try:
                owner.live_changed(True)
            except Exception:
                self.live = False
                raise
            return
        request({"o": "bus", "b": self.id, "kind": self.kind})
        for data, where in owner.live_banks():
            self._load(request, data, where)
        self.live = True
        self.push()
        self._rack_sent = None
        self.check_rack()
        if self.kind == GUEST:
            self.board._seat(self)
        elif self.board._host is self:
            self.board.set_host(self)
        owner.live_changed(True)

    def _load(self, request, data, where):
        """where: (path, byte offset) of the same samples in a file, or None."""
        if id(data) in self._banks:
            return
        number = next(self.board._numbers)
        temp = None
        try:
            if where is None:
                fd, temp = tempfile.mkstemp(prefix="maqamusic-", suffix=".pcm")
                with os.fdopen(fd, "wb") as f:
                    data.tofile(f)
                where = (temp, 0)
            request({"o": "bank", "k": number, "path": where[0], "at": where[1], "n": len(data)})
        finally:
            if temp:
                try:
                    os.unlink(temp)
                except OSError:
                    pass
        self._banks[id(data)] = (number, data)      # holding it keeps the id unique

    def _lose(self):
        """The engine is gone. Whoever is still held sounds here again."""
        was, self.live = self.live, False
        self._banks = {}
        held, self._held = list(self._held.values()), {}
        owner = self._owner()
        if not was or owner is None:
            return
        try:
            owner.live_adopt([v for v in (h.come_home() for h in held) if v is not None])
            owner.live_changed(False)
        except Exception:
            log.error("Maqamusic: a held note was lost", exc_info=True)

    def close(self):
        if self.live:
            for number, _data in self._banks.values():
                self.board.send({"o": "unbank", "k": number})
            self.send({"o": "bye"})
        self.live = False
        self._held.clear()
        self._banks = {}
        self.board._buses.discard(self)


class _Group(object):
    """The Python voices of one note, released together."""

    def __init__(self, voices):
        self.voices = voices

    @property
    def no_bend(self):
        return all(v.no_bend for v in self.voices)

    @no_bend.setter
    def no_bend(self, value):
        for v in self.voices:
            v.no_bend = value

    def set_bend(self, semitones):
        for v in self.voices:
            v.set_bend(semitones)

    def begin_release(self):
        for v in self.voices:
            v.begin_release()

    def choke(self):
        for v in self.voices:
            v.choke()


def rack_settings(rack):
    """An fx.Rack as the engine reads it (engine/src/dsp/liverack.h), or None."""
    if rack is None or not rack.enabled or not rack.has_any():
        return None

    def coefs(b):
        return [b.b0, b.b1, b.b2, b.a1, b.a2]
    out = {}
    for name, u in rack.units.items():
        if not getattr(u, "enabled", False):
            continue
        if name == "gate":
            d = {"thr": 10.0 ** (u.threshold_db / 20.0), "att": u._att, "rel": u._rel}
        elif name == "eq":
            d = {"s": [coefs(b) for b in u._sections]}
        elif name in ("compressor", "limiter"):
            d = {"thr": u.threshold_db, "ratio": u.ratio, "knee": u.knee_db,
                 "makeup": u.makeup_db, "att": u._att, "rel": u._rel}
            if name == "limiter":
                d["ceiling"] = getattr(u, "ceiling", 1.0)
        elif name == "saturator":
            d = {"drive": u.drive, "mode": u.MODES.index(u.mode), "mix": u.mix, "bits": u.bits}
        elif name == "phaser":
            d = {"rate": u.rate_hz, "depth": u.depth, "fb": u.feedback, "mix": u.mix,
                 "lo": u.low_hz, "hi": u.high_hz, "stages": u.stages}
        elif name == "modulated":
            d = {"base": u.base_ms, "depth": u.depth_ms, "rate": u.rate_hz,
                 "fb": u.feedback, "mix": u.mix}
        elif name == "delay":
            d = {"time": u.time_ms, "fb": u.feedback, "mix": u.mix, "damp": coefs(u._damp)}
        elif name == "tremolo":
            d = {"rate": u.rate_hz, "depth": u.depth, "square": int(u.shape == "square")}
        elif name == "autopan":
            d = {"rate": u.rate_hz, "depth": u.depth}
        elif name == "width":
            d = {"width": u.width}
        else:
            continue
        d["on"] = 1
        out[name] = d
    return out or None


class Board(object):
    def __init__(self):
        self.live = False
        self.link = None
        self.device = {}                # the engine's last word about the device
        self.device_params = lambda: {}  # what to open it with; latency.py sets this
        self.on_event = None            # fn(name, data): device.tuned, .changed, .lost ...
        self.last_error = ""
        self.no_device = False          # the last try found no device that opens
        self._numbers = itertools.count(1)
        self._voices = itertools.count(1)
        self._buses = set()
        self._waiting = []              # buses and jobs for the thread
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self._closing = False
        self._wanted = False            # someone asked for the device
        self._held = False
        self._last_note = 0.0
        self._host = None               # the FONT bus that sampled instruments play into
        self._up = False                # the engine answers
        self._lost_at = None
        self._retry_at = 0.0
        self._switch = None

    # -- for everybody ---------------------------------------------------------
    def bus(self, owner, kind):
        b = Bus(self, owner, kind)
        self._buses.add(b)
        self._post(b)
        return b

    def send(self, op):
        link = self.link
        if link is None or not self._up:
            return False
        self._last_note = time.monotonic()
        return link.notify("live.board", op)

    def start(self, link):
        with self._lock:
            if self.link is not None or self._closing:
                return
            self.link = link
        link.add_listener(self._event)
        self._thread = threading.Thread(target=self._run, daemon=True, name="maqamLiveSound")
        self._thread.start()

    def hold(self, on):
        """The keyboard was switched on or off."""
        self._held = bool(on)
        self._last_note = time.monotonic()
        if on:
            self._wanted = True
            # Another thread may keep Python to itself for this long. The usual
            # 5 ms is as much as everything else between key and sound together.
            if self._switch is None:
                self._switch = sys.getswitchinterval()
                sys.setswitchinterval(min(self._switch, 0.001))
        elif self._switch is not None:
            sys.setswitchinterval(self._switch)
            self._switch = None
        self._wake.set()

    def want(self):
        """A note is about to sound: open the device if it is closed."""
        self._last_note = time.monotonic()
        if not self.live and not self._wanted:
            self._wanted = True
            self._wake.set()

    def reopen(self):
        """The latency setting changed."""
        self._post("reopen")

    def set_host(self, bus):
        self._host = bus
        for b in list(self._buses):
            if b.kind == GUEST and b.live:
                self._seat(b)

    def load(self, bus):
        """A bus got new samples (another instrument): load them there."""
        self._post(bus)

    def shutdown(self):
        self._closing = True
        self.hold(False)
        self._wake.set()
        if self.link is not None:
            self.link.remove_listener(self._event)
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(1.0)
        self.live = self._up = False
        for b in list(self._buses):
            b.live = False

    # -- inside ------------------------------------------------------------------
    def _seat(self, guest):
        host = self._host
        if host is not None and host.live:
            guest.send({"o": "into", "p": host.id})

    def _post(self, job):
        with self._lock:
            self._waiting.append(job)
        self._wake.set()

    def _request(self, op, timeout=60.0):
        return self.link.request("live.board", op, timeout=timeout).wait(timeout)

    def fluid(self, bus, lib, font, gain, channels):
        """A FluidSynth of its own for the bus, in the engine. Its presets, as a
        set of (bank, program). Board thread or any other that may wait."""
        r = self._request({"o": "fluid", "b": bus.id, "lib": lib, "font": font,
                           "gain": gain, "channels": channels})
        return set((int(a), int(b)) for a, b in r.get("presets", ()))

    def _event(self, name, data):
        """On the link's reader thread."""
        if name == "engine.down":
            self._up = False
            self._drop()
            self._wake.set()
        elif name == "engine.up":
            self._wake.set()
        elif name == "device.lost":
            self._lost_at = time.monotonic()
            self._wake.set()
        elif name in ("device.recovered", "device.tuned", "device.changed"):
            self.device = dict(data)
            self._lost_at = None
            self._wake.set()
        if name.startswith("device.") and self.on_event is not None:
            try:
                self.on_event(name, dict(data))
            except Exception:
                log.error("Maqamusic: device news", exc_info=True)

    def _drop(self):
        """Everybody plays for himself again. Any thread."""
        self.live = False
        if self._up:                        # it still runs, so it must fall silent
            for b in list(self._buses):
                if b.live and b.kind != FLUID:
                    self.link.notify("live.board", {"o": "x", "b": b.id})
        for b in list(self._buses):
            b._lose()

    def _run(self):
        while not self._closing:
            racks = any(b._rack is not None for b in list(self._buses))
            self._wake.wait(0.25 if racks and self.live else
                            1.0 if self._wanted or self.live else None)
            self._wake.clear()
            if self._closing:
                return
            try:
                self._step()
            except Exception as e:
                self.last_error = str(e)
                log.debug("Maqamusic: live sound: %s" % e)
                self._retry_at = time.monotonic() + 5.0
                if self.live or self._up:
                    self._drop()

    def _step(self):
        now = time.monotonic()
        # While nothing is live there is nothing to do for them: opening attaches all.
        with self._lock:
            jobs, self._waiting = self._waiting, []
        if self.live and self._lost_at is not None and now - self._lost_at > 1.5:
            self._drop()                    # no device there; perhaps Python finds one
        if self.live and not self._held and now - self._last_note > IDLE_SECONDS:
            if self._in_use():
                self._last_note = now
            else:
                self._rest()
        if not self.live:
            if not self._wanted or now < self._retry_at or self.link is None:
                return
            if not self.link.ready:
                self._up = False
                self._retry_at = now + 2.0
                self.link.ensure_started(lambda ok, _m: self._came(ok))
                return
            if self._lost_at is not None:
                return
            self._open()
            return
        for j in jobs:
            if j == "reopen":
                self.device = self.link.request("device.open", self.device_params()).wait(15.0)
            elif j in self._buses:
                if not j.live:
                    j._attach(self._request)
                elif j.kind != FLUID:
                    owner = j._owner()
                    for data, where in (owner.live_banks() if owner is not None else ()):
                        j._load(self._request, data, where)
        for b in list(self._buses):
            if b._owner() is None:
                b.close()
            elif b._rack is not None:
                b.check_rack()

    def _came(self, ok):
        self._retry_at = 0.0 if ok else time.monotonic() + 30.0
        self._wake.set()

    def _open(self):
        status = self.link.request("device.status", {}).wait(5.0)
        if not status.get("open"):          # the studio may have opened it already
            self.no_device = True
            status = self.link.request("device.open", self.device_params()).wait(15.0)
        self.no_device = False
        self.device = status
        self._up = True
        for b in list(self._buses):
            if not b.live:
                try:
                    b._attach(self._request)
                except Exception as e:      # one bad font must not hold up the rest
                    self.last_error = str(e)
                    log.warning("Maqamusic: %s" % e)
        self._last_note = time.monotonic()
        self.live = True

    def _in_use(self):
        """Is anything still sounding, or does the studio need the device?"""
        for b in list(self._buses):
            busy = getattr(b._owner(), "live_busy", None)
            if b._held or (b.live and busy is not None and busy()):
                return True
        try:
            if self.link.request("live.board", {"o": "stat"}).wait(5.0).get("voices"):
                return True
            return self.link.request("transport.status", {}).wait(5.0).get("state") != "stopped"
        except Exception:
            return True

    def _rest(self):
        """Nobody plays: let the sound card sleep. The next note starts in Python
        while the device opens again."""
        self._wanted = False
        self._drop()
        for b in list(self._buses):
            self.link.notify("live.board", {"o": "bye", "b": b.id})
        self.link.request("device.close", {}).wait(5.0)
        self.device = {}


def board():
    """Kept in sys.modules, because some of the add-on's modules are imported by
    their bare name and others as part of the package: two copies of this file,
    but only one board."""
    home = sys.modules.get("_maqamusic_live")
    if home is None:
        home = sys.modules["_maqamusic_live"] = types.ModuleType("_maqamusic_live")
    if getattr(home, "board", None) is None or home.board._closing:
        home.board = Board()
    return home.board
