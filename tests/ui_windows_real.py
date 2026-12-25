# -*- coding: utf-8 -*-
"""The add-on's windows with the real wxPython (run by test_ui_windows.py in a
process of its own, because the other tests replace wx with a stand-in)."""
import os
import sys
import tempfile
import threading
import time
import types
import unittest

import wx

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "globalPlugins", "maqamKeyboard"))

spoken = []
popups = []
ui = types.ModuleType("ui")
ui.message = spoken.append
gui = types.ModuleType("gui")
gui.mainFrame = types.SimpleNamespace(postPopup=lambda: popups.append(1))
sys.modules["ui"], sys.modules["gui"] = ui, gui

import convprogress  # noqa: E402
import editor  # noqa: E402
import editorwindow as ew  # noqa: E402
import maqamat  # noqa: E402
import maqamtheory  # noqa: E402
import menubar  # noqa: E402
import score  # noqa: E402
import sfzengine  # noqa: E402
import soundlibrary  # noqa: E402
import soundsdialog  # noqa: E402
import sounds_help  # noqa: E402
import trainer  # noqa: E402

app = wx.App()
wx.Log.EnableLogging(False)
root = wx.Frame(None)


class Key(object):
    """What wx hands to EVT_CHAR_HOOK on Windows: unshifted character, scan code."""

    def __init__(self, char="", code=None, shift=False, ctrl=False, alt=False, scan=0):
        self.uni = ord(char) if char else 0
        self.code = code if code is not None else (ord(char.upper()) if char else 0)
        self.shift, self.ctrl, self.alt, self.scan = shift, ctrl, alt, scan
        self.skipped = False

    def GetKeyCode(self): return self.code
    def GetUnicodeKey(self): return self.uni
    def GetRawKeyFlags(self): return self.scan << 16
    def ShiftDown(self): return self.shift
    def ControlDown(self): return self.ctrl
    def AltDown(self): return self.alt
    def Skip(self): self.skipped = True


def press(win, *args, **kw):
    k = Key(*args, **kw)
    win._on_char_hook(k)
    return k


def pump(seconds=0.05):
    end = time.time() + seconds
    loop = wx.GUIEventLoop()
    with wx.EventLoopActivator(loop):
        while time.time() < end:
            while loop.Pending():
                loop.Dispatch()
            app.ProcessPendingEvents()
            loop.ProcessIdle()
            time.sleep(0.005)


def make_score(tpq=480, tracks=2):
    s = score.Score(ticks_per_quarter=tpq)
    for t in range(tracks):
        tr = s.new_track(name="T%d" % t)
        for i in range(3):
            tr.add(score.Note(60 + i, i * tpq, tpq))
    return s


def every(win):
    for c in win.GetChildren():
        yield c
        for x in every(c):
            yield x


class Base(unittest.TestCase):
    def setUp(self):
        del spoken[:], popups[:]

    def tearDown(self):
        for w in wx.GetTopLevelWindows():
            if w is not root:
                w.Destroy()
        pump(0.02)

    def assertNamed(self, win):
        """NVDA names a field after the static text created just before it."""
        kids = [c for c in every(win)]
        for i, c in enumerate(kids):
            if isinstance(c, (wx.TextCtrl, wx.ListBox, wx.Choice, wx.Slider)):
                same = [k for k in kids[:i] if k.GetParent() is c.GetParent()]
                self.assertTrue(same and isinstance(same[-1], wx.StaticText)
                                and same[-1].GetLabel().strip(), c)


class NoteEditor(Base):
    def setUp(self):
        Base.setUp(self)
        self.ed = editor.ScoreEditor(make_score())
        self.host = types.SimpleNamespace(preview=lambda n: None, persist=lambda s: None,
                                          play_piece=lambda s: None)
        self.win = ew.NoteEditorWindow(root, self.ed, self.host)
        self.win.Show()

    def test_named_and_closes_with_escape(self):
        self.assertNamed(self.win)
        press(self.win, code=wx.WXK_ESCAPE)
        pump()
        self.assertFalse(self.win)
        self.assertEqual(len(popups), 1)

    def test_shift_comma_moves_the_note_and_does_not_shorten_it(self):
        self.ed.move(1)
        n = self.ed.current()
        press(self.win, ",", shift=True)
        self.assertEqual((n.start, n.duration), (0, 480))
        press(self.win, ",")
        self.assertEqual(n.duration, 240)

    def test_punctuation_works_on_an_arabic_layout(self):
        old = wx.Platform
        wx.Platform = "__WXMSW__"
        try:
            n = self.ed.current()
            press(self.win, u"\u062f", scan=0x1B)     # the ] key
            self.assertEqual(n.cents, 50)
            press(self.win, u"\u0632", scan=0x34)     # the full stop key
            self.assertEqual(n.duration, 960)
        finally:
            wx.Platform = old

    def test_shift_arrows_are_quarter_tones(self):
        n = self.ed.current()
        press(self.win, code=wx.WXK_LEFT, shift=True)
        self.assertEqual((n.pitch_midi, n.cents), (60, -50))

    def test_a_failure_is_spoken(self):
        self.ed.move = lambda d: 1 / 0
        press(self.win, code=wx.WXK_DOWN)
        self.assertEqual(spoken[-1], "That did not work.")

    def test_opening_again_replaces_the_window(self):
        second = ew.NoteEditorWindow(root, self.ed, self.host)
        pump()
        self.assertFalse(self.win)
        self.assertTrue(second)


class MidiTools(Base):
    def test_ctrl_c_copies_and_does_not_split_channels(self):
        ran = []
        host = types.SimpleNamespace(midi_name=lambda: "x", split_channels=lambda: ran.append(1),
                                     retune=lambda: False)
        win = ew.MidiToolsWindow(root, host)
        self.assertTrue(press(win, "c", ctrl=True).skipped)
        self.assertEqual(ran, [])
        press(win, "c")
        self.assertEqual(ran, [1])
        press(win, "r")
        self.assertEqual(spoken[-1], "That did not work.")


class Practice(Base):
    def test_a_wrong_number_keeps_the_question(self):
        tr = trainer.Trainer(maqamat.MAQAMS, theory=maqamtheory)
        closed = []
        host = types.SimpleNamespace(
            trainer=tr, practice_context=lambda: (maqamat.MAQAMS[0], 60),
            play_phrase=lambda *a: None, begin_capture=lambda: None,
            end_capture=lambda: [], practice_closed=lambda: closed.append(1))
        win = ew.PracticeWindow(root, host)
        q = tr._q
        press(win, "9")
        self.assertIs(tr._q, q)
        press(win, "1")
        self.assertIsNot(tr._q, q)
        self.assertEqual(tr.asked, 1)
        press(win, code=wx.WXK_ESCAPE)
        pump()
        self.assertEqual(closed, [1])


class Plugin(object):
    def __init__(self):
        self.ran = []

    def __getattr__(self, name):
        if name.startswith("script_"):
            return lambda gesture: self.ran.append(name)
        raise AttributeError(name)


class Menu(Base):
    def open(self, closed=None):
        self.plugin = Plugin()
        return ew.MenuBarWindow(root, menubar.build_menu_model(self.plugin, True),
                                lambda cb: cb(), on_close=closed)

    def items(self, menu):
        for it in menu.GetMenuItems():
            if it.GetSubMenu():
                for x in self.items(it.GetSubMenu()):
                    yield x
            elif not it.IsSeparator():
                yield it

    def test_shortcut_hints_are_not_live_keys(self):
        """Alt+S must open the Sound menu, not run whatever NVDA+Alt+S does."""
        bar = self.open().GetMenuBar()
        n = 0
        for i in range(bar.GetMenuCount()):
            for it in self.items(bar.GetMenu(i)):
                n += 1
                self.assertIsNone(it.GetAccel(), it.GetItemLabel())
        self.assertGreater(n, 100)

    def test_the_panel_has_no_name_to_be_read_out(self):
        for c in every(self.open()):
            if type(c) is wx.Panel:
                self.assertEqual((c.GetName(), c.GetLabel()), ("", ""))

    def test_a_choice_closes_the_menu_and_runs(self):
        closed = []
        win = self.open(lambda: closed.append(1))
        win.Show()
        item = next(self.items(win.GetMenuBar().GetMenu(0)))
        win.ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, item.GetId()))
        pump()
        self.assertEqual((self.plugin.ran, closed), (["script_togglePlayMode"], [1]))
        self.assertFalse(win)

    def test_asking_twice_leaves_one_menu_and_the_keys_alone(self):
        closed = []
        first = self.open(lambda: closed.append(1))
        second = self.open()
        pump()
        self.assertFalse(first)
        self.assertTrue(second)
        self.assertEqual(closed, [])


class LayerHost(object):
    def __init__(self, s):
        self.score = s
        self.closed = 0

    def layer_names(self): return [t.name for t in self.score.tracks]
    def layer_text(self, i):
        import mqm
        return mqm.track_to_text(self.score.tracks[i], i)
    def layer_summary(self, i): return "layer %d" % i
    def apply_layer_text(self, i, text):
        import mqm
        try:
            self.score.tracks[i] = mqm.parse_layer(text)
        except Exception as e:
            return False, "bad: %s" % e
        return True, "applied"
    def delete_layer(self, i):
        del self.score.tracks[i]
        return "deleted"
    def layer_is_percussion(self, i): return False
    def layer_next_start(self, i):
        return max([n.end for n in self.score.tracks[i].notes] or [0])
    def save_mqm(self, path):
        with open(path, "w") as f:
            f.write("x")
        return "saved"
    def toggle_mute(self, i): return "muted"
    def editor_closed(self): self.closed += 1


class Layers(Base):
    def setUp(self):
        Base.setUp(self)
        self.host = LayerHost(make_score())
        self.win = ew.MqmEditorWindow(root, self.host)
        self.win._ask_save_changes = lambda: self.fail("asked to save")

    def add_line(self, line):
        self.win.text.SetValue(self.win.text.GetValue().rstrip("\n") + "\n" + line)

    def test_named(self):
        self.assertNamed(self.win)

    def test_changing_layer_keeps_what_was_typed(self):
        self.add_line("1440  480  G4  100")
        self.win._cmd_next()
        self.assertEqual(self.win._layer_index, 1)
        self.assertEqual(len(self.host.score.tracks[0].notes), 4)

    def test_a_mistake_keeps_the_layer_and_the_text(self):
        self.add_line("not a note at all")
        self.win._cmd_next()
        self.assertEqual(self.win._layer_index, 0)
        self.assertIn("not a note", self.win.text.GetValue())
        self.assertTrue(spoken[-1].startswith("bad"))

    def test_the_cursor_stays_on_its_line(self):
        self.win.text.SetInsertionPoint(self.win.text.XYToPosition(0, 2))
        self.win._cmd_mute()
        self.assertEqual(self.win._current_line_index(), 2)

    def test_closing_with_changes_asks_first(self):
        self.add_line("1440  480  G4  100")
        self.win._ask_save_changes = lambda: wx.ID_CANCEL
        self.win.Close()
        pump()
        self.assertTrue(self.win)
        self.assertEqual(self.host.closed, 0)
        self.win._ask_save_changes = lambda: wx.ID_NO
        self.win.Close()
        pump()
        self.assertFalse(self.win)
        self.assertEqual((self.host.closed, len(popups)), (1, 1))

    def test_after_saving_it_closes_without_asking(self):
        self.add_line("1440  480  G4  100")
        path = os.path.join(tempfile.mkdtemp(), "a.mqm")
        self.win._ask_save_file = lambda *a: path
        self.win._cmd_save_mqm()
        self.win.Close()
        pump()
        self.assertFalse(self.win)

    def test_unchanged_it_closes_without_asking(self):
        self.win.Close()
        pump()
        self.assertFalse(self.win)

    def test_deleting_the_last_layer_clears_the_text(self):
        self.win._confirm = lambda msg: True
        self.win._cmd_delete()
        self.win._cmd_delete()
        self.assertEqual(self.win.text.GetValue(), "")

    def test_added_notes_follow_one_another(self):
        start = self.win._suggested_start()
        self.win._insert_line_at_cursor("%d  480  G4  100" % start)
        self.assertEqual(self.win._suggested_start(), start + 480)

    def test_add_note_dialog(self):
        for perc in (False, True):
            dlg = ew._AddNoteDialog(self.win, perc, 0, ticks_per_quarter=960)
            self.assertNamed(dlg)
            self.assertEqual(dlg.result_line().split()[1], "960")   # a quarter note
            self.assertEqual(dlg.GetAffirmativeId(), wx.ID_OK)
            self.assertTrue(dlg.FindWindow(wx.ID_CANCEL))
            dlg.Destroy()


class SoundsPlugin(object):
    _style_parts, _session, bpm = "drums", None, 100

    def __init__(self):
        self._samplers = soundlibrary.SamplerGroup()
        self.done, self.next_path = [], ""

    def _msg(self, text, interrupt=None): spoken.append(text)
    def _run_file_dialog(self, dlg):
        dlg.Destroy()
        return self.next_path
    def _use_sampler(self, engine, path, name, kit): self.done.append((name, kit))
    def _add_sampler(self, path, engine, also=()): self._samplers.add(path, engine)
    def _phrase_for_preview(self): return [440.0]
    def _use_style(self, style, parts): self.done.append((style.name, parts))
    def _style_harmony(self): return 0, 0.0, "maj", False
    def _with_studio(self, fn): fn(self)
    def add_sampled(self, name, path): self.done.append(("studio", name))
    def add_score(self, score, name): self.done.append(("score", len(score.tracks)))


class LoadSounds(Base):
    def setUp(self):
        Base.setUp(self)
        self.plugin = SoundsPlugin()
        self.sets = sounds_help.FakeSets()
        self.sounds = soundlibrary.Sounds(self.plugin, self.sets, sfzengine, tempfile.mkdtemp(),
                                          wx.CallAfter, spoken.append)
        self.open()

    def open(self):
        self.win = soundsdialog.LoadSoundsDialog(root, self.plugin, self.sounds)
        self.ended = []
        self.win.EndModal = lambda r: self.ended.append(r)
        self.win.Show()
        pump()

    def load(self, name="Set.fke"):
        self.plugin.next_path = "/sets/" + name
        self.win.onFile(None)
        self.settle()

    def settle(self):
        for _i in range(200):
            pump(0.02)
            if not self.sounds.worker.busy:
                return pump(0.02)
        self.fail("still busy")

    def pick(self, name):
        n = [i["name"] for _e, i in self.win._found].index(name)
        self.win.list.SetSelection(n)

    def test_named_and_empty(self):
        self.assertNamed(self.win)
        self.win.onUse(None)
        self.assertIn("Load a file", spoken[-1])
        self.win.onForget(None)
        self.win.onFavourite(None)
        accel = [c.GetLabel() for c in every(self.win) if "&" in c.GetLabel()]
        letters = [t[t.index("&") + 1].lower() for t in accel]
        self.assertEqual(len(letters), len(set(letters)), accel)

    def test_load_search_and_use(self):
        self.load()
        self.assertIn("Loaded Set", spoken[-1])
        self.assertEqual(spoken[-1].count("only in the keyboard's own memory"), 1)
        self.assertEqual(self.win.list.GetCount(), 5)
        self.win.search.SetValue("ney")
        pump()
        self.assertEqual(self.win.list.GetCount(), 1)
        self.win.onFavourite(None)
        self.assertIn("favourite", self.win.list.GetString(0))
        self.win.onUse(None)
        self.settle()
        self.assertEqual((self.plugin.done, self.ended), ([("Ney", False)], [wx.ID_OK]))
        self.assertIn("now plays Ney", spoken[-1])

    def test_octave_of_a_sound(self):
        self.load()
        self.pick("Ney")
        self.win.show_octave()
        self.assertEqual(self.win.octaveChoice.GetStringSelection(), "As saved")
        self.win.octaveChoice.SetSelection(2)
        self.win.onOctave(None)
        self.pick("Oud")
        self.win.show_octave()
        self.assertEqual(self.win.octaveChoice.GetStringSelection(), "As saved")
        self.pick("Ney")
        self.win.show_octave()
        self.assertEqual(self.win.octaveChoice.GetStringSelection(), "Up 1")
        self.pick("Baladi")
        self.win.show_octave()
        self.assertFalse(self.win.octaveChoice.IsEnabled())
        self.assertIn("Up 2 under Octave of this sound", self.win._offer(2))

    def test_refusals(self):
        self.load("bad.fke")
        self.assertIn("protected", spoken[-1])
        self.load()
        self.pick("Locked")
        self.win.onUse(None)
        self.assertIn("own memory", spoken[-1])
        self.pick("Oud")
        self.win.onLayer(None)
        self.assertIn("no layers", spoken[-1])

    def test_stop_and_close_while_loading(self):
        self.load()
        self.sets.gate = threading.Event()
        self.plugin.next_path = "/sets/Set.fke"
        self.win.onFile(None)
        pump(0.1)
        self.assertTrue(self.win.stopButton.IsEnabled())
        self.win.onPreview(None)
        self.assertIn("Still loading", spoken[-1])
        self.sounds.worker.cancel()
        self.settle()
        self.assertEqual(spoken[-1], "Stopped.")
        self.win.onFile(None)
        pump(0.05)
        self.win.finish(wx.ID_CANCEL)
        self.win.Destroy()
        self.settle()
        self.assertFalse(self.sounds.worker.busy)

    def test_style_and_studio(self):
        self.load()
        self.win.partsChoice.SetSelection(1)
        self.win.onParts(None)
        self.pick("Baladi")
        self.win.onUse(None)
        self.settle()
        self.open()
        self.pick("Baladi")
        self.win.onStudio(None)
        self.settle()
        self.open()
        self.pick("Oud")
        self.win.onStudio(None)
        self.settle()
        self.assertEqual(self.plugin.done, [("Baladi", "bass"), ("score", 3), ("studio", "Oud")])

    def test_preview_plays_nothing_else(self):
        self.load()
        self.pick("Oud")
        self.win.onPreview(None)
        self.settle()
        self.assertEqual(self.plugin.done, [])
        for _i in range(100):
            if not self.sounds.previewing:
                break
            pump(0.02)
        self.assertFalse(self.sounds.previewing)


class Conversion(Base):
    def run_it(self, worker, cancel_after=None):
        got = []
        main = threading.current_thread()

        def done(*outcome):
            got.append(outcome)
            self.assertIs(threading.current_thread(), main)
            got.append(prog._dlg)
        prog = convprogress.ConversionProgress(root, "t", "s")
        prog.CANCEL_SECONDS = 0.2
        if cancel_after is not None:
            wx.CallLater(cancel_after, lambda: prog._on_cancel(None))
        prog.run(worker, done)
        pump(0.1)
        return got

    def test_result_arrives_once_the_dialog_is_gone(self):
        before = len(wx.GetTopLevelWindows())
        got = self.run_it(lambda report, cancel: [report(i / 1000.0, "x") for i in range(1000)] and 5)
        self.assertEqual(got, [(5, None, False), None])
        self.assertEqual(len(wx.GetTopLevelWindows()), before)

    def test_an_error_is_handed_over(self):
        got = self.run_it(lambda report, cancel: 1 / 0)
        self.assertIsInstance(got[0][1], ZeroDivisionError)

    def test_a_stuck_worker_does_not_hold_the_user(self):
        free = threading.Event()
        start = time.time()
        got = self.run_it(lambda report, cancel: free.wait(20), cancel_after=50)
        free.set()
        self.assertLess(time.time() - start, 5)
        self.assertEqual(got, [(None, None, True), None])
        self.assertIn("Cancelling...", spoken)
        pump(0.1)
        self.assertEqual(len(got), 2)


if __name__ == "__main__":
    unittest.main()
