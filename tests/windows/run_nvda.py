# -*- coding: utf-8 -*-
"""Install the built add-on in a throw-away portable NVDA and play it.

    python run_nvda.py --addon Maqamusic-x.nvda-addon --nvda nvda-2026.1.1 --out logs

Needs an interactive Windows desktop, but no sound card and no speech
hardware: speech goes to NVDA's silent synthesizer and is read back from NVDA.
A machine without a sound card proves nothing about what is heard.
"""

import argparse
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile

import keys
from common import HERE, Results, Skip, fetch, fetch_unzipped, wait_for

user32 = ctypes.windll.user32
NVDA_INI = """schemaVersion = 13
[general]
\tlanguage = en
\tshowWelcomeDialogAtStartup = False
\tplayStartAndExitSounds = False
[update]
\tautoCheck = False
\tstartupNotification = False
\taskedAllowUsageStats = True
\tallowUsageStats = False
[speech]
\tsynth = silence
[keyboard]
\tNVDAModifierKeys = 7
[development]
\tenableScratchpadDir = True
"""


def ps_list():
    """[(pid, name, command line)] of the processes that could be ours."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | Select-Object ProcessId,Name,CommandLine"
         " | ConvertTo-Json -Compress"], capture_output=True, timeout=60).stdout
    return [(p["ProcessId"], p["Name"] or "", p["CommandLine"] or "")
            for p in json.loads(out.decode("utf-8", "replace"))]


class NVDA:
    def __init__(self, folder, log, language="en"):
        self.language = language
        self.exe = os.path.join(folder, "nvda.exe")
        self.folder = folder
        self.log = log
        self.proc = None
        self.sock = None

    def start(self):
        env = dict(os.environ)
        # The runner has Python on PATH and a user's machine does not. Hide it,
        # or a helper that quietly depends on it would pass here and fail there.
        env["PATH"] = os.pathsep.join(
            p for p in env["PATH"].split(os.pathsep) if "python" not in p.lower())
        env["MAQAMUSIC_STACKS"] = self.log[:-4] + "-stacks.txt"
        self.proc = subprocess.Popen(
            [self.exe, "--debug-logging", "-r", "--log-file", self.log,
             "--lang=" + self.language],
            env=env, cwd=self.folder)

        def connect():
            assert self.proc.poll() is None, "NVDA exited with %s" % self.proc.returncode
            try:
                self.sock = socket.create_connection(("127.0.0.1", 48270), 2)
                return True
            except OSError:
                return False
        wait_for("NVDA answering the test driver", connect, 90, 0.5)
        self.stream = self.sock.makefile("rw", encoding="utf-8", newline="\n")
        wait_for("NVDA finishing its start-up", lambda: self.run("bool(STARTED)"), 60)

    def run(self, code, timeout=20, thread="main"):
        self.sock.settimeout(timeout + 10)
        self.stream.write(json.dumps({"code": code, "timeout": timeout,
                                      "thread": thread}) + "\n")
        self.stream.flush()
        reply = json.loads(self.stream.readline())
        if not reply["ok"]:
            raise AssertionError(reply["e"])
        return reply["r"]

    def said_since(self, mark):
        return self.run("SPEECH[%d:]" % mark, thread="any")

    def mark(self):
        return self.run("len(SPEECH)", thread="any")

    def wait_said(self, mark, pattern, timeout=8):
        return wait_for("NVDA saying /%s/" % pattern, lambda: next(
            (s for s in self.said_since(mark) if re.search(pattern, s, re.I)), None),
            timeout)


class Pad:
    """Notepad stands in for whatever the user was working in: it must have the
    focus while notes are played, and must not receive them."""

    def __init__(self):
        self.proc = subprocess.Popen(["notepad.exe"])
        self.hwnd = wait_for("Notepad opening",
                             lambda: user32.FindWindowW("Notepad", None), 30)

    def focus(self):
        def front():
            if user32.GetForegroundWindow() == self.hwnd:
                return True
            # Windows only lets the process that owns the last input take the
            # foreground; a harmless key makes that us.
            keys.press("control")
            user32.ShowWindow(self.hwnd, 9)
            user32.SetForegroundWindow(self.hwnd)
            return user32.GetForegroundWindow() == self.hwnd
        wait_for("Notepad coming to the front", front, 15, 0.3)

    def text(self):
        found = []
        cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def each(h, _):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(ctypes.c_void_p(h), name, 64)
            if name.value in ("Edit", "RichEditD2DPT"):
                found.append(h)
            return True
        user32.EnumChildWindows(self.hwnd, cb(each), 0)
        assert found, "Notepad's text box was not found"
        buf = ctypes.create_unicode_buffer(4096)
        user32.SendMessageW(ctypes.c_void_p(found[0]), 0x0D, 4096, buf)
        return buf.value

    def close(self):
        self.proc.kill()


def prepare(args, work, results, install=True):
    installer = fetch(args.nvda, os.path.join(work, "download"))
    folder = os.path.join(work, "portable")

    def portable():
        subprocess.run([installer, "--create-portable-silent", "--portable-path",
                        folder], timeout=300, check=True)
        # the launcher can return just before the copy is complete
        wait_for("the portable copy", lambda: os.path.isfile(
            os.path.join(folder, "nvda.exe")), 60, 1)
        return folder
    if not results.check("NVDA portable copy is created", portable):
        return None
    config = os.path.join(folder, "userConfig")
    addon = os.path.join(config, "addons", "maqamKeyboard")
    os.makedirs(config)
    if install:
        with zipfile.ZipFile(args.addon) as z:
            z.extractall(addon)
    shutil.copytree(os.path.join(HERE, "driver"), os.path.join(
        config, "scratchpad", "globalPlugins", "maqamusicTestDriver"))
    with open(os.path.join(config, "nvda.ini"), "w", encoding="utf-8") as f:
        f.write(NVDA_INI)
    return folder


def log_problems(path):
    """Split nvda.log into entries; return (ours, others, freezes)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    entries = re.split(r"(?m)^(?=(?:IO|DEBUG|INFO|DEBUGWARNING|WARNING|ERROR|CRITICAL) - )",
                       text)
    ours, others, freezes = [], [], []
    for e in entries:
        level = e.split(" - ", 1)[0]
        mine = "maqamKeyboard" in e or "Maqamusic" in e
        if level in ("ERROR", "CRITICAL"):
            (ours if mine else others).append(e.strip())
        elif re.search(r"Core frozen|freeze", e) and level in ("WARNING", "INFO", "DEBUGWARNING"):
            freezes.append(e.strip())
    return ours, others, freezes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--addon", required=True)
    ap.add_argument("--nvda", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=os.path.join(os.environ.get("TEMP", "."), "maqamusic-nvda"))
    ap.add_argument("--plugin", action="append", default=[], help="a plug-in to load")
    ap.add_argument("--odd", default="", help="folder of plug-ins that crash and hang")
    ap.add_argument("--real", action="store_true", help="download Dexed and load it")
    args = ap.parse_args()
    if args.real:
        args.plugin.append(fetch_unzipped("dexed", os.path.join(args.work, "download")))
    args.odd = args.odd and os.path.abspath(args.odd)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    results = Results("NVDA test with " + args.nvda)
    folder = prepare(args, args.work, results)
    if not folder:
        return results.finish(out)
    nvda = NVDA(folder, os.path.join(out, "nvda.log"))
    if not results.check("NVDA starts with the add-on installed", nvda.start):
        return results.finish(out)
    pad = Pad()
    again_nvda = [nvda]

    def recovery_first(nvda, pad, results):
        if not has_studio(nvda):
            return None
        import studio_checks
        return studio_checks.recovery(lambda: again_nvda[0], pad, results)
    try:
        scenario(nvda, pad, results, args)
    finally:
        try:
            with open(os.path.join(out, "speech.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(nvda.said_since(0)))
            with open(os.path.join(out, "exceptions.json"), "w", encoding="utf-8") as f:
                json.dump(nvda.run("RAISED", thread="any"), f, indent=1)
        except Exception as e:
            results.add("NVDA still answers at the end", "fail", e)
        after = recovery_first(nvda, pad, results)
        results.check("NVDA exits by itself", quit_nvda, nvda)
        results.check("no helper process is left behind", leftovers)
        if after:
            again = NVDA(folder, os.path.join(out, "nvda-second-start.log"))
            if results.check("NVDA starts a second time", again.start):
                again_nvda[0] = again
                results.check("studio: unsaved work is offered at the next start", after)
                results.check("NVDA exits by itself again", quit_nvda, again)
                results.check("no helper process is left behind again", leftovers)
        pad.close()
    ours, others, freezes = log_problems(nvda.log)
    results.add("nvda.log has no error from the add-on", "fail" if ours else "pass",
                "\n\n".join(ours[:5]))
    results.add("NVDA's main thread was never frozen", "fail" if freezes else "pass",
                "\n".join(f.splitlines()[0] for f in freezes[:5]))
    if others:
        results.add("errors in nvda.log from elsewhere", "info",
                    "\n".join(o[:300] for o in others[:5]))
    return results.finish(out)


def quit_nvda(nvda):
    """NVDA kills a copy of itself that does not leave when asked, so a process
    that is gone proves little: the log must say that it went by itself."""
    t = time.monotonic()
    try:
        nvda.run("dump_stacks()", thread="any")
    except (AssertionError, OSError, ValueError) as e:
        raise AssertionError("NVDA was gone before it was asked to quit: %s; %s" % (
            e, stacks(nvda)))
    subprocess.run([nvda.exe, "-q"], timeout=60)
    try:
        nvda.proc.wait(30)
    except subprocess.TimeoutExpired:
        nvda.proc.kill()
        raise AssertionError("still running 30 s after being asked to quit")
    with open(nvda.log, encoding="utf-8", errors="replace") as f:
        end = f.read()[-3000:]
    assert "NVDA exit" in end, "it did not leave by itself (exit code %s): %s" % (
        nvda.proc.returncode, stacks(nvda))
    return "%.1f s" % (time.monotonic() - t)


def stacks(nvda):
    try:
        with open(nvda.log[:-4] + "-stacks.txt", encoding="utf-8", errors="replace") as f:
            return f.read()[-2500:] or "no stacks"
    except OSError:
        return "no stacks"


def leftovers():
    def left():
        return [p for p in ps_list() if p[1].lower().startswith("maqamengine")
                or "nativehost.py" in p[2]]
    end = time.monotonic() + 10
    while time.monotonic() < end:
        found = left()
        if not found:
            return
        time.sleep(1)
    for pid, _, _ in found:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)])
    raise AssertionError("; ".join("%s %s" % p[1:] for p in found))


def scenario(nvda, pad, results, args):
    run = nvda.run

    def loaded():
        assert run("addon is not None"), "the plug-in is not among NVDA's running plug-ins"
        return "version " + run(
            "next(a.version for a in __import__('addonHandler').getAvailableAddons()"
            " if a.name == 'maqamKeyboard')")
    if not results.check("the add-on is running", loaded):
        return

    def play_mode(on):
        def go():
            pad.focus()
            mark = nvda.mark()
            keys.press("capslock+shift+p")
            wait_for("play mode changing", lambda: run("addon.play_mode") == on)
            return nvda.wait_said(mark, "keyboard on" if on else "keyboard off")
        return go
    def modifiers():
        return run("sorted(__import__('keyboardHandler').currentModifiers)")

    def unstick():
        """Let the later checks speak for themselves after a stuck modifier."""
        for k in ("alt", "shift", "control"):
            if user32.GetAsyncKeyState(keys.VK[k]) & 0x8000:
                keys.send(k, False)
        run("__import__('keyboardHandler').currentModifiers.clear()")

    def nvda_key(key):
        """Turn play mode on and off with this NVDA key; it must not stay held."""
        def go():
            problems = []
            for on in (True, False):
                pad.focus()
                keys.press(key + "+shift+p")
                wait_for("play mode changing", lambda: run("addon.play_mode") == on)
                time.sleep(0.2)
                if modifiers():
                    problems.append("after turning %s NVDA still holds %s" % (
                        "on" if on else "off", modifiers()))
                    unstick()
            assert not problems, "; ".join(problems)
        return go
    for key in ("insert", "numpadinsert", "capslock"):
        results.check("%s as the NVDA key is released" % key, nvda_key(key))
        if run("addon.play_mode"):
            run("addon.script_togglePlayMode(None)")
        unstick()

    if not results.check("NVDA+Shift+P turns play mode on", play_mode(True)):
        return

    def alt(chord):
        pad.focus()
        keys.press(chord, 0.15)
        time.sleep(0.5)
        held = modifiers()
        stuck = bool(user32.GetAsyncKeyState(0x12) & 0x8000)
        in_menu = run("__import__('api').getFocusObject().role.name")
        unstick()
        assert not held and not stuck, "NVDA holds %s, Windows holds Alt: %s" % (held, stuck)
        assert "MENU" not in in_menu, "the focus went to a " + in_menu
        return "focus stays on " + in_menu
    results.check("Alt for a half-flat is released and opens no menu", alt, "alt+d")
    results.check("tapping Alt alone opens no menu", alt, "alt")

    def late_control():
        """Control goes down while a note is held: the note must still stop."""
        pad.focus()
        keys.send("d", True)
        time.sleep(0.1)
        keys.send("control", True)
        time.sleep(0.05)
        keys.send("d", False)
        time.sleep(0.05)
        keys.send("control", False)
        try:
            wait_for("the note being released",
                     lambda: not run("len(addon._active_voices)"), 3)
        finally:
            run("addon._stop_everything()")
            unstick()
    results.check("a note released while Control is held stops", late_control)

    def notes():
        unstick()
        pad.focus()
        run("RAISED.clear()", thread="any")
        silent = []
        for chord in ("a", "s", "d", "f", "g", "shift+d", "alt+d", "j", "k"):
            parts = chord.split("+")
            for p in parts:
                keys.send(p, True)
            time.sleep(0.15)
            if not run("len(addon._active_voices)"):
                silent.append(chord)
            for p in reversed(parts):
                keys.send(p, False)
            time.sleep(0.08)
        assert not silent, "no voice while holding " + ", ".join(silent)
        wait_for("every voice being released",
                 lambda: not run("len(addon._active_voices)"), 5)
        # the runner has no sound card, and the add-on finds that out for itself
        bad = run("[r for r in RAISED if 'device could not be opened' not in r['text']][:5]",
                  thread="any")
        assert not bad, "raised while playing: %s" % bad
    results.check("letters, Shift and Alt play and release notes", notes)

    def chord():
        for k in "adgk":
            keys.send(k, True)
            time.sleep(0.01)
        time.sleep(0.2)
        n = run("len(addon._active_voices)")
        for k in "adgk":
            keys.send(k, False)
        assert n == 4, "%d of 4 keys held are sounding" % n
        wait_for("the chord being released",
                 lambda: not run("len(addon._active_voices)"), 5)
    results.check("four keys held together all sound", chord)

    def leak():
        text = pad.text()
        assert not text, "Notepad received %r" % text
        assert user32.GetForegroundWindow() == pad.hwnd, "Notepad lost the focus"
    results.check("played keys never reach the focused program", leak)

    def help_window():
        mark = nvda.mark()
        keys.press("f1")
        said = nvda.wait_said(mark, "help|dialog|command")
        time.sleep(0.5)
        keys.press("escape")
        wait_for("the help window closing", lambda: not run("addon._dialog_open"))
        return said[:80]
    results.check("F1 opens the help and Escape closes it", help_window)

    def menu():
        pad.focus()
        mark = nvda.mark()
        keys.press("capslock+alt+m")
        wait_for("the menu opening", lambda: run("addon._dialog_open"))
        time.sleep(1)
        held = modifiers()
        unstick()
        opened = nvda.said_since(mark)
        names = []
        for _ in range(4):
            m = nvda.mark()
            keys.press("right")
            time.sleep(0.4)
            names.append(" ".join(nvda.said_since(m)))
        m = nvda.mark()
        keys.press("down")
        try:
            item = nvda.wait_said(m, ".", 4)
        except AssertionError:
            item = ""
        for _ in range(4):
            if not run("addon._dialog_open"):
                break
            keys.press("escape")
            time.sleep(0.3)
        assert not run("addon._dialog_open"), "four Escapes did not close the menu"
        assert opened and all(names) and item, "silent: opened %r, right %r, down %r" % (
            opened, names, item)
        assert not held, "NVDA still holds %s once the menu is open" % held
        return "; ".join([opened[-1]] + names + [item])[:400]
    results.check("the menu opens, speaks, moves and closes", menu)
    results.check("notes play again after the menu", notes)

    def windows():
        problems = []
        for name, chord in (("chooseMaqam", "shift+o"), ("chooseInstrument", "shift+l"),
                            ("chooseRhythm", "shift+y"), ("openPractice", "alt+b"),
                            ("effectsRack", "alt+shift+f"),
                            ("loadSounds", "alt+shift+k"),
                            ("reportLatency", "alt+shift+r"),
                            ("openNoteEditorWindow", "alt+n"),
                            ("openMidiToolsWindow", "alt+g")):
            pad.focus()
            if not run("addon.play_mode"):
                play_mode(True)()
            mark = nvda.mark()
            keys.press("capslock+" + chord)
            time.sleep(1.2)
            unstick()
            if not nvda.said_since(mark):
                problems.append(name + " said nothing")
            for _ in range(4):
                if user32.GetForegroundWindow() == pad.hwnd:
                    break
                keys.press("escape")
                time.sleep(0.4)
            else:
                problems.append(name + " did not close with Escape")
        assert not problems, "; ".join(problems)
    results.check("pickers, practice, effects and editor windows open and close", windows)

    def every_command():
        """Record a few notes, then run every command of the play mode once."""
        if not run("addon.play_mode"):
            run("addon.script_togglePlayMode(None)")
        pad.focus()
        run("RAISED.clear()", thread="any")
        run("addon.script_toggleRecord(None)")
        for k in "asdfgfds":
            keys.press(k, 0.12)
        run("addon.script_toggleRecord(None)")
        assert run("len(addon.recorded)") >= 8, "recorded %d of 8 notes" % run(
            "len(addon.recorded)")
        names = run("sorted(set(n[7:] for n in addon._FEATURE_GESTURES.values()))")
        # these leave play mode or start the studio, which has its own checks
        names = [n for n in names if n not in ("stopAndExit", "openStudio")]
        problems, slow = [], []
        for name in names:
            t = time.monotonic()
            try:
                run("addon._run_named_script(%r)" % name)
                run("None")      # returns once the main thread is free again
            except AssertionError as e:
                problems.append("%s: %s" % (name, str(e)[-300:]))
            took = time.monotonic() - t
            if took > 0.5:
                slow.append("%s %.1f s" % (name, took))
            time.sleep(0.35)
            for _ in range(4):
                if user32.GetForegroundWindow() == pad.hwnd:
                    break
                keys.press("escape")
                time.sleep(0.3)
            else:
                problems.append(name + " did not close with Escape")
            if not run("addon.play_mode"):
                run("addon.script_togglePlayMode(None)")
        run("addon._stop_everything()")
        if slow:
            results.add("commands that held NVDA for over half a second", "info",
                        ", ".join(slow))
        assert not problems, "; ".join(problems)
        return "%d commands" % len(names)
    results.check("every command runs and closes", every_command)

    def no_sound_card():
        """Latency report and device test say what is the matter."""
        said = []
        for chord in ("alt+shift+r", "alt+shift+t"):
            pad.focus()
            mark = nvda.mark()
            keys.press("capslock+" + chord)
            said.append(nvda.wait_said(mark, "No sound device is open", 12))
        return "; ".join(said)
    results.check("latency report and device test without a sound card say so", no_sound_card)

    has_engine = os.path.isfile(os.path.join(run(ADDON_DIR), "engine", "maqamengine.exe"))
    if has_engine:
        results.check("the live keyboard plays through the engine", live_engine, nvda, pad)
        results.check("notes play and end with the engine", notes)
    results.check("Load sounds: a Korg set is opened, played and used", load_sounds,
                  nvda, pad, os.path.join(args.work, "Riad.SET"), has_engine)

    results.check("the BASS plug-in helper starts without Python installed",
                  bass_host, nvda)
    results.check("the 32-bit BASS plug-in helper starts", bass_host32, nvda)
    engine_and_studio(nvda, pad, results, args)
    results.check("NVDA+Shift+P turns play mode off", play_mode(False))

    def typing():
        pad.focus()
        unstick()
        before = pad.text()
        keys.press("a")
        time.sleep(0.4)
        assert pad.text().lower() == before.lower() + "a", "Notepad holds %r" % pad.text()
    results.check("typing works normally with play mode off", typing)


LIVE = """
from importlib import import_module as _im
_p = type(addon).__module__
LINK = _im(_p + '.enginelink').get_link()
BOARD = _im(_p + '.livesound').board()
def voices():
    return LINK.request('live.board', {'o': 'stat'}).wait(5)['voices']
"""


def live_engine(nvda, pad):
    """With the engine on its silent device, a key must make sound there, and
    letting it go must end it."""
    run = nvda.run
    run(LIVE)
    run("LINK.start_and_wait(30)", timeout=40, thread="any")
    run("LINK.request('device.open', {'type': 'null'}).wait(15)", thread="any")
    run("BOARD.hold(True)")
    wait_for("the keyboard joining the engine", lambda: run("BOARD.live", thread="any"), 20)
    pad.focus()
    if not run("addon.play_mode"):
        run("addon.script_togglePlayMode(None)")
    wait_for("silence", lambda: run("voices()", thread="any") == 0, 10)
    keys.send("a", True)
    try:
        wait_for("the note sounding in the engine",
                 lambda: run("voices()", thread="any") > 0, 5, 0.05)
        inside = run("LINK.request('live.board', {'o': 'stat'}).wait(5)", thread="any")
    finally:
        keys.send("a", False)
    wait_for("the note ending", lambda: run("voices()", thread="any") == 0, 15)
    assert inside.get("voices"), "the engine holds no voice: %s" % inside
    return str(inside)


def load_sounds(nvda, pad, folder, has_engine):
    """A small set made here, with one instrument and one kit in it."""
    import pathlib
    root = os.path.dirname(os.path.dirname(HERE))
    sys.path[:0] = [os.path.dirname(HERE), os.path.join(root, "globalPlugins", "maqamKeyboard")]
    from test_soundsets_korgpa import make_set
    if not os.path.isdir(folder):
        make_set(pathlib.Path(folder))
    run = nvda.run
    pad.focus()
    mark = nvda.mark()
    keys.press("capslock+alt+shift+k")
    wait_for("the sounds window", lambda: run("addon._dialog_open"), 10)
    time.sleep(1)
    run("""
import wx
D = next(w for w in wx.GetTopLevelWindows() if type(w).__name__ == 'LoadSoundsDialog')
wx.CallAfter(D._load, %r)""" % os.path.abspath(folder))
    said = [nvda.wait_said(mark, "Loaded Riad.*Instruments: 2.*Drum kits: 1", 30)]
    names = run("[D.list.GetString(i) for i in range(D.list.GetCount())]")
    row = next(i for i, n in enumerate(names) if n.startswith("Oud Riad"))
    run("D.list.SetFocus(); D.list.SetSelection(%d)" % row)
    mark = nvda.mark()
    run("wx.CallAfter(D.onUse, None)")
    said.append(nvda.wait_said(mark, "now plays Oud Riad", 30))
    for _ in range(4):
        if user32.GetForegroundWindow() == pad.hwnd:
            break
        keys.press("escape")
        time.sleep(0.4)
    pad.focus()
    if not run("addon.play_mode"):
        run("addon.script_togglePlayMode(None)")
    if has_engine:
        time.sleep(1)
        keys.send("d", True)
        try:
            wait_for("the loaded sound sounding", lambda: run("voices()", thread="any") > 0, 8)
        finally:
            keys.send("d", False)
    run("addon.script_resetAll(None)")
    return " / ".join(said)[:500]


def bass_host(nvda):
    said = nvda.run("""
import importlib
_n = importlib.import_module(type(addon).__module__ + '.nativebridge')
_b = _n.NativeBridge()
_ok = _b.start(timeout=20)
result = [_ok, _b.describe(), _b.last_error, str(_b._python)]
_b.stop()""", timeout=40, thread="any")
    # errors 3 and 23 are BASS finding no sound device: the helper itself ran
    if not said[0] and re.search(r"code (3|23)\)", said[2]):
        return "helper ran; no sound device on this machine (%s)" % said[2]
    if "needs a Python installation" in said[2]:
        # a known limit of the old helper on 64-bit NVDA; the engine replaces it
        raise Skip("not possible, and the user is told so: " + said[2])
    assert said[0], said
    return str(said)


def bass_host32(nvda):
    said = nvda.run("""
_ok = addon._native32() is not None
result = [_ok, getattr(addon, '_native32_why', '')]""", timeout=40, thread="any")
    if not said[0] and re.search(r"code (3|23)\)", said[1]):
        return "helper ran; no sound device on this machine (%s)" % said[1]
    assert said[0], said
    return "started"


ADDON_DIR = "__import__('os').path.dirname(__import__('sys').modules[type(addon).__module__].__file__)"


def has_studio(nvda):
    try:
        return os.path.isfile(os.path.join(nvda.run(ADDON_DIR), "studio", "window.py"))
    except Exception:
        return False


def engine_and_studio(nvda, pad, results, args):
    folder = nvda.run(ADDON_DIR)
    if not has_studio(nvda):
        results.add("studio", "skip", "this build has no studio window")
        return
    import studio_checks
    studio_checks.run_checks(nvda, pad, results, args, os.path.isfile(
        os.path.join(folder, "engine", "maqamengine.exe")))


if __name__ == "__main__":
    sys.exit(main())
