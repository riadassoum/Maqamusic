# -*- coding: UTF-8 -*-
"""Drives the real studio window with real wxPython and the stand-in engine.

Run by test_studio_window.py in a process of its own, because the rest of the
tests replace wx by a stub. Needs a display (xvfb-run is enough).
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, os.pardir, "globalPlugins", "maqamKeyboard"))

import wx  # noqa: E402

import enginelink  # noqa: E402
from studio import commands, model, window  # noqa: E402

COMMAND = [os.environ["MAQAM_ENGINE"]] if os.environ.get("MAQAM_ENGINE") else [
    sys.executable, "-u", os.path.join(HERE, "fake_engine.py")]
spoken, failures, slow = [], [], []
app = wx.App()
folder = tempfile.mkdtemp()
os.makedirs(os.path.join(folder, "recordings"))
link = enginelink.EngineLink(COMMAND)
enginelink._log_exception = lambda what: failures.append(
    "%s: %s" % (what, __import__("traceback").format_exc()))


def pump(seconds=0.05, until=None):
    end = time.monotonic() + (8.0 if until else seconds)
    while time.monotonic() < end:
        app.Yield(True)
        if until and until():
            return True
        time.sleep(0.005)
    return not until


def said(part):
    return any(part in x for x in spoken)


def expect(test, what):
    if not test:
        failures.append("%s; spoken last: %r" % (what, spoken[-4:]))


CODES = {v: k for k, v in window._KEY_NAMES.items() if k != wx.WXK_NUMPAD_ENTER}


def press(key, target=None, kind=wx.wxEVT_CHAR_HOOK):
    """Send a chord to a window the way wx does."""
    parts = key.split("+")
    e = wx.KeyEvent(kind)
    e.SetKeyCode(CODES.get(parts[-1]) or ord(parts[-1]))
    e.SetControlDown("Ctrl" in parts[:-1])
    e.SetShiftDown("Shift" in parts[:-1])
    e.SetAltDown("Alt" in parts[:-1])
    target = target or frame
    e.SetEventObject(target)
    began = time.monotonic()
    target.GetEventHandler().ProcessEvent(e)
    took = time.monotonic() - began
    if took > 0.05 and not modal[0]:
        slow.append((key, round(took, 3)))
    app.Yield(True)


modal = [0]


def with_dialog(open_it, use, end=wx.ID_CANCEL):
    """Open a modal dialog and, once it is up, hand it to use()."""
    ran = []

    def later():
        dialogs = [w for w in wx.GetTopLevelWindows() if isinstance(w, wx.Dialog) and w.IsModal()]
        if not dialogs:
            return
        d = dialogs[-1]
        ran.append(d.GetTitle())
        try:
            use(d)
        except Exception:
            failures.append(__import__("traceback").format_exc())
        # On Windows a dialog that has just answered still counts as modal, and
        # a second EndModal would replace its answer.
        if d and d.IsModal() and not d.GetReturnCode():
            d.EndModal(end)
    modal[0] += 1
    wx.CallLater(120, later)
    open_it()
    modal[0] -= 1
    pump(0.25)
    if not ran:
        failures.append("no dialog came up for %r" % open_it)
    return ran


def answers(**fields):
    def use(d):
        for name, value in fields.items():
            c = d.controls[name]
            c.SetSelection(value) if isinstance(c, wx.Choice) else c.SetValue(value)
    return use


def text(value):
    def use(d):
        d.SetValue(value)
    return use


def nothing(d):
    pass


frame = window.open_studio(spoken.append, folder, link=link)
s = frame.studio
pump(until=lambda: link.ready)
expect(window.open_studio(spoken.append, folder) is frame, "opening twice gives one window")

# Every control a screen reader meets has a name.
expect(frame.tracks.GetName() and frame.items.GetName(), "lists are named")
expect("Rast" in frame.studio.where_text(True), "where am I")

# Rows are kept quiet for NVDA by their window; anything else is left alone.
class Thing(object):
    windowHandle = frame.tracks.GetHandle()


window._quiet, chosen = "quiet", []
window.choose_overlay(Thing(), chosen)
expect(chosen == ["quiet"], "our rows get the overlay")
Thing.windowHandle, chosen = 1, []
window.choose_overlay(Thing(), chosen)
expect(chosen == [], "other objects do not")

# A whole small session by keys alone.
s.new_project(("ready", "takht"))
pump(until=lambda: len(s.sync.info) == 8)
expect(frame.tracks.GetItemCount() == 8, "takht shows its tracks and the master")
expect(frame.tracks.GetItemText(0).startswith("1, Oud"), "first row is the oud")
press("N")
expect(said("New item, bar 1, beat 1, 4 beats"), "N makes an item")
press("F9")
expect(said("Keyboard plays Rast"), "F9 turns to musical keys")
press("A")
expect(len(s.project.tracks) == 7, "a musical key runs no command")
press("A", frame.tracks, wx.wxEVT_KEY_DOWN)
press("A", frame.tracks, wx.wxEVT_KEY_DOWN)
expect(len(frame._down) == 1 and frame._down["A"], "a held key plays once")
press("A", frame.tracks, wx.wxEVT_KEY_UP)
expect(not frame._down, "letting go ends the note")
press("F9")
press("Shift+I")
for degree in (0, 2, 4):
    s.link.note_on(60 + degree, -50 if degree == 2 else 0)
    pump(0.12)
press("Shift+I")
expect([n.pitch for n in s.current_item().take.notes] == [6000, 6150, 6400], "step input")
press("Home")
press("Ctrl+PageDown")
expect(spoken[-1].startswith("beat 2"), "beat 2")
press("PageDown")
expect(spoken[-1] == "bar 2", "bar 2")
press("F5")
expect(spoken[-1] == "muted" and "muted" in frame.tracks.GetItemText(0), "mute")
press("Alt+Down")
expect(spoken[-1] == "-1 dB", "volume")
press("Ctrl+Z")
press("Ctrl+Z")
expect(spoken[-1] == "Undone: Mute" and "muted" not in frame.tracks.GetItemText(0), "undo")
frame.tracks.choose(1)
pump()
expect(s._track().name == "Qanun", "the list chooses the track")
frame.tracks.choose(0)
pump()
press("[")
press("PageDown")
press("]")
expect(spoken[-1].startswith("selected bar 2"), "time selection")
press("Space")
pump(0.3)
expect(s.transport == "playing", "plays")
press("Space")
expect(s.transport == "stopped", "stops")
press("F12")
press("Delete")
expect(spoken[-1].startswith("Delete items. Deletes"), "key describer says, does not do")
press("F12")
press("F1")
expect("Control+T adds a track" in spoken[-1], "help names the keys")
press("W")
with_dialog(lambda: press("W"), lambda d: expect("metre 4 4" in d.text.GetValue(), "full where"))

# Dialogs.
fid = s.project.tracks[0].fx[0].id


def in_params(d):
    pump(until=lambda: d.list.GetItemCount() == 3)
    expect(d.list.GetItemText(0) == "Cutoff, 2018 Hz", "real units: " + d.list.GetItemText(0))
    d.list.SetFocus()
    press("Right", d)
    pump(until=lambda: spoken[-1] == "2217 Hz")
    d.typed.SetValue("1020 Hz")
    d.set_text()
    pump(until=lambda: spoken[-1] == "1020 Hz")
    for _i in range(30):
        press("Right", d)
    pump(until=lambda: not d.sending and not d.waiting)
    expect(abs(d.current()["value"] - 0.3501) < 0.02, "thirty steps: %r" % d.current()["value"])
    d.words.SetValue("mix")
    expect(d.list.GetItemCount() == 1, "filter")
    press("Ctrl+F", d)
    expect(spoken[-1] == "favourite", "favourite")
    with_dialog(lambda: press("Ctrl+M", d), lambda a: expect(
        a.what.GetStringSelection() == "Mix", "automate opens on the parameter"))
    press("F1", d)
    expect("400 Hz" in spoken[-1], "help in a dialog")


pump(until=lambda: s.sync.live.get(fid, ("",))[0])
with_dialog(lambda: press("Alt+Enter"), in_params)


def in_presets(d):
    pump(until=lambda: d.list.GetItemCount() == 3)
    d.list.choose(2)
    d.load()
    pump(until=lambda: spoken[-1] == "Buzuq")
    with_dialog(d.save, text("My sound"), wx.ID_OK)
    pump(until=lambda: d.list.GetItemCount() == 4)
    expect(d.list.GetItemText(0) == "My sound, mine", "own preset comes first")


with_dialog(lambda: press("Alt+P"), in_presets)


def browse(d):
    d.words.SetValue("reverb")
    expect(d.list.GetItemCount() == 1, "browser search")
    press("Ctrl+F", d)
    d.accept()


def in_chain(d):
    before = d.list.GetItemCount()
    with_dialog(d.insert, browse)
    pump(until=lambda: said("Reverb loaded"))
    expect(d.list.GetItemCount() == before + 1, "chain grew")
    press("B", d)
    expect(spoken[-1] == "bypassed" and "bypassed" in d.list.GetItemText(d.list.chosen()), "bypass")
    press("Ctrl+Up", d)
    expect("number 1 of 2" in spoken[-1] and d.list.chosen() == 0, "move follows")
    press("I", d)
    expect("REVERB" in spoken[-1].upper(), "details")
    press("Delete", d)
    expect(spoken[-1] == "Removed Reverb", "remove")
    with_dialog(d.more, nothing)


with_dialog(lambda: press("P"), in_chain)


def in_notes(d):
    expect(d.list.GetItemCount() == 3, "three notes")
    d.list.choose(1)
    pump()
    press("Alt+Shift+Up", d)
    expect(spoken[-1].startswith("D 4"), "quarter tone up")
    press("I", d)
    expect("of Rast" in spoken[-1], "degree")
    with_dialog(lambda: press("Q", d), answers(grid=3), wx.ID_OK)
    with_dialog(lambda: press("C", d), text("-37.5"), wx.ID_OK)
    expect(s.current_note().cents == -37.5, "cents typed")
    press("Delete", d)
    expect(d.list.GetItemCount() == 2, "note deleted")
    press("Ctrl+Z", d)
    expect(d.list.GetItemCount() == 3, "note back")
    with_dialog(lambda: press("T", d), nothing)


s.item_id = s.project.tracks[0].clips[0].id
with_dialog(lambda: press("Enter"), in_notes)


def in_automation(d):
    with_dialog(d.insert, text("-6"), wx.ID_OK)
    expect("-6 dB" in d.list.GetItemText(0), "point listed")
    press("=", d)
    expect(spoken[-1] == "-5 dB", "point changed")
    press("S", d)
    expect(spoken[-1] == "holds", "shape")


with_dialog(lambda: press("A"), in_automation)


def in_mixer(d):
    expect(d.vol.GetValue() == "0", "volume field")
    d.vol.SetValue("-3")
    d.typed(d.vol, s.set_volume, 1)
    expect(s._track().vol == -3, "typed volume")
    d.list.SetFocus()
    d.list.choose(1)
    pump()
    expect(d.pan.GetValue() == "-35", "fields follow the track")
    with_dialog(d.set_send, answers(level="-20"), wx.ID_OK)
    expect(s._track().sends[0]["level"] == -20, "send changed")


with_dialog(lambda: press("Ctrl+M"), in_mixer)
with_dialog(lambda: press("T"), answers(bpm="\u0669\u0660"), wx.ID_OK)
pump(0.3)
expect(s.project.bpm_at(0) == 90, "tempo typed with Arabic digits")
with_dialog(lambda: press("Q"), answers(maqam=1), wx.ID_OK)
expect(s.project.maqam_at(0)[0] == "Bayati", "maqam chosen")
with_dialog(lambda: press("Shift+Q"), answers(iqaa=5), wx.ID_OK)
expect(s.project.tracks[-1].clips or any(t.name.startswith("Darbuka 2") for t in s.project.tracks),
       "rhythm made")
with_dialog(frame.intonation, nothing)
with_dialog(lambda: press("Ctrl+T"), nothing, wx.ID_OK)
press("M")
with_dialog(lambda: press("Ctrl+Shift+M"), lambda d: expect(d.list.GetItemCount() == 1, "markers"))
with_dialog(lambda: press("F3"), lambda d: (d.words.SetValue("metronome loud"), expect(
    d.list.GetItemCount() == 1, "command search")))
with_dialog(lambda: press("Shift+F1"), lambda d: expect(
    "Control+S: Save." in d.text.GetValue(), "key list"))
with_dialog(lambda: press("Ctrl+N"), nothing)
with_dialog(lambda: press("Ctrl+Alt+R"), nothing)

# The sound device: exclusive mode asks, and No means no.
types = s.devices
box = []
s.devices(box.append)
pump(until=lambda: box)


def device_form(d):
    answers(exclusive=True)(d)
    wx.CallLater(200, lambda: [w.EndModal(wx.ID_NO) for w in wx.GetTopLevelWindows()
                               if isinstance(w, wx.MessageDialog)])


asked = []
real_yes, frame.ask_yes = frame.ask_yes, lambda q, buttons=0: asked.append(q) or wx.ID_NO
with_dialog(lambda: frame._choose_device(box[0]), answers(exclusive=True), wx.ID_OK)
expect(asked and "silences" in asked[0], "exclusive mode warns")
expect("exclusive" not in s.sync.device, "no exclusive mode without a yes")

# Every command that opens nothing runs without an error on an empty project.
quiet = [c for c in frame.commands if c.target == "studio"]
for project in (("ready", "takht"), None):
    s.new_project(project)
    pump(0.3)
    for c in quiet:
        frame.run(c)
        app.Yield(True)
    s.stop()

# A large project must stay quick: 10,000 notes on 20 tracks.
s.new_project()
for i in range(20):
    s.add_track("Big")
    c = model.Clip(model.Take("midi"), 0.0, 250.0)
    c.take.notes = [model.Note(k * 0.5, 0.4, 60 + k % 12, -50) for k in range(500)]
    s.project.track(s.track_id).clips.append(c)
s.history.commit("big")
pump(0.5)
del slow[:]
for key in ("F5", "Alt+Down", "Right", "Ctrl+Right", "S", "Ctrl+Z"):
    began = time.monotonic()
    press(key)
    print("large project, %s: %d ms" % (key, (time.monotonic() - began) * 1000))

# Closing: Cancel stays, forced closing keeps a recovery copy.
frame.ask_yes = lambda q, buttons=0: wx.ID_CANCEL
s.add_track("Precious")
frame.Close()
pump()
expect(window._frame is frame, "Cancel keeps the window")
window.close_studio(quiet=True)
pump()
expect(window._frame is None, "closed")
link.stop(5)
found = os.listdir(os.path.join(folder, "studio", "autosave"))
expect(len(found) == 1, "recovery copy is kept: %r" % found)

link = enginelink.EngineLink(COMMAND)
wx.Dialog  # the question about recovery is answered with yes
window.StudioFrame.ask_yes = lambda self, q, buttons=0: wx.ID_YES
frame = window.open_studio(spoken.append, folder, link=link)
s = frame.studio
pump(until=lambda: s.project.tracks)
expect(s.project.tracks and s.project.tracks[-1].name == "Precious", "recovered")
import score as score_module  # noqa: E402
import sounds_help  # noqa: E402
import soundlibrary  # noqa: E402
sampled = sounds_help.write_sfz(folder, "Oud")
before = len(s.project.tracks)
frame.when_begun(lambda: frame.add_sampled("Oud", sampled))
pump(0.2)
t = s.project.track(s.track_id)
expect(t.name == "Oud" and t.instrument.desc["path"] == sampled, "a sampled track")
s.undo()
expect(len(s.project.tracks) == before, "undone")
frame.add_score(soundlibrary.style_score(sounds_help.Style(), score_module)[0], "Baladi")
expect(len(s.project.tracks) == before + 3, "a style as tracks: %d" % len(s.project.tracks))
window.StudioFrame.ask_yes = lambda self, q, buttons=0: wx.ID_NO
frame.Close()
pump()
expect(window._frame is None, "closed with No")
expect(not os.listdir(os.path.join(folder, "studio", "autosave")), "nothing left behind")
link.stop(5)
expect(not window.Rows.alive, "no list is remembered after closing")

for f in failures:
    print("FAILED:", f)
print("%d failures" % len(failures))
sys.exit(1 if failures else 0)
