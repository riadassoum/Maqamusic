# -*- coding: UTF-8 -*-
"""enginelink.py: the add-on's connection to maqamengine.exe.

The engine is a separate process, so a crashing plug-in or a stuck sound driver
can never hurt the screen reader. This module starts it, talks to it, notices
when it dies, starts it again and lets the studio put everything back.

SMALL API FOR THE LIVE KEYBOARD (never blocks, never raises)
    link = get_link()                      the shared link; starts nothing
    engine_path()                          path of the engine, or None
    link.ready                             True while the engine answers
    link.ensure_started(callback=None)     returns at once; callback(ok, message)
    link.live_track                        track id live notes go to, or None
    link.open_live_track(desc, callback)   a track "live" with one instrument
    voice = link.note_on(key, cents, vel, track=None)     vel 0..1; 0 = not sent
    link.note_off(voice)
    link.bend(semitones, track=None)
    link.cc(number, value, track=None)     value 0..1
    link.panic()
    link.add_listener(fn) / remove_listener(fn)   fn(event_name, data)
    shutdown()                             call once when the add-on ends

FOR THE STUDIO
    link.request(method, params, callback=None) -> Reply
        callback(ok, result_or_EngineError)
    reply.wait(seconds)                    blocking; never on the GUI thread
    link.job(method, params, progress, done)      long work answered by events
    link.set_restore(fn)                   fn(link) refills a restarted engine

Threads: callbacks and listeners run on the reader thread. Whoever touches the
GUI from one must hand the work over first (wx.CallAfter).

Extra events made here: "live.played" {track, voice, key, cents,
vel} on every live note, "engine.up", "engine.down" {expected, reason,
restarting} and "engine.failed" {reason} when restarting was given up.
"""

import collections
import itertools
import json
import mmap
import os
import subprocess
import sys
import threading
import time
import types

try:
    from . import sayreasons
except ImportError:
    import sayreasons

try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s

PROTOCOL = 1
START_TIMEOUT = 15.0
# A request may load a heavy plug-in, so this is generous. Past it the engine
# is considered stuck, and only killing it gives the user a studio back.
STUCK_AFTER = 90.0
# Three crashes in a minute means something in the project kills it every time.
MAX_CRASHES = 3
CRASH_WINDOW = 60.0


def _stopped():
    # Translators: spoken when the separate audio program ended unexpectedly.
    return _("The audio engine stopped.")


def _not_running():
    # Translators: spoken when an action needs the audio program and it is off.
    return _("The audio engine is not running.")


class EngineError(Exception):
    """A request the engine refused, or could not answer. str() is a sentence
    fit to speak; `code` is for programs."""

    def __init__(self, message, code="error"):
        Exception.__init__(self, message)
        self.code = code


def engine_path():
    """The engine to run: MAQAM_ENGINE (development) or the shipped one."""
    env = os.environ.get("MAQAM_ENGINE")
    if env:
        return env if os.path.isfile(env) else None
    here = os.path.dirname(os.path.abspath(__file__))
    name = "maqamengine.exe" if os.name == "nt" else "maqamengine"
    path = os.path.join(here, "engine", name)
    return path if os.path.isfile(path) else None


class Reply(object):
    """The answer to one request, now or later."""

    def __init__(self, method, callback=None, timeout=None):
        self.method = method
        self.sent = time.monotonic()
        self.timeout = timeout or STUCK_AFTER
        self.result = None
        self.error = None
        self._callback = callback
        self._done = threading.Event()

    @property
    def done(self):
        return self._done.is_set()

    def wait(self, timeout=10.0):
        """The result, or raises EngineError."""
        if not self._done.wait(timeout):
            # Translators: an audio engine problem, spoken as a sentence.
            raise EngineError(_("The audio engine did not answer in time."), "timeout")
        if self.error is not None:
            raise self.error
        return self.result

    def _finish(self, result=None, error=None):
        if self._done.is_set():
            return
        self.result = result
        self.error = error
        self._done.set()
        if self._callback is not None:
            try:
                if error is None:
                    self._callback(True, result)
                else:
                    self._callback(False, error)
            except Exception:
                _log_exception("engine callback for %s" % self.method)


def _log_exception(what):
    try:
        from logHandler import log
        log.exception("Maqamusic: %s" % what)
    except Exception:
        import traceback
        sys.stderr.write("Maqamusic: %s\n%s\n" % (what, traceback.format_exc()))


class _Ring(object):
    """The writing end of the memory shared with the engine (io/ring.h). A live
    note goes through here because the pipe needs a second thread, which must be
    scheduled and get Python's lock first: up to several milliseconds whenever
    NVDA is busy. put() takes microseconds and never waits for the engine."""
    SIZE = 1 << 16

    def __init__(self):
        name = "maqamusic-%d-%s" % (os.getpid(), os.urandom(6).hex())
        self._path = self._signal = None
        if os.name == "nt":
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateEventW.restype = ctypes.c_void_p
            k.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
            k.SetEvent.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
            name = "Local\\" + name
            self._event = k.CreateEventW(None, False, False, name + "-event")
            if not self._event:
                raise OSError("no event")
            self._map = mmap.mmap(-1, self.SIZE + 256, tagname=name)
            self._signal, self._kernel = k.SetEvent, k
            self.name = name
        else:
            import tempfile
            fd, self._path = tempfile.mkstemp(prefix=name)
            os.ftruncate(fd, self.SIZE + 256)
            self._map = mmap.mmap(fd, self.SIZE + 256)
            os.close(fd)
            self.name = self._path
        self._bytes = memoryview(self._map)
        self._words = self._bytes.cast("Q")     # stored in one go, unlike struct's "<Q"
        self._words[16] = self.SIZE
        self._head = 0
        self._lock = threading.Lock()

    def put(self, data):
        """False when there is no room: the engine is not reading."""
        record = len(data).to_bytes(4, "little") + data
        n = len(record)
        with self._lock:
            if self._words is None or self._head - self._words[8] + n > self.SIZE:
                return False
            at = self._head & (self.SIZE - 1)
            first = min(n, self.SIZE - at)
            self._bytes[256 + at:256 + at + first] = record[:first]
            if first < n:
                self._bytes[256:256 + n - first] = record[first:]
            self._head += n
            self._words[0] = self._head         # last: now it may be read
            if self._signal is not None:
                self._signal(self._event)
        return True

    def close(self):
        with self._lock:
            if self._words is None:
                return
            self._words.release()
            self._bytes.release()
            self._words = self._bytes = None
            self._map.close()
            if self._signal is not None:
                self._kernel.CloseHandle(self._event)
            elif self._path:
                try:
                    os.unlink(self._path)
                except OSError:
                    pass


_encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode


class _Process(object):
    """One run of the engine: the pipes, their threads and what it still owes."""

    def __init__(self, link, command):
        self.link = link
        self.pending = collections.OrderedDict()
        self.jobs = {}
        self.lock = threading.Lock()
        self.out = collections.deque()
        self.out_ready = threading.Condition(threading.Lock())
        self.closing = False
        self.dead = False
        self.errors = collections.deque(maxlen=40)
        self.ring = None                # set once the engine has opened it
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000      # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=-1, close_fds=True, **kwargs)
        threads = [threading.Thread(target=target, daemon=True,
                                    name="maqamEngine" + target.__name__)
                   for target in (self._read_errors, self._read, self._write)]
        self.error_thread = threads[0]
        for thread in threads:
            thread.start()

    def open_ring(self):
        """Ask the engine to read live notes from shared memory. Everything works
        without it, a little later."""
        try:
            ring = _Ring()
        except Exception:
            return
        try:
            self.link._send(self, "engine.ring", {"name": ring.name, "size": ring.SIZE}).wait(3.0)
        except EngineError:
            ring.close()
            return
        self.ring = ring

    def live(self, message):
        """A live message. The first way that takes it carries it."""
        ring = self.ring
        if ring is not None:
            data = _encode(message).encode("utf-8")
            if ring.put(data):
                return
        self.send(message)

    # Writing has its own thread: a full pipe must never stall a key press.
    def send(self, message):
        line = _encode(message).encode("utf-8") + b"\n"
        with self.out_ready:
            self.out.append(line)
            self.out_ready.notify()

    def _write(self):
        pipe = self.proc.stdin
        while True:
            with self.out_ready:
                while not self.out and not self.closing and not self.dead:
                    self.out_ready.wait()
                if self.dead or not self.out:
                    break
                lines = b"".join(self.out)
                self.out.clear()
            try:
                pipe.write(lines)
                pipe.flush()
            except (OSError, ValueError):
                break           # the reader sees the end of the process
        try:
            pipe.close()        # the engine leaves when its stdin ends
        except (OSError, ValueError):
            pass

    def _read(self):
        for raw in self.proc.stdout:
            try:
                message = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            try:
                if "ev" in message:
                    self._event(message)
                elif "id" in message:
                    self._answer(message)
            except Exception:
                _log_exception("engine message")
        self._ended()

    def _read_errors(self):
        for raw in self.proc.stderr:
            self.errors.append(raw.decode("utf-8", "replace").rstrip())

    def _answer(self, message):
        with self.lock:
            entry = self.pending.pop(message["id"], None)
        if entry is None:
            return
        reply, job = entry
        if message.get("ok"):
            result = message.get("r")
            result = {} if result is None else result
            # Registered here, on the reading thread, so that not even the
            # first progress event can slip past.
            if job is not None and isinstance(result, dict) and "job" in result:
                self.jobs[result["job"]] = job
            reply._finish(result)
        else:
            reply._finish(error=EngineError(
                # Translators: an audio engine problem, spoken as a sentence.
                sayreasons.reason(message.get("e") or "") or _("The audio engine refused."),
                message.get("code") or "error"))

    def _event(self, message):
        name = message.pop("ev")
        job = self.jobs.get(message.get("job"))
        if job is not None:
            progress, done = job
            tail = name.rsplit(".", 1)[-1]
            if tail == "progress":
                if progress:
                    progress(message)
            elif tail in ("done", "failed", "cancelled"):
                self.jobs.pop(message.get("job"), None)
                if tail == "done":
                    done(True, message)
                else:
                    done(False, EngineError(
                        # Translators: an audio engine problem, spoken as a sentence.
                        sayreasons.reason(message.get("reason") or message.get("e") or "")
                        or _("It failed."),
                        tail))
        self.link._emit(name, message)

    def _ended(self):
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        # Its last words say why, and they may still be in the other pipe.
        self.error_thread.join(1.0)
        with self.out_ready:
            self.dead = True
            self.out_ready.notify_all()
        ring, self.ring = self.ring, None
        if ring is not None:
            ring.close()
        with self.lock:
            waiting = [entry[0] for entry in self.pending.values()]
            self.pending.clear()
            jobs = list(self.jobs.values())
            self.jobs.clear()
        # Tell the link first: a callback that sends again must not reach this
        # dead process.
        self.link._process_ended(self)
        for reply in waiting:
            reply._finish(error=EngineError(_stopped(), "engine_died"))
        for _progress, done in jobs:
            try:
                done(False, EngineError(_stopped(), "engine_died"))
            except Exception:
                _log_exception("engine job")

    def stuck(self, now):
        with self.lock:
            for reply, _job in self.pending.values():
                if now - reply.sent > reply.timeout:
                    return reply.method
        return None

    def close(self, wait):
        with self.out_ready:
            self.closing = True
            self.out_ready.notify_all()
        if wait:
            try:
                self.proc.wait(wait)
            except subprocess.TimeoutExpired:
                self.kill()

    def kill(self):
        try:
            self.proc.kill()
        except OSError:
            pass


class EngineLink(object):
    def __init__(self, command=None):
        self._command = command          # a list, for tests and odd set-ups
        self._lock = threading.RLock()
        self._process = None
        self._starting = False
        self._waiting = []               # callbacks of ensure_started
        self._wanted = False
        self._crashes = collections.deque()
        self._listeners = []
        self._restore = None
        self._ids = itertools.count(1)
        self._voices = itertools.count(1)
        self._voice_tracks = {}
        self._watching = False
        self.ready = False
        self.info = {}                   # the answer to engine.hello
        self.live_track = None

    # ---- starting and stopping ----
    def command(self):
        if self._command:
            return list(self._command)
        path = engine_path()
        return [path] if path else None

    @property
    def available(self):
        return self.command() is not None

    def ensure_started(self, callback=None):
        with self._lock:
            self._wanted = True
            if self.ready:
                already = True
            else:
                already = False
                if callback:
                    self._waiting.append(callback)
                if self._starting:
                    return
                self._starting = True
        if already:
            if callback:
                callback(True, "")
            return
        threading.Thread(target=self._start, daemon=True, name="maqamEngineStart").start()

    def start_and_wait(self, timeout=START_TIMEOUT + 5):
        """Blocking form for tests and background threads."""
        done = threading.Event()
        box = []

        def finished(ok, message):
            box.append((ok, message))
            done.set()
        self.ensure_started(finished)
        if not done.wait(timeout):
            # Translators: an audio engine problem, spoken as a sentence.
            raise EngineError(_("The audio engine did not start."), "timeout")
        ok, message = box[0]
        if not ok:
            raise EngineError(message, "start_failed")

    def _start(self, restarted=False):
        ok, message = False, ""
        process = None
        try:
            command = self.command()
            if command is None:
                # Translators: an audio engine problem, spoken as a sentence.
                message = _("The audio engine is not installed.")
            else:
                process = _Process(self, command)
                with self._lock:
                    self._process = process
                self.info = self._send(process, "engine.hello", {
                    "client": "Maqamusic", "protocol": PROTOCOL}).wait(START_TIMEOUT)
                if self.info.get("protocol") != PROTOCOL:
                    # Translators: an audio engine problem, spoken as a sentence.
                    message = _("The audio engine does not match this version of Maqamusic.")
                else:
                    ok = True
                    process.open_ring()
        except EngineError as error:
            message = str(error)
        except OSError as error:
            # Translators: an audio engine problem, spoken as a sentence.
            message = _("The audio engine could not start: {reason}").format(reason=error)
        if not ok and process is not None:
            with self._lock:
                if self._process is process:
                    self._process = None
            process.kill()
        with self._lock:
            if ok and self._process is not process:
                ok, message = False, _stopped()
            # The user may have closed everything while it was starting.
            if ok and not self._wanted:
                # Translators: an audio engine problem, spoken as a sentence.
                ok, message = False, _("The audio engine was closed.")
                process.close(0)
                self._process = None
            self.ready = ok
            self._starting = False
            callbacks, self._waiting = self._waiting, []
        if ok:
            self._watch()
            self._emit("engine.up", {"restarted": restarted})
            if self._restore is not None:
                try:
                    self._restore(self)
                except Exception:
                    _log_exception("restoring the project")
        elif restarted:
            self._emit("engine.failed", {"reason": message})
        for callback in callbacks:
            try:
                callback(ok, message)
            except Exception:
                _log_exception("engine start callback")

    def _process_ended(self, process):
        with self._lock:
            if self._process is not process:
                return
            was_ready = self.ready
            self._process = None
            self.ready = False
            self._voice_tracks.clear()
            expected = not self._wanted
            restart = False
            if not expected and was_ready:
                now = time.monotonic()
                self._crashes.append(now)
                while self._crashes and now - self._crashes[0] > CRASH_WINDOW:
                    self._crashes.popleft()
                restart = len(self._crashes) < MAX_CRASHES
                if restart:
                    self._starting = True
                else:
                    self._crashes.clear()
        if not was_ready:
            return                      # _start reports its own failure
        reason = "; ".join(list(process.errors)[-3:])
        self._emit("engine.down", {"expected": expected, "reason": reason,
                                   "restarting": restart})
        if restart:
            threading.Thread(target=self._start, args=(True,), daemon=True,
                             name="maqamEngineRestart").start()
        elif not expected:
            self._emit("engine.failed", {"reason": reason})

    def _watch(self):
        with self._lock:
            if self._watching:
                return
            self._watching = True

        def run():
            while True:
                time.sleep(1.0)
                with self._lock:
                    process = self._process
                    if process is None and not self._starting:
                        self._watching = False
                        return
                if process is not None and process.stuck(time.monotonic()):
                    process.kill()
        threading.Thread(target=run, daemon=True, name="maqamEngineWatch").start()

    def stop(self, wait=0.0):
        """Let the engine go. With wait=0 it leaves by itself: its stdin ends."""
        with self._lock:
            self._wanted = False
            process, self._process = self._process, None
            self.ready = False
            self._voice_tracks.clear()
        if process is not None:
            process.close(wait)

    # ---- talking ----
    def _send(self, process, method, params, callback=None, job=None, timeout=None):
        reply = Reply(method, callback, timeout)
        number = next(self._ids)
        with process.lock:
            alive = not process.dead
            if alive:
                process.pending[number] = (reply, job)
        if not alive:
            reply._finish(error=EngineError(_not_running(), "not_running"))
            return reply
        process.send({"id": number, "m": method, "p": params or {}})
        return reply

    def request(self, method, params=None, callback=None, timeout=None):
        """Ask the engine. Always returns a Reply; if the engine is not running
        the Reply already holds the error."""
        process = self._process
        if process is None:
            reply = Reply(method, callback)
            reply._finish(error=EngineError(_not_running(), "not_running"))
            return reply
        return self._send(process, method, params, callback, timeout=timeout)

    def job(self, method, params, progress, done):
        """Long work: progress(data) many times, then done(ok, data_or_error)
        exactly once."""
        def answered(ok, result):
            if not ok:
                done(False, result)
        process = self._process
        if process is None:
            done(False, EngineError(_not_running(), "not_running"))
            return None
        return self._send(process, method, params, answered, job=(progress, done))

    def notify(self, method, params=None):
        """Send without wanting an answer. True if it was sent."""
        process = self._process
        if process is None or not self.ready:
            return False
        # Panic takes the long way: it belongs behind everything already sent.
        if method.startswith("live.") and method != "live.panic":
            process.live({"m": method, "p": params or {}})
        else:
            process.send({"m": method, "p": params or {}})
        return True

    # ---- events ----
    def add_listener(self, fn):
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def remove_listener(self, fn):
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    def set_restore(self, fn):
        self._restore = fn

    def _emit(self, name, data):
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(name, data)
            except Exception:
                _log_exception("engine event %s" % name)

    # ---- playing live ----
    def open_live_track(self, desc, callback=None):
        """A single track "live" carrying one instrument, for playing without
        the studio."""
        def ready(ok, message):
            if not ok:
                if callback:
                    callback(False, message)
                return
            self.request("track.put", {
                "id": "live", "name": "Live", "kind": "track", "vol": 0.0, "pan": 0.0,
                "arm": True, "monitor": True, "input": {"kind": "midi", "channel": 0},
                "output": "master", "sends": [], "clips": [], "automation": []})
            self.request("fx.remove", {"fx": "live-instrument"})  # harmless if absent

            def loaded(ok, result):
                if ok:
                    self.live_track = "live"
                if callback:
                    callback(ok, result if ok else str(result))
            self.request("fx.add", {"track": "live", "index": 0, "desc": desc,
                                    "fx": "live-instrument",
                                    # so that a crash takes only the plug-in along
                                    "isolated": desc.get("format") != "builtin"}, loaded)
        self.ensure_started(ready)

    def note_on(self, key, cents=0.0, vel=0.8, track=None, silent=False):
        """silent: a preview by the program, not a key someone pressed."""
        track = track or self.live_track
        if track is None or not self.ready:
            return 0
        voice = next(self._voices)
        if not self.notify("live.note", {"track": track, "on": True, "voice": voice,
                                         "key": int(key), "cents": round(float(cents), 3),
                                         "vel": round(float(vel), 4)}):
            return 0
        self._voice_tracks[voice] = (track, int(key))
        if silent:
            return voice
        self._emit("live.played", {"track": track, "voice": voice, "key": int(key),
                                   "cents": float(cents), "vel": float(vel)})
        return voice

    def note_off(self, voice):
        where = self._voice_tracks.pop(voice, None)
        if where is not None:
            self.notify("live.note", {"track": where[0], "on": False, "voice": voice,
                                      "key": where[1], "cents": 0.0, "vel": 0.0})

    def bend(self, semitones, track=None):
        track = track or self.live_track
        if track is not None:
            self.notify("live.bend", {"track": track, "semitones": float(semitones)})

    def cc(self, number, value, track=None):
        track = track or self.live_track
        if track is not None:
            self.notify("live.cc", {"track": track, "cc": int(number), "value": float(value)})

    def panic(self):
        self._voice_tracks.clear()
        self.notify("live.panic")


def _home():
    """Where the one link of this process is kept. The add-on imports some of its
    modules by their bare name and others as part of the package, so there may be
    two copies of this file, but there must not be two engines."""
    home = sys.modules.get("_maqamusic_engine")
    if home is None:
        home = types.ModuleType("_maqamusic_engine")
        home.link, home.lock = None, threading.Lock()
        home = sys.modules.setdefault("_maqamusic_engine", home)
    return home


def get_link():
    home = _home()
    with home.lock:
        if home.link is None:
            home.link = EngineLink()
        return home.link


def shutdown():
    home = _home()
    with home.lock:
        link, home.link = home.link, None
    if link is not None:
        link.stop()
