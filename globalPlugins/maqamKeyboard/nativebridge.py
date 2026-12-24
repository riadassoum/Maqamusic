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
  * every request has a timeout, so a wedged plug-in cannot freeze NVDA.

Nothing in this module is required for Maqamusic to work. It is strictly an
optional upgrade for users who have the BASS libraries.
"""

import json
import os
import subprocess
import sys
import threading


HOST_SCRIPT = "nativehost.py"
DEFAULT_TIMEOUT = 6.0


def _python_executable():
    """The interpreter to run the helper with.

    The helper is plain Python, so anything that can run a .py works. We want one
    whose bitness matches the DLLs we intend to load. Preference order:

      1. sys.executable, if it is actually a python (running from source).
      2. A pythonw.exe / python.exe bundled with NVDA itself. NVDA is a frozen
         Python build and ships an interpreter of its OWN bitness beside it —
         so on 32-bit NVDA 2025.x this gives us a 32-bit interpreter for free,
         with nothing for the user to install. This is the key to running
         32-bit plug-ins without asking the user to install anything.
      3. Any python.exe on PATH, as a last resort.

    If none is found, native support simply stays unavailable, which is fine."""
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
        if p:
            cand.append(os.path.join(p, "python.exe"))
    for c in cand:
        try:
            if os.path.isfile(c):
                return c
        except Exception:
            pass
    return None


class NativeBridge(object):
    """Starts and talks to the out-of-process audio helper."""

    def __init__(self, on_message=None, python_override=None, label="64-bit"):
        self.proc = None
        self.available = False
        self.last_error = ""
        self.status = {}
        self._lock = threading.Lock()
        self._on_message = on_message
        self._python = None
        self._python_override = python_override  # force a specific interpreter
        self.label = label                       # for messages ("32-bit host")

    # -- lifecycle -------------------------------------------------------
    def start(self, extra_dirs=None, timeout=DEFAULT_TIMEOUT):
        """Launch the helper and ask it to load BASS. Returns True on success."""
        self.stop()
        py = self._python_override or _python_executable()
        self._python = py
        if not py or not os.path.isfile(py):
            self.last_error = (
                "No suitable python.exe was found to run the %s audio helper. "
                "Native plug-in support needs a Python installation; the rest "
                "of Maqamusic works without it." % self.label)
            return False
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              HOST_SCRIPT)
        if not os.path.isfile(script):
            self.last_error = "audio helper script is missing"
            return False
        try:
            kwargs = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, universal_newlines=True,
                          bufsize=1, cwd=os.path.dirname(script))
            if os.name == "nt":
                # don't flash a console window in the user's face
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                kwargs["startupinfo"] = si
                kwargs["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
            self.proc = subprocess.Popen([py, script], **kwargs)
        except Exception as e:
            self.last_error = "could not start the audio helper: %s" % e
            self.proc = None
            return False
        r = self.request({"cmd": "load", "dirs": extra_dirs or []},
                         timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error", "the audio helper did not respond")
            self.stop()
            return False
        self.status = r.get("status", {})
        self.available = bool(self.status.get("ready"))
        if not self.available:
            self.last_error = self.status.get("error", "BASS was not found")
            # a helper with no BASS can do nothing for us; shut it down rather
            # than leaving an idle process hanging around for the whole session
            keep = self.status
            self.stop()
            self.status = keep
        return self.available

    def is_alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    self.request({"cmd": "quit"}, timeout=1.5)
            except Exception:
                pass
            try:
                if self.proc.poll() is None:
                    self.proc.terminate()
            except Exception:
                pass
        self.proc = None
        self.available = False

    # -- talking ---------------------------------------------------------
    def request(self, msg, timeout=DEFAULT_TIMEOUT):
        """Send one request, wait for one reply.

        Returns None if the helper is gone or too slow — callers treat that the
        same as "native support unavailable" and fall back."""
        if self.proc is None or self.proc.poll() is not None:
            self.last_error = "the audio helper is not running"
            return None
        payload = json.dumps(msg)
        result = {}

        def _talk():
            try:
                self.proc.stdin.write(payload + "\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
                if line:
                    result["r"] = json.loads(line)
            except Exception as e:
                result["e"] = str(e)

        with self._lock:
            t = threading.Thread(target=_talk)
            t.daemon = True
            t.start()
            t.join(timeout)
            if t.is_alive():
                # a wedged plug-in: kill the helper rather than hang NVDA
                self.last_error = ("the audio helper stopped responding and was "
                                   "shut down")
                try:
                    self.proc.kill()
                    # wait briefly so the process is reaped rather than left as a
                    # zombie; we are killing it, so this cannot block for long
                    self.proc.wait(timeout=2.0)
                except Exception:
                    pass
                self.proc = None
                self.available = False
                return None
        if "e" in result:
            self.last_error = result["e"]
            return None
        return result.get("r")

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

    def probe(self, path, timeout=15.0):
        """Cheaply find out if a file is a VST, its name, and instrument/effect."""
        return self.request({"cmd": "probe_vst", "path": path}, timeout=timeout)

    def bitness(self, path, timeout=6.0):
        """Ask the helper to read the plug-in's PE header: 32, 64, or 0."""
        r = self.request({"cmd": "dll_bitness", "path": path}, timeout=timeout)
        return (r or {}).get("bitness", 0)

    def load_instrument(self, path, timeout=30.0):
        """Load a VST instrument. Loading can be slow, so allow a long timeout."""
        r = self.request({"cmd": "vst_load", "path": path}, timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error", "could not load the plug-in")
            return None
        return r

    def params(self, vid):
        r = self.request({"cmd": "vst_params", "id": vid})
        return (r or {}).get("params", [])

    def set_param(self, vid, index, value):
        r = self.request({"cmd": "vst_set", "id": vid, "index": index,
                          "value": value})
        return bool(r and r.get("ok"))

    def programs(self, vid):
        r = self.request({"cmd": "vst_programs", "id": vid})
        return (r or {}).get("programs", [])

    def set_program(self, vid, index, timeout=8.0):
        r = self.request({"cmd": "vst_set_program", "id": vid, "index": index},
                         timeout=timeout)
        return r or {}

    def note_on(self, vid, note, velocity=100, ch=0, cents=0.0):
        """Play a note, optionally detuned by `cents` for exact quarter tones."""
        return bool(self.request({"cmd": "vst_note", "id": vid, "note": note,
                                  "velocity": velocity, "ch": ch,
                                  "cents": cents}, timeout=2.0))

    def note_off(self, vid, note, ch=0):
        return bool(self.request({"cmd": "vst_note", "id": vid, "note": note,
                                  "velocity": 0, "ch": ch}, timeout=2.0))

    def all_notes_off(self, vid, ch=None):
        return bool(self.request({"cmd": "vst_all_notes_off", "id": vid,
                                  "ch": ch}, timeout=2.0))

    def program_change(self, vid, program, ch=0):
        return bool(self.request({"cmd": "vst_program_change", "id": vid,
                                  "program": program, "ch": ch}, timeout=2.0))

    def cc(self, vid, controller, value, ch=0):
        return bool(self.request({"cmd": "vst_cc", "id": vid,
                                  "controller": controller, "value": value,
                                  "ch": ch}, timeout=2.0))

    def set_volume(self, vid, value):
        return bool(self.request({"cmd": "vst_volume", "id": vid,
                                  "value": value}, timeout=2.0))

    def set_pan(self, vid, value):
        return bool(self.request({"cmd": "vst_pan", "id": vid, "value": value},
                                 timeout=2.0))

    def set_reverb(self, vid, value):
        r = self.request({"cmd": "vst_reverb", "id": vid, "value": value},
                         timeout=3.0)
        return r or {}

    def pitch_wheel(self, vid, semitones):
        """Live pitch-wheel bend. Fire-and-forget with a short timeout: this is
        called many times a second during a bend, so we must not block."""
        return bool(self.request({"cmd": "vst_pitch_wheel", "id": vid,
                                  "semitones": semitones}, timeout=1.0))

    def free(self, vid):
        return bool(self.request({"cmd": "vst_free", "id": vid}, timeout=3.0))

    # -- effects chain ---------------------------------------------------
    def fx_add(self, path, host=0, priority=0, timeout=25.0):
        r = self.request({"cmd": "fx_add", "path": path, "host": host,
                          "priority": priority}, timeout=timeout)
        if not r or not r.get("ok"):
            self.last_error = (r or {}).get("error", "could not add the effect")
            return None
        return r

    def fx_params(self, fxid):
        r = self.request({"cmd": "fx_params", "id": fxid})
        return (r or {}).get("params", [])

    def fx_set_param(self, fxid, index, value):
        r = self.request({"cmd": "fx_set", "id": fxid, "index": index,
                          "value": value})
        return bool(r and r.get("ok"))

    def fx_bypass(self, fxid, state):
        r = self.request({"cmd": "fx_bypass", "id": fxid, "state": bool(state)})
        return bool(r and r.get("ok"))

    def fx_remove(self, fxid):
        return bool(self.request({"cmd": "fx_remove", "id": fxid}, timeout=5.0))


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

Important: the DLLs must match the bitness of whatever runs the helper.
Maqamusic runs the helper with NVDA's OWN Python, so:
  * On 64-bit NVDA (2026.1+), use the 64-bit DLLs in the "native" folder.
  * On 32-bit NVDA (2025.x), NVDA's Python is 32-bit, so put 32-bit DLLs in
    "native" (or "native32") and 32-bit VST plug-ins will load with nothing else
    to install.
Most VST2 plug-ins are 32-bit, so to load the widest range of plug-ins, either
run Maqamusic on 32-bit NVDA, or point it at a 32-bit python.exe for its 32-bit
helper.

Everything else in Maqamusic works without any of this."""
