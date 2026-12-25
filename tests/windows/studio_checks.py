# -*- coding: utf-8 -*-
"""The studio inside real NVDA, by real keys: part of run_nvda.py."""

import ctypes
import os
import re
import subprocess
import time

import keys
from common import Skip, wait_for

user32 = ctypes.windll.user32

# Commands with effects outside the studio, or that have checks of their own.
NOT_IN_THE_WALK = {"window.Close", "window.device", "window.restart_engine",
                   "window.new_project", "studio.record", "window.toggle_keys",
                   "window.toggle_key_help", "studio.keep_exclusive"}
# The music itself is the answer, or the first of several taps.
QUIET_BY_DESIGN = {"Play or stop", "Play the time selection", "Tap tempo"}
ARABIC = "00000401"

SETUP = """
import sys
_pkg = type(addon).__module__
from importlib import import_module
import_module(_pkg + '.enginelink')
import_module(_pkg + '.studio.window')
W = sys.modules[_pkg + '.studio.window']
E = sys.modules[_pkg + '.enginelink']
"""


def title():
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(hwnd, buf, 300)
    return buf.value




def run_checks(nvda, pad, results, args, has_engine):
    run = nvda.run
    run(SETUP)
    folder = run("__import__('os').path.join(W._frame.studio.folder) if W._frame else "
                 "__import__('os').path.join(__import__('globalVars').appArgs.configPath, "
                 "'maqamKeyboard', 'studio')")

    def in_studio():
        # by window, not by title: the studio's questions carry its title too
        hwnd = run("W._frame.GetHandle() if W._frame else 0")
        return bool(hwnd) and user32.GetForegroundWindow() == hwnd

    def quiet(seconds=0.35, timeout=6):
        """Wait until NVDA has said nothing new for a moment."""
        end, last, since = time.monotonic() + timeout, nvda.mark(), time.monotonic()
        while time.monotonic() < end and time.monotonic() - since < seconds:
            time.sleep(0.05)
            now = nvda.mark()
            if now != last:
                last, since = now, time.monotonic()

    def said_after(chord):
        mark = nvda.mark()
        keys.press(chord)
        quiet()
        return [s for s in nvda.said_since(mark)]

    def back(name="the studio"):
        for _ in range(6):
            if in_studio():
                return
            keys.press("escape")
            time.sleep(0.4)
        raise AssertionError("%s: Escape does not lead back to the studio; now in %r" % (
            name, title()))

    def open_it():
        if not run("addon.play_mode"):
            run("addon.script_togglePlayMode(None)")
        pad.focus()
        mark = nvda.mark()
        t = time.monotonic()
        keys.press("capslock+alt+shift+d")
        wait_for("the studio coming to the front", in_studio, 20)
        took = time.monotonic() - t
        quiet(1.0)
        return "%.1f s; said: %s" % (took, " / ".join(nvda.said_since(mark))[:400])

    def close_it():
        if not run("bool(W._frame)"):
            return "already closed"
        user32.SetForegroundWindow(run("W._frame.GetHandle()"))
        back()
        mark = nvda.mark()
        keys.press("alt+f4")
        time.sleep(1)
        if run("bool(W._frame)"):
            keys.press("n")          # unsaved work: No
        wait_for("the studio closing", lambda: not run("bool(W._frame)"), 10)
        return " / ".join(nvda.said_since(mark))[:300]

    if not results.check("studio: NVDA+Alt+Shift+D opens it", open_it):
        return
    results.check("studio: it closes with Alt+F4", close_it)

    # From here on without a sound card on purpose.
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "settings.json"), "w", encoding="utf-8") as f:
        f.write('{"device": {"type": "null"}}')
    if not results.check("studio: it opens a second time", open_it):
        return

    if has_engine:
        def ready():
            wait_for("the engine running", lambda: run("bool(E.get_link().ready)"), 20)
            r = run("E.get_link().request('device.status', {}).wait(5)", thread="any")
            assert r.get("open"), "device.status says %s" % r
            return str(r)
        results.check("studio: the engine runs on the null device", ready)

    def walk():
        """Every command that has a key, pressed for real, in menu order."""
        table = run("[[c.id.split('(')[0], c.name, c.key, c.target] for c in W._frame.commands"
                    " if c.key]")
        silent, stuck = [], []
        run("RAISED.clear()", thread="any")
        done = 0
        # something to work on
        run("""
s = W._frame.studio
s.add_track('Walk')
s.insert_midi_item()
s.add_note(6900, 1.0, 0.8, 0.0)
W._frame.refresh()""")
        for cid, name, key, target in table:
            if cid in NOT_IN_THE_WALK:
                continue
            try:
                back(name)
            except AssertionError as e:
                stuck.append(str(e))
                break
            text = said_after(key)
            done += 1
            if not text and name not in QUIET_BY_DESIGN:
                silent.append("%s (%s)" % (name, key))
            if not run("bool(W._frame)"):
                stuck.append(name + " closed the studio")
                break
        if in_studio() is False:
            try:
                back("the last command")
            except AssertionError as e:
                stuck.append(str(e))
        assert not stuck, "; ".join(stuck)
        assert not silent, "%d of %d keys say nothing: %s" % (
            len(silent), done, ", ".join(silent))
        return "%d keys" % done
    results.check("studio: every key says something and leads back", walk)
    if not run("bool(W._frame)"):
        results.check("studio: it opens after the walk", open_it)

    def fresh(tracks=2):
        """An empty project with a few tracks, each with one item."""
        run("""
s = W._frame.studio
s._adopt(__import__(_pkg + '.studio.model', fromlist=['x']).Project())
for i in range(%d):
    s.add_track('Track %%d' %% (i + 1))
    s.insert_midi_item()
    s.add_note(6900, 1.0, 0.8, 0.0)
s.select_track(s.project.tracks[0].id)
W._frame.refresh()
W._frame.tracks.SetFocus()""" % tracks)
        back()
        quiet(0.8)

    def once():
        fresh()
        start = run("s.track_id")
        text = said_after("down")
        named = [t for t in text if "Track 2" in t or "Track 1" in t or "Master" in t]
        assert run("s.track_id") != start, "Down did not change the track: %r" % text
        assert len(named) == 1, "Down said %r" % text
        assert run("s.project.tracks[1].id == s.track_id"), "not on track 2"
        return str(text)
    results.check("studio: Down reads the next track once", once)

    def changes():
        """What a key changed is said once: not by the row as well."""
        fresh()
        said_after("down")
        wrong, heard = [], []
        for key in ("f5", "f6", "f7", "f8", "alt+up", "alt+right"):
            text = said_after(key)
            heard.append("%s %r" % (key, text))
            if len(text) != 1:
                wrong.append(heard[-1])
        assert not wrong, "; ".join(wrong)
        return "; ".join(heard)
    results.check("studio: a changed track is announced once", changes)

    def report_focus():
        text = " ".join(said_after("capslock+tab"))
        assert "Track 2" in text and "muted" in text, "NVDA+Tab said %r" % text
        return text
    results.check("studio: NVDA+Tab reads the row as it is now", report_focus)

    def layout(name):
        """[ ] M , . by position, under this keyboard layout."""
        def go():
            fresh(1)
            hkl = user32.LoadKeyboardLayoutW(name, 0)
            assert hkl, "Windows could not load the layout"
            hwnd = run("W._frame.GetHandle()")
            user32.SendMessageW(ctypes.c_void_p(hwnd), 0x50, 0, ctypes.c_void_p(hkl))
            time.sleep(0.5)
            low = run("__import__('ctypes').windll.user32.GetKeyboardLayout(0) & 0xFFFF")
            assert low == int(name, 16) & 0xFFFF, "the layout in use is %04x" % low
            keys.press_scan(0x32)                       # M: marker at 0
            keys.press("pagedown")
            keys.press_scan(0x32)                       # and one a bar later
            quiet()
            assert run("len(s.project.markers)") == 2, "%d markers after M twice" % run(
                "len(s.project.markers)")
            keys.press_scan(0x33)                       # comma: back
            quiet()
            assert run("s.cursor") == 0, "comma left the cursor at %s" % run("s.cursor")
            keys.press_scan(0x1A)                       # [
            keys.press_scan(0x34)                       # full stop: on
            quiet()
            assert run("s.cursor") > 0, "full stop did not move"
            keys.press_scan(0x1B)                       # ]
            quiet()
            got = run("s.time_selection")
            assert got and got[1] > got[0], "the time selection is %r" % (got,)
            return "time selection %s" % got
        return go
    results.check("studio: brackets, comma and full stop, English layout", layout("00000409"))
    results.check("studio: the same keys on an Arabic layout", layout(ARABIC))
    user32.SendMessageW(ctypes.c_void_p(run("W._frame.GetHandle()")), 0x50, 0,
                        ctypes.c_void_p(user32.LoadKeyboardLayoutW("00000409", 0)))

    def musical_keys():
        fresh(1)
        said_after("f9")
        keys.send("a", True)
        time.sleep(0.2)
        held = run("len(W._frame._down)")
        opened = not in_studio()
        keys.send("a", False)
        time.sleep(0.2)
        after = run("len(W._frame._down)")
        said_after("f9")
        assert not opened, "A opened a window while F9 was on"
        assert (held, after) == (1, 0), "notes held %d, after release %d" % (held, after)
        said_after("a")
        assert not in_studio(), "after F9 again, A did not open the automation"
        back()
    results.check("studio: F9 makes letters play, F9 again gives commands", musical_keys)

    def menus():
        back()
        said = []
        keys.press("alt")
        time.sleep(0.4)
        for _ in range(12):
            said.append(" ".join(said_after("right")))
        keys.press("escape")
        keys.press("escape")
        assert all(said), "a menu was silent: %r" % said
        back()
        return "; ".join(said)[:300]
    results.check("studio: its menu bar speaks", menus)

    if not has_engine:
        results.add("studio: sound", "skip", "this build has no engine")
        results.check("studio: it closes at the end", close_it)
        return

    def tune():
        """A track, notes with quarter tones, played and stopped by keys."""
        run("BUILTINS = E.get_link().request('plugin.builtins', {}).wait(5)", thread="any")
        run("""
s = W._frame.studio
P = __import__(_pkg + '.studio.plugins', fromlist=['x'])
s._adopt(__import__(_pkg + '.studio.model', fromlist=['x']).Project())
have = [d['uid'] for d in (BUILTINS if isinstance(BUILTINS, list) else BUILTINS['plugins'])]
result = s.add_track('Oud', desc=P.builtin('pluck') if 'pluck' in have else P.soundfont())
s.insert_midi_item()
s.preview = False
for i, p in enumerate((6900, 6950, 6850, 7150)):
    s.add_note(p, 1.0, 0.8, float(i))
W._frame.refresh()""")
        back()
        mark = nvda.mark()
        keys.press("home")
        keys.press("space")
        wait_for("the transport playing", lambda: run("s.transport") == "playing", 8)
        time.sleep(1.5)
        r = run("E.get_link().request('transport.status', {}).wait(5)", thread="any")
        assert r["beat"] > 0.5, "the engine's clock stands at %s" % r
        keys.press("space")
        wait_for("the transport stopping", lambda: run("s.transport") == "stopped", 5)
        said = " / ".join(nvda.said_since(mark))
        assert "clips" not in said, "one note at a time clips: " + said
        return "beat %.1f; said %s" % (r["beat"], said[:200])
    results.check("studio: a quarter-tone tune plays and stops with Space", tune)

    def parameters():
        """P, Enter and Right arrow: the value changes and is spoken."""
        back()
        chain = said_after("p")
        opened = said_after("enter")
        quiet(1.0)
        value = said_after("right")
        for _ in range(3):
            if in_studio():
                break
            keys.press("escape")
            time.sleep(0.4)
        back()
        assert chain and opened and value, "P %r, Enter %r, Right %r" % (chain, opened, value)
        return "P %r; Enter %r; Right %r" % (chain, opened, value)
    results.check("studio: plug-in list, parameters, Right arrow", parameters)

    out = os.path.abspath(args.out)

    def render():
        path = os.path.join(out, "studio-render.wav")
        run("""
DONE = []
s.render(%r, fmt='wav32f', done=DONE.append)""" % path)
        wait_for("the rendering", lambda: run("bool(DONE)"), 60)
        assert run("DONE[0]") is not False and os.path.isfile(path), "no file was made"
        from run_engine import cents_off, read_wav
        x, rate = read_wav(path)
        beat = 60.0 / run("s.project.tempo[0][1]")
        off = []
        for i, p in enumerate((6900, 6950, 6850, 7150)):
            part = x[int((i + 0.2) * beat * rate):int((i + 0.8) * beat * rate)]
            off.append(cents_off(part, rate, 440 * 2 ** ((p - 6900) / 1200.0)))
        text = "off by %s cents" % ", ".join("%+.1f" % c for c in off)
        assert max(map(abs, off)) < 5, text
        return text
    results.check("studio: the render has exact quarter tones", render)

    for path in args.plugin:
        def plugin(path=path):
            run("""
FOUND = []
E.get_link().job('plugin.scan', {'paths': [%r]}, lambda d: None,
                 lambda ok, r: FOUND.append([ok, r]))""" % path)
            wait_for("the scan", lambda: run("bool(FOUND)"), 180, 0.5)
            ok, r = run("FOUND[0]")
            assert ok and r["plugins"], r
            one = next(p for p in r["plugins"] if p.get("instrument"))
            for isolated in (False, True):
                mark = nvda.mark()
                run("s.add_track('Test'); s.add_fx(%r, isolated=%r)" % (one, isolated))
                said = nvda.wait_said(mark, re.escape(one["name"]) +
                                      " loaded|could not|crashed", 60)
                assert "loaded" in said, said
            return said
        results.check("studio: %s loads" % os.path.basename(path), plugin)

    def crash():
        """The engine is killed: the studio says so and brings it back."""
        mark = nvda.mark()
        subprocess.run(["taskkill", "/F", "/IM", "maqamengine.exe"], capture_output=True)
        first = nvda.wait_said(mark, "engine", 15)
        second = nvda.wait_said(mark, "is back", 40)
        r = run("E.get_link().request('transport.status', {}).wait(5)", thread="any")
        return "%s / %s / %s" % (first, second, r)
    results.check("studio: a killed engine is announced and restored", crash)
    results.check("studio: it closes at the end", close_it)


def recovery(current, pad, results):
    """NVDA quits with unsaved work in the studio; the next start offers it."""
    def leave():
        nvda = current()
        run = nvda.run
        run(SETUP)
        run("W.open_studio(addon._msg, __import__('os').path.join("
            "__import__('globalVars').appArgs.configPath, 'maqamKeyboard'))")
        wait_for("the studio opening", lambda: run("bool(W._frame)"))
        time.sleep(1)
        run("W._frame.studio.add_track('Unsaved oud')")
    if not results.check("studio: unsaved work, then NVDA quits", leave):
        return False

    def offered():
        nvda = current()
        run = nvda.run
        run(SETUP)
        mark = nvda.mark()
        run("__import__('wx').CallAfter(W.open_studio, addon._msg, __import__('os').path.join("
            "__import__('globalVars').appArgs.configPath, 'maqamKeyboard'))")
        said = nvda.wait_said(mark, "recover", 15)
        keys.press("y")
        wait_for("the project coming back", lambda: run(
            "any(t.name == 'Unsaved oud' for t in W._frame.studio.project.tracks)"), 10)
        run("W._frame.finish()")
        return said
    return offered
