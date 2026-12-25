# -*- coding: UTF-8 -*-
"""The NVDA-side half of Maqamusic's native audio support.

This talks to nativehost.py, which runs in a separate process (see the long
explanation at the top of that file — the short version is that a crashing VST
must never be able to take the screen reader down with it).

Everything here is defensive:
  * if the helper never starts, nothing breaks — we simply report "unavailable"
    and the add-on carries on with its own engines;
  * if the helper dies mid-session, the next request notices, reports it, and
    the caller falls back;
  * nothing that a key press sends ever waits: notes, bends and levels go into a
    queue that one writer thread empties. Only questions (request) wait, each with
    a timeout, and those belong on a worker thread, not NVDA's main thread;
  * replies are matched to questions by number, so a late reply or a plug-in that
    prints can never be taken for the answer to something else.

Nothing in this module is required for Maqamusic to work. It is strictly an
optional upgrade for users who have the BASS libraries.
"""

import collections
import itertools
import json
import math
import os
import subprocess
import sys
import threading
import time


try:
    from nativehost import dll_bitness
except Exception:
    from .nativehost import dll_bitness

HOST_SCRIPT = "nativehost.py"
DEFAULT_TIMEOUT = 6.0
# While notes are played, the helper is asked for a sign of life this often, and
# given up on when it has not answered for this long.
PING_EVERY = 2.0
PING_LIMIT = 10.0


def _python_executable():
    """The interpreter to run the helper with.

    The helper is plain Python, so anything that can run a .py works. NVDA itself
    ships no python.exe, so on most machines this finds nothing for the 64-bit
    helper; 32-bit plug-ins use the interpreter bundled in python32 instead, and
    64-bit ones use Maqamusic's own engine. Preference order:

      1. sys.executable, if it is actually a python (running from source).
      2. A python beside nvda.exe or in sys.prefix, for unusual builds.
      3. Any python.exe on PATH, except the Microsoft Store placeholder, which
         looks like Python, runs nothing and opens the Store."""
    exe = sys.executable or ""
    base = os.path.basename(exe).lower()
    if base.startswith("python"):
        return exe
    cand = []
    # NVDA case: look beside nvda.exe and in sys.prefix for a bundled interpreter
    roots = []
    d = os.path.dirname(exe)
    if d:
        roots.append(d)
    try:
        if sys.prefix and sys.prefix not in roots:
            roots.append(sys.prefix)
    except Exception:
        pass
    for r in roots:
        for name in ("pythonw.exe", "python.exe"):
            cand.append(os.path.join(r, name))
            # NVDA sometimes keeps support files in a "python" or "lib" subdir
            cand.append(os.path.join(r, "python", name))
    for p in os.environ.get("PATH", "").split(os.pathsep):
        if p and "windowsapps" not in p.lower():
            cand.append(os.path.join(p.strip('"'), "python.exe"))
    for c in cand:
        try:
            if os.path.isfile(c):
                return c
        except Exception:
            pass
    return None


class _Link(object):
    """One running helper process: its writer and reader threads, and the
    questions still waiting for an answer. A new process gets a new _Link, so a
    thread left over from a dead helper can never touch its successor."""

    def __init__(self, proc, on_exit):
        self.proc = proc
        self._on_exit = on_exit
        self.closing = False
        self._cond = threading.Condition()
        self._out = collections.deque()
        self._waiting = {}          # number -> [event, reply, deadline]
        self._numbers = itertools.count(1)
        self._ping = None           # (number, when it was sent)
        self._last_ping = time.monotonic()
        for target in (self._write_loop, self._read_loop):
            t = threading.Thread(target=target)
            t.daemon = True
            t.start()

    def alive(self):
        return not self.closing and self.proc.poll() is None

    def send(self, msg):
        """Queue a message and return at once."""
        with self._cond:
            last = self._out[-1] if self._out else None
            # during a bend only the newest wheel position matters
            if (last and msg and msg.get("cmd") == "vst_pitch_wheel"
                    and last.get("cmd") == "vst_pitch_wheel"
                    and last.get("id") == msg.get("id") and "id_" not in last):
                self._out[-1] = msg
            else:
                self._out.append(msg)
            self._cond.notify()

    def check(self):
        """Notice a helper that has stopped reading its notes. Costs nothing."""
        now = time.monotonic()
        with self._cond:
            if self._ping is not None:
                number, sent = self._ping
                if number not in self._waiting:
                    self._ping = None
                elif now - sent > PING_LIMIT and not self._busy(number, now):
                    self._cond.notify()
                    self._kill()
                return
            if now - self._last_ping < PING_EVERY:
                return
            self._last_ping = now
            number = next(self._numbers)
            self._waiting[number] = [threading.Event(), None, now + PING_LIMIT]
            self._ping = (number, now)
        self.send({"cmd": "ping", "id_": number})

    def _busy(self, number, now):
        """Is an earlier question still within the time it was given?"""
        return any(n < number and w[2] > now for n, w in self._waiting.items())

    def ask(self, msg, timeout):
        """Send a question and wait. Returns (reply, "") or (None, reason)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            number = next(self._numbers)
            slot = [threading.Event(), None, deadline]
            self._waiting[number] = slot
        self.send(dict(msg, id_=number))
        # poll so that a helper that dies without closing its pipe is noticed too
        while not slot[0].wait(min(0.25, max(0.0, deadline - time.monotonic()))):
            if not self.alive() and not slot[0].wait(0.25):
                break
            if time.monotonic() >= deadline:
                break
        with self._cond:
            self._waiting.pop(number, None)
            if slot[1] is not None:
                return slot[1], ""
            if not self.alive():
                return None, "the audio helper is not running"
            if self._busy(number, time.monotonic()):
                return None, "the audio helper is busy with another plug-in"
        self._kill()
        return None, "the audio helper stopped responding and was shut down"

    def _kill(self):
        try:
            self.proc.kill()
        except Exception:
            pass

    def _write_loop(self):
        pipe = self.proc.stdin
        try:
            while True:
                with self._cond:
                    while not self._out and self.proc.poll() is None:
                        self._cond.wait(1.0)
                    if not self._out:
                        break
                    msg = self._out.popleft()
                if msg is None:
                    break
                pipe.write(json.dumps(msg).encode("utf-8") + b"\n")
                pipe.flush()
        except Exception:
            pass
        try:
            pipe.close()        # end of input also tells the helper to leave
        except Exception:
            pass

    def _read_loop(self):
        pipe = self.proc.stdout
        try:
            for line in pipe:
                try:
                    reply = json.loads(line.decode("utf-8"))
                    slot = self._waiting.get(reply.get("id_"))
                except Exception:
                    continue
                if slot is not None:
                    with self._cond:
                        self._waiting.pop(reply["id_"], None)
                    slot[1] = reply
                    slot[0].set()
        except Exception:
            pass
        try:
            pipe.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5.0)
        except Exception:
            self._kill()
        with self._cond:
            waiting = list(self._waiting.values())
            self._cond.notify()
        for slot in waiting:
            slot[0].set()
        if not self.closing:
            self.closing = True
            self._on_exit(self)

    def close(self):
        """Ask the helper to leave and return at once. A thread makes sure it
        does, and the helper leaves by itself when NVDA's end of the pipe goes."""
        self.closing = True
        self.send({"cmd": "quit"})
        self.send(None)

        def _reap():
            try:
                self.proc.wait(timeout=3.0)
            except Exception:
                self._kill()
        t = threading.Thread(target=_reap)
        t.daemon = True
        t.start()


class NativeBridge(object):
    """Starts and talks to the out-of-process audio helper."""

    has_bend_range = True
    has_reverb = True

    def __init__(self, on_message=None, python_override=None, label="64-bit",
                 on_exit=None, script=None):
        self.available = False
        self.last_error = ""
        self.status = {}
        self._link = None
        self._start_lock = threading.Lock()
        self._on_message = on_message
        self._python = None
        self._python_override = python_override  # force a specific interpreter
        self.label = label                       # for messages ("32-bit host")
        # called (on a background thread) with this bridge if the helper dies
        self._on_exit = on_exit
        self._script = script
        self._voices = itertools.count(1)
        self._by_key = {}                        # (vid, note) -> [voices]

    @property
    def proc(self):
        return self._link.proc if self._link is not None else None

    # -- lifecycle -------------------------------------------------------
    def start(self, extra_dirs=None, timeout=DEFAULT_TIMEOUT):
        """Launch the helper and ask it to load BASS. Returns True on success.
        Slow: call it from a worker thread."""
        with self._start_lock:
            return self._start(extra_dirs, timeout)

    def _start(self, extra_dirs, timeout):
        self.stop()
        py = self._python_override or _python_executable()
        self._python = py
        if not py or not os.path.isfile(py):
            self.last_error = (
                "The %s plug-in helper needs a Python installation, and none was "
                "found. The rest of Maqamusic works without it." % self.label)
            return False
        script = self._script or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), HOST_SCRIPT)
        if not os.path.isfile(script):
            self.last_error = "audio helper script is missing"
            return False
        try:
            kwargs = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd=os.path.dirname(script))
            if os.name == "nt":
                # don't flash a console window in the user's face
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                kwargs["startupinfo"] = si
                kwargs["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
            proc = subprocess.Popen([py, script], **kwargs)
        except Exception as e:
            self.last_error = "could not start the audio helper: %s" % e
            return False
        self._by_key.clear()
        self._link = _Link(proc, self._helper_died)
        r = self.request({"cmd": "load", "dirs": extra_dirs or []},
                         timeout=timeout)
        if not r or not r.get("ok"):
            why = (r or {}).get("error") or self.last_error
            self.stop()
            self.last_error = why or "the audio helper did not respond"
            return False
        self.status = r.get("status", {})
        self.available = bool(self.status.get("ready"))
        if not self.available:
            self.last_error = self.status.get("error", "BASS was not found")
            # a helper with no BASS can do nothing for us; shut it down rather
            # than leaving an idle process hanging around for the whole session
            self.stop()
        return self.available

    def _helper_died(self, link):
        if link is not self._link:
            return
        self._link = None
        started = self.available
        self.available = False
        if started:
            self.last_error = "the audio helper stopped"
            if self._on_exit is not None:
                try:
                    self._on_exit(self)
                except Exception:
                    pass

    def is_alive(self):
        link = self._link
        return link is not None and link.alive()

    def stop(self):
        """Let the helper go. Returns at once, so NVDA can exit without waiting."""
        link, self._link = self._link, None
        self.available = False
        if link is not None:
            link.close()

    # -- talking ---------------------------------------------------------
    def request(self, msg, timeout=DEFAULT_TIMEOUT):
        """Send one request and wait for its reply. Not for the main thread.

        Returns None if the helper is gone or too slow — callers treat that the
        same as "native support unavailable" and fall back. A helper that is still
        inside another request's allowed time is busy, not broken, and is kept."""
        link = self._link
        if link is None or not link.alive():
            self.last_error = "the audio helper is not running"
            return None
        reply, why = link.ask(msg, timeout)
        if reply is None:
            self.last_error = why
        return reply

    def post(self, msg):
        """Send without waiting for anything. True if a helper is there to get it."""
        link = self._link
        if link is None or not link.alive():
            self.last_error = "the audio helper is not running"
            return False
        link.send(msg)
        link.check()
        return True

    # -- features --------------------------------------------------------
    def describe(self):
        """A sentence a screen reader can read out about what's available."""
        if not self.is_alive():
            return "Native plug-in support is not running."
        s = self.status or {}
        if not s.get("ready"):
            return "Native plug-in support is not available: %s" % (
                s.get("error") or "unknown reason")
        bits = s.get("bits", "?")
        parts = ["BASS loaded (%s-bit)" % bits]
        if s.get("bassmidi"):
            parts.append("SoundFont playback")
        if s.get("bassvst"):
            parts.append("VST plug-ins")
        return "Native audio ready: " + ", ".join(parts) + "."

    def scan_vst(self, folder, timeout=20.0):
        r = self.request({"cmd": "scan_vst", "folder": folder}, timeout=timeout)
        return (r or {}).get("plugins", [])

    def probe(self, path, timeout=60.0):
        """Cheaply find out if a file is a VST, its name, and instrument/effect."""
        return self.request({"cmd": "probe_vst", "path": path}, timeout=timeout)

    def bitness(self, path, timeout=6.0):
        """Ask the helper to read the plug-in's PE header: 32, 64, or 0."""
        r = self.request({"cmd": "dll_bitness", "path": path}, timeout=timeout)
        return (r or {}).get("bitness", 0)

    def load_instrument(self, path, timeout=60.0, replace=None):
        """Load a VST instrument. Loading can be slow, so allow a long timeout.
        `replace` is an instrument to free once this one has loaded."""
        r = self.request({"cmd": "vst_load", "path": path, "replace": replace},
                         timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error") or self.last_error
            return None
        return r

    def params(self, vid):
        r = self.request({"cmd": "vst_params", "id": vid})
        return (r or {}).get("params", [])

    def set_param(self, vid, index, value):
        return self.post({"cmd": "vst_set", "id": vid, "index": index,
                          "value": value})

    def change_param(self, vid, index, value):
        """Set a control and wait to hear what it became, as params() lists it.
        None if that failed."""
        r = self.request({"cmd": "vst_set", "id": vid, "index": index,
                          "value": value})
        return (r or {}).get("param")

    def programs(self, vid):
        r = self.request({"cmd": "vst_programs", "id": vid})
        return (r or {}).get("programs", [])

    def set_program(self, vid, index, timeout=8.0):
        r = self.request({"cmd": "vst_set_program", "id": vid, "index": index},
                         timeout=timeout)
        return r or {}

    def note_on(self, vid, note, velocity=100, ch=0, cents=0.0):
        """Play a note, optionally detuned by `cents` for exact quarter tones.
        Never waits. Returns a number that names this voice (pass it to note_off),
        or 0 when there is no helper to play it."""
        voice = next(self._voices)
        if not self.post({"cmd": "vst_note", "id": vid, "note": note,
                          "velocity": velocity, "ch": ch, "cents": cents,
                          "voice": voice}):
            return 0
        self._by_key.setdefault((vid, note), []).append(voice)
        return voice

    def note_off(self, vid, note, ch=0, voice=None):
        """Release a voice. Without its number, the oldest one on that key."""
        voices = self._by_key.get((vid, note), [])
        try:
            if voice is None:
                voice = voices[0]
            voices.remove(voice)
        except (IndexError, ValueError):
            pass
        if not voices:
            self._by_key.pop((vid, note), None)
        return self.post({"cmd": "vst_note", "id": vid, "note": note,
                          "velocity": 0, "ch": ch, "voice": voice})

    def all_notes_off(self, vid, ch=None):
        for key in [k for k in list(self._by_key) if k[0] == vid]:
            self._by_key.pop(key, None)
        return self.post({"cmd": "vst_all_notes_off", "id": vid})

    def program_change(self, vid, program, ch=None):
        return self.post({"cmd": "vst_program_change", "id": vid,
                          "program": program, "ch": ch})

    def cc(self, vid, controller, value, ch=None):
        return self.post({"cmd": "vst_cc", "id": vid, "controller": controller,
                          "value": value, "ch": ch})

    def set_volume(self, vid, value):
        return self.post({"cmd": "vst_volume", "id": vid, "value": value})

    def set_pan(self, vid, value):
        return self.post({"cmd": "vst_pan", "id": vid, "value": value})

    def set_reverb(self, vid, value):
        r = self.request({"cmd": "vst_reverb", "id": vid, "value": value})
        return r or {}

    def pitch_wheel(self, vid, semitones):
        """Live pitch-wheel bend. Never waits; positions that the helper has not
        read yet are replaced by the newest one."""
        return self.post({"cmd": "vst_pitch_wheel", "id": vid,
                          "semitones": semitones})

    def set_bend_range(self, vid, semitones):
        return self.post({"cmd": "vst_bend_range", "id": vid,
                          "semitones": semitones})

    def get_state(self, vid, timeout=20.0):
        """The instrument's whole sound as plain data, or None."""
        r = self.request({"cmd": "vst_get_state", "id": vid}, timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error") or self.last_error
            return None
        return r.get("state")

    def set_state(self, vid, state, timeout=30.0):
        r = self.request({"cmd": "vst_set_state", "id": vid, "state": state},
                         timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error") or self.last_error
            return False
        return True

    def free(self, vid):
        return self.post({"cmd": "vst_free", "id": vid})

    # -- effects chain ---------------------------------------------------
    def fx_add(self, path, host=0, priority=0, timeout=60.0):
        r = self.request({"cmd": "fx_add", "path": path, "host": host,
                          "priority": priority}, timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error") or self.last_error
            return None
        return r

    def fx_params(self, fxid):
        r = self.request({"cmd": "fx_params", "id": fxid})
        return (r or {}).get("params", [])

    def fx_set_param(self, fxid, index, value):
        return self.post({"cmd": "fx_set", "id": fxid, "index": index,
                          "value": value})

    def fx_change_param(self, fxid, index, value):
        r = self.request({"cmd": "fx_set", "id": fxid, "index": index,
                          "value": value})
        return (r or {}).get("param")

    def fx_bypass(self, fxid, state):
        return self.post({"cmd": "fx_bypass", "id": fxid, "state": bool(state)})

    def fx_remove(self, fxid):
        return self.post({"cmd": "fx_remove", "id": fxid})


class EngineInstrument(object):
    """The same calls as NativeBridge, answered by Maqamusic's own engine, so the
    keyboard and the plug-in menus need not know which of the two is playing.
    The link's live calls never wait; everything that asks a question does, and
    belongs on a worker thread."""

    ID = "live-instrument"          # what enginelink calls the live track's plug-in
    label = "engine"
    # tuning is the engine's business: it knows what each plug-in format can do
    has_bend_range = False
    has_reverb = False

    def __init__(self, link):
        self.link = link
        self.last_error = ""
        self._fx = itertools.count(1)
        self._chain = []
        self._listed = {}           # plug-in -> its controls as last listed

    def is_alive(self):
        return bool(self.link.ready)

    @staticmethod
    def desc(path):
        low = path.lower().rstrip("\\/")
        kind = "vst3" if low.endswith(".vst3") else \
            "clap" if low.endswith(".clap") else "vst2"
        return {"format": kind, "path": path, "uid": ""}

    def _ask(self, method, params, timeout=10.0):
        try:
            return self.link.request(method, params).wait(timeout) or {}
        except Exception as e:
            self.last_error = str(e)
            return None

    def probe(self, path, timeout=80.0):
        """Which plug-in a file holds: {"ok", "name", "instrument", "desc"}."""
        done = threading.Event()
        found = {}

        def finished(ok, data):
            if ok:
                found.update(data or {})
            else:
                self.last_error = str(data)
            done.set()
        self.last_error = ""
        self.link.job("plugin.scan", {"paths": [path]}, lambda data: None, finished)
        if not done.wait(timeout):
            return {"ok": False, "error": "the audio engine did not answer in time"}
        plugins = found.get("plugins") or []
        if not plugins:
            failed = found.get("failed") or []
            return {"ok": False, "error": self.last_error or (
                failed[0].get("reason") if failed else "no plug-in was found in it")}
        d = plugins[0]
        return {"ok": True, "name": d.get("name", ""), "desc": d,
                "instrument": bool(d.get("instrument"))}

    def load_instrument(self, path, timeout=80.0, replace=None, desc=None):
        done = threading.Event()
        got = []

        def loaded(ok, result):
            got.append((ok, result))
            done.set()
        self._chain = []            # a new live track starts without effects
        self.link.open_live_track(desc or self.desc(path), loaded)
        if not done.wait(timeout):
            self.last_error = "the audio engine did not answer in time"
            return None
        ok, result = got[0]
        if not ok:
            self.last_error = str(result)
            return None
        return {"ok": True, "id": self.ID, "info": result,
                "params": self.params(self.ID), "programs": self.programs(self.ID)}

    @staticmethod
    def _as_param(p):
        return {"index": p.get("index", 0), "name": p.get("name", ""),
                "unit": "", "display": p.get("text", ""), "value": p.get("value", 0.0)}

    def params(self, vid):
        r = self._ask("fx.params", {"fx": vid, "from": 0, "count": 10000})
        listed = [p for p in (r or {}).get("params", [])
                  if not p.get("hidden") and not p.get("readOnly")]
        self._listed[vid] = {p.get("index", 0): p for p in listed}
        return [self._as_param(p) for p in listed]

    def change_param(self, vid, index, value):
        known = self._listed.get(vid, {}).get(index, {})
        # the engine prefers a control's lasting id to its position
        which = {"param": known["id"]} if known.get("id") else {"index": index}
        r = self._ask("fx.param", dict(which, fx=vid, value=value))
        return None if r is None else self._as_param(dict(known, **dict(r, index=index)))

    def programs(self, vid):
        return list((self._ask("fx.presets", {"fx": vid}) or {}).get("presets", []))

    def set_program(self, vid, index, timeout=20.0):
        r = self._ask("fx.preset", {"fx": vid, "index": index}, timeout)
        return {"ok": r is not None}

    def note_on(self, vid, note, velocity=100, ch=0, cents=0.0):
        return self.link.note_on(note, cents, max(1, velocity) / 127.0)

    def note_off(self, vid, note, ch=0, voice=None):
        self.link.note_off(voice)
        return True

    def all_notes_off(self, vid, ch=None):
        self.link.panic()
        return True

    def pitch_wheel(self, vid, semitones):
        self.link.bend(semitones)
        return True

    def set_volume(self, vid, value):
        db = 20.0 * math.log10(value) if value > 0 else -150.0
        return self.link.notify("track.level", {"id": "live", "vol": db})

    def set_pan(self, vid, value):
        return self.link.notify("track.level", {"id": "live", "pan": value})

    def get_state(self, vid, timeout=20.0):
        r = self._ask("fx.state", {"fx": vid}, timeout)
        return {"engine": r["data"]} if r and r.get("data") else None

    def set_state(self, vid, state, timeout=30.0):
        if not state.get("engine"):
            self.last_error = "this sound was saved by the other plug-in helper"
            return False
        return self._ask("fx.state", {"fx": vid, "data": state["engine"]},
                         timeout) is not None

    def free(self, vid):
        self.link.live_track = None
        self._chain = []
        return self.link.notify("track.remove", {"id": "live"})

    def fx_add(self, path, host=0, priority=0, timeout=80.0, desc=None):
        fxid = "live-effect-%d" % next(self._fx)
        r = self._ask("fx.add", {"isolated": True, "track": "live", "index": len(self._chain) + 1,
                                 "desc": desc or self.desc(path), "fx": fxid}, timeout)
        if r is None:
            return None
        self._chain.append(fxid)
        return {"ok": True, "id": fxid, "info": r}

    def fx_params(self, fxid):
        return self.params(fxid)

    def fx_change_param(self, fxid, index, value):
        return self.change_param(fxid, index, value)

    def fx_bypass(self, fxid, state):
        return self.link.notify("fx.bypass", {"fx": fxid, "on": bool(state)})

    def fx_remove(self, fxid):
        if fxid in self._chain:
            self._chain.remove(fxid)
        return self.link.notify("fx.remove", {"fx": fxid})


# ---------------------------------------------------------------------------
# Where to get the libraries — shown to the user, never downloaded automatically
# ---------------------------------------------------------------------------

SETUP_HELP = """Maqamusic can optionally use the BASS audio libraries to play
VST instruments and effects, and to play SoundFonts with very low latency.

These libraries may already be included in your build of Maqamusic (check
"What is installed"). If not, they are free for non-commercial use and you can
add them yourself:

  bass.dll       - https://www.un4seen.com/bass.html
  bassmidi.dll   - https://www.un4seen.com/  (BASSMIDI add-on)
  bass_vst.dll   - https://github.com/Falcosoft/BASS_VST/releases

Put the DLLs in a folder called "native" inside the Maqamusic add-on folder, or
tell Maqamusic where they are in its settings.

Plug-ins come as 32-bit or 64-bit files, and the DLLs must match the plug-in:
  * 32-bit plug-ins (most older VST2 instruments) use the 32-bit DLLs in the
    "native32" folder and the small 32-bit Python in the "python32" folder. Both
    come with Maqamusic.
  * 64-bit plug-ins use the 64-bit DLLs in the "native" folder, and need a 64-bit
    Python installed on this computer, because NVDA does not include one that can
    be used for this.

Everything else in Maqamusic works without any of this."""
