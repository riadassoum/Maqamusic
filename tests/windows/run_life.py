# -*- coding: utf-8 -*-
"""The add-on's life on one computer: 3.9.3 is installed and used, the new
version is installed over it, spoken Arabic, played for a while, and removed.

    python run_life.py --old 3.9.3.nvda-addon --addon new.nvda-addon \\
        --nvda nvda-2026.1.1 --out logs [--minutes 6]

Installing and removing go through NVDA's own add-on code, in a throw-away
portable copy, with a restart of NVDA after each as on a user's computer.
"""

import argparse
import ctypes
import os
import re
import sys
import time
from ctypes import wintypes

import keys
from common import Results, wait_for
from run_nvda import NVDA, Pad, leftovers, log_problems, prepare, ps_list, quit_nvda, user32

INSTALLED = ("[[a.name, str(a.version), a.isRunning] for a in "
             "__import__('addonHandler').getAvailableAddons() if a.name == 'maqamKeyboard']")
# settings unlike the defaults, of every type
SETTINGS = {"defaultMaqam": 3, "defaultInstrument": 5, "tempo": 77, "transpose": -3,
            "noSustain": True, "concertPitch": 432, "droneNote": "fifth", "reverbOn": True,
            "bendRange": 5, "soundfontList": "C:\\sounds\\\u0639\u0648\u062f.sf2\t\u0639\u0648\u062f"}
ARABIC = re.compile("[\u0600-\u06ff]")


class _MEMORY(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (n, ctypes.c_size_t) for n in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


def usage(pid):
    """(private megabytes, handles, window objects) of a process."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = ctypes.c_void_p(k.OpenProcess(0x0410, False, pid))
    if not h.value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        m = _MEMORY(cb=ctypes.sizeof(_MEMORY))
        ok = ctypes.WinDLL("psapi").GetProcessMemoryInfo(h, ctypes.byref(m), m.cb)
        assert ok, "Windows does not tell the memory of %d" % pid
        count = wintypes.DWORD()
        k.GetProcessHandleCount(h, ctypes.byref(count))
        return (m.PrivateUsage / 1048576.0, count.value,
                user32.GetGuiResources(h, 0) + user32.GetGuiResources(h, 1))
    finally:
        k.CloseHandle(h)


def layout(hwnd, name):
    hkl = user32.LoadKeyboardLayoutW(name, 0)
    assert hkl, "Windows could not load the layout " + name
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x50, 0, ctypes.c_void_p(hkl))
    time.sleep(0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", required=True)
    ap.add_argument("--addon", required=True)
    ap.add_argument("--nvda", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--minutes", type=float, default=6)
    ap.add_argument("--work", default=os.path.join(os.environ.get("TEMP", "."), "maqamusic-life"))
    args = ap.parse_args()
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    results = Results("Upgrade, Arabic, long session and removal with " + args.nvda)
    folder = prepare(args, args.work, results, install=False)
    if folder:
        try:
            life(args, folder, out, results)
        finally:
            for pid, name, _cmd in ps_list():
                if name.lower() == "nvda.exe":
                    os.system("taskkill /F /PID %d" % pid)
    return results.finish(out)


def life(args, folder, out, results):
    starts = []
    pad = Pad()

    def start(language="en"):
        log = os.path.join(out, "nvda-%d.log" % (len(starts) + 1))
        n = NVDA(folder, log, language)
        n.start()
        starts.append(n)
        return n

    def stop():
        n = starts[-1]
        try:
            with open(n.log[:-4] + "-speech.txt", "w", encoding="utf-8") as f:
                f.write("\n".join(n.said_since(0)))
        finally:
            quit_nvda(n)
        leftovers()

    def install(path):
        starts[-1].run("__import__('addonStore.install', fromlist=['x']).installAddon(%r)"
                       % os.path.abspath(path), timeout=120)

    def old_one():
        n = start()
        install(args.old)
        stop()
        n = start()
        have = n.run(INSTALLED)
        assert have and have[0][2], "NVDA has %r" % have
        return "version " + have[0][1]
    if not results.check("3.9.3 installs in NVDA", old_one):
        return
    kept = {}

    def use_old():
        """Settings, a preset, a recording and a key of the user's own."""
        n = starts[-1]
        n.run("""
import config, inputCore, os, globalVars
c = config.conf['maqamKeyboard']
for k, v in %r.items():
    c[k] = v
for key in ('f7', 'f11'):
    inputCore.manager.userGestureMap.add('kb:nvda+control+shift+' + key,
                                         type(addon).__module__, 'GlobalPlugin',
                                         'togglePlayMode')
inputCore.manager.userGestureMap.save()
addon.script_togglePlayMode(None)
addon.script_savePreset1(None)
addon.script_toggleRecord(None)""" % SETTINGS)
        pad.focus()
        for k in "asdfgfds":
            keys.press(k, 0.12)
        n.run("addon.script_toggleRecord(None); addon.script_saveRecording(None)")
        time.sleep(1)
        kept["notes"] = n.run("len(addon.recorded)")
        kept["preset"] = n.run("str(c['preset1'])")
        kept["files"] = n.run(FILES)
        assert kept["notes"] >= 8 and kept["preset"] and any(
            "recordings" in f for f in kept["files"]), kept
        n.run("addon.script_togglePlayMode(None); config.conf.save()")
        return "%d notes; %s" % (kept["notes"], ", ".join(kept["files"]))
    used = results.check("3.9.3: settings, a preset, a recording and an own key are saved",
                         use_old)

    def upgrade():
        install(args.addon)
        stop()
        n = start()
        have = n.run(INSTALLED)
        assert have and have[0][2], "NVDA has %r" % have
        there = os.path.join(folder, "userConfig", "addons")
        names = sorted(os.listdir(there))
        assert names == ["maqamKeyboard"], "add-ons folder holds %s" % names
        assert os.path.isfile(os.path.join(there, "maqamKeyboard", "globalPlugins",
                                           "maqamKeyboard", "engine", "maqamengine.exe"))
        return "version " + have[0][1]
    if not results.check("the new version installs over 3.9.3", upgrade):
        return

    def still_there():
        n = starts[-1]
        now = n.run("[__import__('config').conf['maqamKeyboard'][k] for k in %r]"
                    % list(SETTINGS))
        lost = ["%s is %r, was %r" % (k, a, b)
                for (k, b), a in zip(SETTINGS.items(), now) if a != b]
        if n.run("str(__import__('config').conf['maqamKeyboard']['preset1'])") != kept["preset"]:
            lost.append("preset 1")
        lost += [f for f in kept["files"] if f not in n.run(FILES)]
        used = n.run("[addon.maqam, addon.instrument, addon.bpm, addon.transpose]")
        if used != [3, 5, 77, -3]:
            lost.append("maqam, instrument, tempo and transposition in use are %s" % used)
        assert not lost, "; ".join(lost)
        n.run("addon.recorded = []; addon.script_nextSavedRecording(None); "
              "addon.script_loadRecording(None)")
        time.sleep(1)
        got = n.run("len(addon.recorded)")
        assert got == kept["notes"], "%d of %d recorded notes came back" % (got, kept["notes"])
        # play mode uses F7 itself, and must still leave it to the user's choice
        for key in ("f11", "f7"):
            for on in (True, False):
                pad.focus()
                keys.press("capslock+control+shift+" + key)
                wait_for("the user's own key %s turning the keyboard %s" % (
                    key, "on" if on else "off"), lambda: n.run("addon.play_mode") == on, 5)
        return "%d settings, preset, recording, own keys" % len(SETTINGS)
    if used:
        results.check("the upgrade keeps settings, presets, recordings and own keys", still_there)
    else:
        results.add("the upgrade keeps settings, presets, recordings and own keys", "fail",
                    "nothing could be saved in 3.9.3 to compare with")

    results.check("NVDA quits after the upgrade and leaves no process", stop)

    def arabic_start():
        n = start("ar")
        lang = n.run("__import__('languageHandler').getLanguage()")
        assert lang.startswith("ar"), "NVDA speaks " + lang
        return lang
    if results.check("NVDA starts in Arabic", arabic_start):
        arabic(starts[-1], pad, results)
    results.check("NVDA in Arabic quits and leaves no process", stop)

    if results.check("NVDA starts for the long session", start):
        results.check("a long session: memory and handles stay level",
                      long_session, starts[-1], pad, args.minutes, results)

    def remove():
        """With the keyboard on and the studio open, as anybody might."""
        n = starts[-1]
        n.run("""
if not addon.play_mode: addon.script_togglePlayMode(None)
next(a for a in __import__('addonHandler').getAvailableAddons()
     if a.name == 'maqamKeyboard').requestRemove()""")
        stop()
        n = start()
        assert not n.run(INSTALLED), "NVDA still has it: %r" % n.run(INSTALLED)
        assert n.run("addon is None"), "it still runs"
        there = os.listdir(os.path.join(folder, "userConfig", "addons"))
        assert not there, "the add-ons folder still holds %s" % there
        left = [p for p in ps_list() if "maqam" in (p[1] + p[2]).lower()
                and "run_life" not in p[2] and not p[1].lower().startswith("nvda")]
        assert not left, left
        return "the user's own files stay: %s" % ", ".join(n.run(FILES))
    results.check("the add-on is removed without a trace of the program", remove)

    def types():
        pad.focus()
        layout(pad.hwnd, "00000409")
        before = pad.text()
        keys.press("a")
        time.sleep(0.4)
        assert pad.text().lower() == before.lower() + "a", pad.text()
    results.check("typing is normal afterwards", types)
    results.check("NVDA quits at the end", stop)
    pad.close()

    ours, freezes = [], []
    for n in starts:
        a, _others, f = log_problems(n.log)
        name = os.path.basename(n.log)
        # an error of the old version is not ours to answer for
        if name not in ("nvda-1.log", "nvda-2.log"):
            ours += ["%s: %s" % (name, x) for x in a]
        freezes += ["%s: %s" % (name, x.splitlines()[0]) for x in f]
    results.add("no log has an error from the add-on", "fail" if ours else "pass",
                "\n\n".join(ours[:5]))
    results.add("NVDA's main thread was never frozen", "fail" if freezes else "pass",
                "\n".join(freezes[:5]))


FILES = ("[__import__('os').path.join(d, f).split('maqamKeyboard', 1)[1] for d, _s, fs in "
         "__import__('os').walk(__import__('os').path.join(__import__('globalVars')"
         ".appArgs.configPath, 'maqamKeyboard')) for f in fs]")


def arabic(nvda, pad, results):
    run = nvda.run

    def toggled(on):
        mark = nvda.mark()
        keys.press("capslock+shift+p")
        wait_for("play mode changing", lambda: run("addon.play_mode") == on, 5)
        time.sleep(1.5)
        text = " ".join(nvda.said_since(mark))
        assert ARABIC.search(text), "NVDA said %r" % text
        return text

    def play():
        """The letters keep their places on an Arabic layout."""
        pad.focus()
        layout(pad.hwnd, "00000401")
        before = pad.text()
        said = toggled(True)
        silent = []
        run("RAISED.clear()", thread="any")
        # A S D F G J K by position: Arabic letters on this layout
        for code in (0x1E, 0x1F, 0x20, 0x21, 0x22, 0x24, 0x25):
            keys.scan(code, True)
            time.sleep(0.15)
            if not run("len(addon._active_voices)"):
                silent.append("%02x" % code)
            keys.scan(code, False)
            time.sleep(0.08)
        try:
            assert not silent, "no voice for the keys at positions " + ", ".join(silent)
            wait_for("every voice being released",
                     lambda: not run("len(addon._active_voices)"), 5)
            assert pad.text() == before, "Notepad received %r" % pad.text()
        finally:
            toggled(False)
        return said
    results.check("Arabic NVDA and Arabic layout: the keyboard plays", play)

    def menu():
        pad.focus()
        toggled(True)
        mark = nvda.mark()
        keys.press("capslock+alt+m")
        wait_for("the menu opening", lambda: run("addon._dialog_open"))
        time.sleep(1)
        # menus run from right to left here, so Left is the next one
        for key in ("left", "down", "down"):
            keys.press(key)
            time.sleep(0.5)
        said = nvda.said_since(mark)
        for _ in range(5):
            if not run("addon._dialog_open"):
                break
            keys.press("escape")
            time.sleep(0.3)
        toggled(False)
        latin = [s for s in said if not ARABIC.search(s)]
        assert said and not latin, "not in Arabic: %r" % latin
        return "; ".join(said)[:300]
    results.check("Arabic: the main menu", menu)

    def studio():
        from studio_checks import SETUP
        run(SETUP)
        toggled(True)
        pad.focus()
        layout(pad.hwnd, "00000401")
        mark = nvda.mark()
        keys.press("capslock+alt+shift+d")
        wait_for("the studio opening", lambda: run("bool(W._frame)"), 20)
        time.sleep(1.5)
        said = " ".join(nvda.said_since(mark))
        names = run("[c.name for c in W._frame.commands] + [c.help for c in W._frame.commands]")
        run("W._frame.finish()")
        toggled(False)
        latin = [n for n in names if not ARABIC.search(n)]
        assert ARABIC.search(said), "it said %r" % said
        assert not latin, "%d of %d names and explanations are not in Arabic: %s" % (
            len(latin), len(names), "; ".join(latin[:8]))
        return said[:200]
    results.check("Arabic: the studio's commands and explanations", studio)


def long_session(nvda, pad, minutes, results):
    """Playing, changing sounds, and the studio opened, played and closed again
    and again. The first third is warming up; after that nothing may keep
    growing."""
    from studio_checks import SETUP
    run = nvda.run
    run(SETUP)
    rows, rounds = [], 0
    end = time.monotonic() + minutes * 60

    def engine_pid():
        return next((p[0] for p in ps_list() if p[1].lower() == "maqamengine.exe"), None)
    while time.monotonic() < end:
        rounds += 1
        pad.focus()
        layout(pad.hwnd, "00000409")
        if not run("addon.play_mode"):
            run("addon.script_togglePlayMode(None)")
        for k in "asdfghjk" * 3:
            keys.press(k, 0.03)
        run("addon.script_nextInstrument(None)")
        run("addon.script_nextMaqam(None)")
        run("W.open_studio(addon._msg, __import__('os').path.join("
            "__import__('globalVars').appArgs.configPath, 'maqamKeyboard'))")
        wait_for("the studio opening", lambda: run("bool(W._frame)"), 20)
        wait_for("the engine running", lambda: run("bool(E.get_link().ready)"), 30)
        run("""
s = W._frame.studio
s.add_track('Long')
s.insert_midi_item()
for i in range(8): s.add_note(6900 + 50 * i, 0.5, 0.8, i * 0.5)
s.play_stop()""")
        time.sleep(1.5)
        pid = engine_pid()
        engine = usage(pid) if pid else None
        run("s.stop(); W._frame.finish()")
        wait_for("the studio closing", lambda: not run("bool(W._frame)"), 10)
        time.sleep(0.5)
        rows.append((time.monotonic(), usage(nvda.proc.pid), engine))
    run("addon._stop_everything()")
    if run("addon.play_mode"):
        run("addon.script_togglePlayMode(None)")
    warm = rows[len(rows) // 3:]
    assert len(warm) >= 6, "only %d rounds" % rounds
    third = max(2, len(warm) // 3)

    def grown(who, what):
        """Mean of the last third against the first, after warming up."""
        x = [r[who][what] for r in warm if r[who]]
        return sum(x[-third:]) / len(x[-third:]) - sum(x[:third]) / len(x[:third])
    text = "%d rounds; NVDA %.0f MB, grew %+.1f MB, %+.0f handles, %+.0f window objects" % (
        rounds, warm[-1][1][0], grown(1, 0), grown(1, 1), grown(1, 2))
    # A leak worth the name repeats with every round.
    per = len(warm) * 2 / 3.0
    problems = []
    for who, name in ((1, "NVDA"), (2, "the engine")):
        if not any(r[who] for r in warm):
            problems.append("no memory reading of " + name)
            continue
        for what, unit, limit in ((0, "MB", 0.5), (1, "handles", 1), (2, "window objects", 1)):
            if grown(who, what) / per > limit:
                problems.append("%s grows by %.2f %s a round" % (
                    name, grown(who, what) / per, unit))
    last = warm[-1][2]
    if last:
        text += "; engine %.0f MB, %d handles" % last[:2]
    assert not problems, "%s (%s)" % ("; ".join(problems), text)
    return text


if __name__ == "__main__":
    sys.exit(main())
