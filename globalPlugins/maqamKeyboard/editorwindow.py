# -*- coding: UTF-8 -*-
# Dedicated sub-windows for Maqamusic with their own, self-contained keymaps.
#
# Why this exists: the main add-on already uses a large set of NVDA+... chords.
# Rather than pile every editing and MIDI command onto ever-more-obscure chords,
# the heavier tools open in their own window. While that window has focus it owns
# the keyboard, so it can use plain single keys (Up/Down, +/-, letters) with no
# modifiers and no risk of clashing with the main add-on or other NVDA commands.
# Escape always closes the window and hands the keyboard back.
#
# These windows speak through NVDA via ui.message and queue_command callbacks the
# host passes in, so all the musical work stays in the host; the window is just an
# accessible front end.
#
# The module imports wx lazily and degrades to no-ops if wx is missing (so it can
# be imported in a headless test environment).

import os
import time

try:
    import wx
    _HAVE_WX = True
except Exception:
    wx = None
    _HAVE_WX = False

try:
    import ui
except Exception:
    ui = None

try:
    import gui
except Exception:
    gui = None

# Translations. This module must install its OWN _() bound to this add-on's
# catalogue via addonHandler.initTranslation(); the previous `gettext.gettext`
# was an unbound/null lookup that always returned English, so none of this
# window's strings could ever translate. Falls back to identity outside NVDA.
try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s


def _say(text):
    """Speak a line through NVDA (and do nothing if NVDA isn't present)."""
    if ui is not None:
        try:
            ui.message(text)
            return
        except Exception:
            pass


def _post_popup():
    """Tell NVDA our window is gone. The host calls gui.mainFrame.prePopup()
    before showing a window; without the matching call NVDA goes on treating the
    object that had the focus before as the place to return to."""
    try:
        if gui is not None and hasattr(gui, "mainFrame"):
            gui.mainFrame.postPopup()
    except Exception:
        pass


# The punctuation keys the windows use, by physical position (scan code), as
# (plain, with Shift). See _typed_char.
_PUNCTUATION_BY_POSITION = {
    0x0C: ("-", "_"), 0x0D: ("=", "+"), 0x1A: ("[", "{"), 0x1B: ("]", "}"),
    0x33: (",", "<"), 0x34: (".", ">"),
}
_SHIFTED = {",": "<", ".": ">", "-": "_", "=": "+"}


def _typed_char(evt):
    """The character a key stands for in these windows, in lower case.

    Windows reports the UNSHIFTED character here, so Shift+comma arrives as a
    comma, and on an Arabic layout the bracket, comma and full stop keys arrive
    as Arabic letters. Shift is therefore applied here, and a key whose character
    means nothing to us is looked up by its position instead, the same way the
    playing keys work."""
    code = evt.GetKeyCode()
    if wx.WXK_NUMPAD0 <= code <= wx.WXK_NUMPAD9:
        return chr(ord("0") + code - wx.WXK_NUMPAD0)
    if code == wx.WXK_NUMPAD_ADD:
        return "+"
    if code == wx.WXK_NUMPAD_SUBTRACT:
        return "-"
    uni = evt.GetUnicodeKey()
    ch = chr(uni).lower() if uni else ""
    shift = evt.ShiftDown()
    if ch.isascii() and ch.isalnum():
        return ch
    if ch and ch in "[],.<>-_=+":
        return _SHIFTED.get(ch, ch) if shift else ch
    try:
        scan = (evt.GetRawKeyFlags() >> 16) & 0xFF
    except Exception:
        scan = 0
    if wx.Platform == "__WXMSW__" and scan in _PUNCTUATION_BY_POSITION:
        return _PUNCTUATION_BY_POSITION[scan][1 if shift else 0]
    return ch


def _say_failed():
    # Translators: spoken when a command in one of the add-on's windows fails.
    _say(_("That did not work."))
    try:
        from logHandler import log
        log.error("Maqamusic: a window command failed", exc_info=True)
    except Exception:
        pass


if _HAVE_WX:

    class _KeyTrappingDialog(wx.Dialog):
        """Base class: a borderless-ish modal dialog that traps all key presses
        via EVT_CHAR_HOOK and routes them through self.on_key(). Escape closes.

        Because the dialog is modal and has the foreground, plain keys never reach
        the main add-on, so subclasses can bind single keys freely."""

        # the open window of each kind, so that asking for one twice replaces it
        # instead of leaving two that share one trainer or one editor
        _open = {}

        def __init__(self, parent, title):
            self._close_previous()
            super(_KeyTrappingDialog, self).__init__(
                parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
            self.SetSize((560, 360))
            self._build_ui()
            self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
            self.Bind(wx.EVT_CLOSE, self._on_close)
            self._open[type(self)] = self

        def _close_previous(self):
            old = self._open.pop(type(self), None)
            if old:   # false once wx has destroyed the window
                old.Close()

        def _build_ui(self):
            sizer = wx.BoxSizer(wx.VERTICAL)
            # NVDA names an edit field after the text just before it; without
            # this the log was read only as "edit read only multi line".
            # Translators: label of the text box that keeps what the window said.
            sizer.Add(wx.StaticText(self, label=_("Messages:")),
                      flag=wx.LEFT | wx.TOP, border=6)
            # a read-only multiline text control shows the current state / log,
            # and gives a focusable surface so the dialog reads naturally.
            self.display = wx.TextCtrl(
                self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
            sizer.Add(self.display, proportion=1, flag=wx.EXPAND | wx.ALL, border=6)
            self.status = wx.StaticText(self, label="")
            sizer.Add(self.status, flag=wx.EXPAND | wx.ALL, border=6)
            self.SetSizer(sizer)
            self.display.SetFocus()

        def set_status(self, text):
            try:
                self.status.SetLabel(text)
            except Exception:
                pass

        def log(self, text):
            """Append a line to the on-screen log (and speak it)."""
            try:
                self.display.AppendText(text + "\n")
            except Exception:
                pass
            _say(text)

        def _on_char_hook(self, evt):
            key = evt.GetKeyCode()
            if key == wx.WXK_ESCAPE:
                self.Close()
                return
            # Ctrl and Alt chords belong to the text box and to Windows: Ctrl+C
            # copies, and must not run the command that lives on the plain C.
            if evt.AltDown() or (evt.ControlDown() and key not in self.CTRL_KEYS):
                evt.Skip()
                return
            try:
                handled = self.on_key(evt)
            except Exception:
                _say_failed()
                handled = True
            if not handled:
                evt.Skip()

        # keys that keep their meaning when Ctrl is held
        CTRL_KEYS = ()

        def on_key(self, evt):
            """Override: return True if the key was handled."""
            return False

        def _on_close(self, evt):
            if self._open.get(type(self)) is self:
                del self._open[type(self)]
            try:
                self.on_closing()
            except Exception:
                pass
            _post_popup()
            self.Destroy()

        def on_closing(self):
            pass


    class NoteEditorWindow(_KeyTrappingDialog):
        """A full accessible note editor in its own window with single-key
        shortcuts. It drives a ScoreEditor that the host supplies. The host also
        supplies a `preview(note)` callback to sound a note and a `persist()`
        callback to save edits back.

        Keys (no modifiers needed — this window owns the keyboard):
            Up / Down            previous / next note (plays and is read)
            Home / End           first / last note
            Page Up / Page Down  jump 10 notes
            Right / Left         raise / lower a semitone
            ] / [                raise / lower a quarter tone
            Shift+Right / Left   the same, for layouts without bracket keys
            n                    natural (clear microtone)
            + / -                louder / quieter
            . / ,                longer / shorter
            < / >                nudge earlier / later (by the grid)
            g                    cycle the grid
            Delete               delete the note
            i                    insert a note at this position
            d                    duplicate this note
            z / y                undo / redo
            p                    play the whole piece from here
            w                    where am I (position and note)
            h                    speak the key help
            Escape               close
        """

        CTRL_KEYS = (ord("Z"), ord("Y"))

        def __init__(self, parent, editor, host, title=None):
            self._editor = editor
            self._host = host
            self._grid_index = 2
            super(NoteEditorWindow, self).__init__(
                parent, title or _("Maqamusic — Note editor"))
            self.log(_("Note editor. Up and Down move between notes. Press H for help, Escape to close."))
            self._announce_current(play=False)

        # ---- helpers ----
        def _grids(self):
            return [(_("whole note"), 1.0), (_("half note"), 0.5),
                    (_("quarter note"), 0.25), (_("eighth note"), 0.125),
                    (_("sixteenth note"), 0.0625)]

        def _grid_ticks(self):
            frac = self._grids()[self._grid_index][1]
            tpq = getattr(self._editor, "tpq", 480) or 480
            return max(1, int(round(tpq * 4 * frac)))

        def _announce_current(self, play=True):
            ed = self._editor
            note = ed.current()
            if note is None:
                self.set_status(_("No notes."))
                _say(_("No notes."))
                return
            if play:
                try:
                    self._host.preview(note)
                except Exception:
                    pass
            try:
                desc = ed.describe(note)
            except Exception:
                desc = _("note")
            pos = ed.cursor + 1
            total = len(ed.notes())
            line = _("{pos} of {total}: {desc}").format(pos=pos, total=total, desc=desc)
            self.set_status(line)
            _say(line)

        def _persist(self):
            try:
                self._host.persist(self._editor.score)
            except Exception:
                pass

        # ---- the keymap ----
        def on_key(self, evt):
            ed = self._editor
            key = evt.GetKeyCode()
            ch = _typed_char(evt)

            # navigation
            if key == wx.WXK_DOWN:
                ed.move(1); self._announce_current(); return True
            if key == wx.WXK_UP:
                ed.move(-1); self._announce_current(); return True
            if key == wx.WXK_HOME:
                ed.first(); self._announce_current(); return True
            if key == wx.WXK_END:
                ed.last(); self._announce_current(); return True
            if key == wx.WXK_PAGEDOWN:
                ed.move(10); self._announce_current(); return True
            if key == wx.WXK_PAGEUP:
                ed.move(-10); self._announce_current(); return True

            # pitch
            if key in (wx.WXK_RIGHT, wx.WXK_LEFT) and evt.ShiftDown():
                ed.select_current(); ed.shift_cents(50 if key == wx.WXK_RIGHT else -50); self._persist(); self._announce_current(); return True
            if key == wx.WXK_RIGHT:
                ed.select_current(); ed.transpose(1); self._persist(); self._announce_current(); return True
            if key == wx.WXK_LEFT:
                ed.select_current(); ed.transpose(-1); self._persist(); self._announce_current(); return True

            # delete
            if key == wx.WXK_DELETE:
                if ed.current() is not None:
                    ed.select_current(); ed.delete_selected(); self._persist()
                    self.log(_("Deleted."))
                    self._announce_current(play=False)
                return True

            # character keys
            if ch == "]":
                ed.select_current(); ed.shift_cents(50); self._persist(); self._announce_current(); return True
            if ch == "[":
                ed.select_current(); ed.shift_cents(-50); self._persist(); self._announce_current(); return True
            if ch == "n":
                ed.select_current(); ed.set_cents(0.0); self._persist(); self.log(_("Natural.")); self._announce_current(); return True
            if ch == "+" or ch == "=":
                cur = ed.current()
                if cur: ed.select_current(); ed.set_velocity(min(127, cur.velocity + 10)); self._persist(); self.log(_("Velocity {v}.").format(v=ed.current().velocity))
                return True
            if ch == "-" or ch == "_":
                cur = ed.current()
                if cur: ed.select_current(); ed.set_velocity(max(1, cur.velocity - 10)); self._persist(); self.log(_("Velocity {v}.").format(v=ed.current().velocity))
                return True
            if ch == ".":
                ed.select_current(); ed.scale_length(2.0); self._persist(); self.log(_("Longer.")); return True
            if ch == ",":
                ed.select_current(); ed.scale_length(0.5); self._persist(); self.log(_("Shorter.")); return True
            if ch == "<":
                ed.select_current(); ed.nudge_time(-self._grid_ticks()); self._persist(); self.log(_("Earlier.")); return True
            if ch == ">":
                ed.select_current(); ed.nudge_time(self._grid_ticks()); self._persist(); self.log(_("Later.")); return True
            if ch == "g":
                self._grid_index = (self._grid_index + 1) % len(self._grids())
                self.log(_("Grid: {name}.").format(name=self._grids()[self._grid_index][0]))
                return True
            if ch == "i":
                cur = ed.current()
                start = cur.start if cur else 0
                pitch = cur.pitch_midi if cur else 60
                try:
                    ed.insert_note(pitch, start, self._grid_ticks(), velocity=90)
                    self._persist(); self.log(_("Inserted.")); self._announce_current()
                except Exception:
                    self.log(_("Could not insert a note."))
                return True
            if ch == "d":
                cur = ed.current()
                if cur:
                    try:
                        ed.insert_note(cur.pitch_midi, cur.start + cur.duration,
                                       cur.duration, velocity=cur.velocity,
                                       cents=cur.cents)
                        self._persist(); self.log(_("Duplicated.")); self._announce_current()
                    except Exception:
                        self.log(_("Could not duplicate."))
                return True
            if ch == "z":
                self.log(_("Undone.") if ed.undo() else _("Nothing to undo."))
                self._persist(); self._announce_current(play=False); return True
            if ch == "y":
                self.log(_("Redone.") if ed.redo() else _("Nothing to redo."))
                self._persist(); self._announce_current(play=False); return True
            if ch == "p":
                try:
                    self._host.play_piece(self._editor.score)
                    self.log(_("Playing."))
                except Exception:
                    pass
                return True
            if ch == "w":
                self._announce_current(play=False); return True
            if ch == "h":
                self._speak_help(); return True
            return False

        def _speak_help(self):
            lines = [
                _("Note editor keys:"),
                _("Up and Down: move between notes. Home and End: first and last."),
                _("Right and Left: raise or lower a semitone. Bracket keys, or Shift with Right and Left: quarter tones. N: natural."),
                _("Plus and minus: louder and quieter. Full stop and comma: longer and shorter."),
                _("Less-than and greater-than: nudge earlier or later. G: change the grid."),
                _("Delete: delete. I: insert. D: duplicate. Z: undo. Y: redo."),
                _("P: play the piece. W: where am I. Escape: close."),
            ]
            for ln in lines:
                self.log(ln)


    class MidiToolsWindow(_KeyTrappingDialog):
        """A MIDI-tools window with its own single-key shortcuts for working with
        a loaded MIDI file: play/stop, step through files in the folder, loop, and
        run the common transforms — all without modifier chords.

        Keys:
            Space        play / stop
            Right / Left next / previous file in the folder
            l            toggle looping
            t            transpose (asks for an amount)
            r            retune to the current maqam
            q            quantize
            s            add swing
            u            humanize
            o            add a drone
            v            reverse
            e            export as MIDI
            d            describe the file / statistics
            h            help
            Escape       close
        """

        def __init__(self, parent, host, title=None):
            self._host = host
            super(MidiToolsWindow, self).__init__(
                parent, title or _("Maqamusic — MIDI tools"))
            name = host.midi_name() or _("no file")
            self.log(_("MIDI tools for {name}. Space plays or stops. Press H for help, Escape to close.").format(name=name))

        def _do(self, action, label):
            # the host answers False when it could not do it; never claim success
            if action() is False:
                _say_failed()
                return
            if label:
                self.log(label)

        def on_key(self, evt):
            key = evt.GetKeyCode()
            ch = _typed_char(evt)
            h = self._host
            if key == wx.WXK_SPACE:
                self._do(h.play_pause, None); return True
            if key == wx.WXK_RIGHT:
                self._do(lambda: h.browse(1), None); return True
            if key == wx.WXK_LEFT:
                self._do(lambda: h.browse(-1), None); return True
            if ch == "l":
                state = h.toggle_loop()
                self.log(_("Looping on.") if state else _("Looping off.")); return True
            if ch == "t":
                self._do(h.transpose, None); return True
            if ch == "r":
                self._do(h.retune, _("Retuned.")); return True
            if ch == "q":
                self._do(h.quantize, _("Quantized.")); return True
            if ch == "s":
                self._do(h.swing, _("Added swing.")); return True
            if ch == "u":
                self._do(h.humanize, _("Humanized.")); return True
            if ch == "o":
                self._do(h.drone, _("Toggled the drone."))
                return True
            if ch == "v":
                self._do(h.reverse, _("Reversed.")); return True
            if ch == "e":
                self._do(h.export_midi, None); return True
            if ch == "d":
                desc = ""
                try:
                    desc = h.describe()
                except Exception:
                    pass
                if desc:
                    self.log(desc)
                return True
            if ch == "m":
                if hasattr(h, "merge_all"):
                    self._do(h.merge_all, _("Merged all tracks into one."))
                return True
            if ch == "c":
                if hasattr(h, "split_channels"):
                    self._do(h.split_channels, _("Split into one track per channel."))
                return True
            # number keys 1..9 isolate (solo) that track; press the same number
            # again (or 0) to hear the whole piece. Works for any track.
            if ch and ch in "123456789":
                idx = int(ch) - 1
                if hasattr(h, "isolate_track"):
                    self._do(lambda: h.isolate_track(idx),
                             _("Playing track {n} alone (press {n} again for all).").format(n=idx + 1))
                return True
            if ch == "0" or ch == "a":
                if hasattr(h, "play_all_tracks"):
                    self._do(h.play_all_tracks, _("Playing all tracks together."))
                return True
            if ch == "h":
                for ln in [
                    _("MIDI tools keys:"),
                    _("Space: play or stop. Right and Left: next and previous file."),
                    _("L: loop. T: transpose. R: retune. Q: quantize. S: swing. U: humanize."),
                    _("O: drone. V: reverse. E: export. D: describe."),
                    _("M: merge tracks. C: split by channel."),
                    _("Number keys 1 to 9: play that track alone; press it again, or 0, to play all tracks together. Escape: close."),
                ]:
                    self.log(ln)
                return True
            return False


    class PracticeWindow(_KeyTrappingDialog):
        """An interactive ear-training and practice window. The trainer logic
        lives in trainer.py; this window is just its accessible face. Single keys
        drive it so the user can answer instantly with one hand:

            1..4    answer the current multiple-choice question
            R       hear the current phrase again
            M       switch practice mode
            Enter   (call-and-response) finish your reply
            Space   (call-and-response) hear the phrase again
            N       skip to the next question
            S       show the score so far
            Escape  stop practising and close

        The host provides: trainer (a trainer.Trainer), a way to play a phrase
        (play_phrase), the current maqam context, and a callback to read keys
        played on the music keyboard for call-and-response.
        """

        def __init__(self, parent, host, title=None):
            self._host = host
            self._last_freqs = None
            self._last_note_seconds = 0.34
            self._last_gap = 0.02
            self._mode_index = 0
            super(PracticeWindow, self).__init__(
                parent, title or _("Maqamusic — practice and ear training"))
            self.log(_("Practice. Choose a mode with M, answer with the number keys, R repeats, S for your score, Escape to stop."))
            self._start_mode(self._host.trainer.MODES[self._mode_index])

        def _mode_label(self, mode):
            return {
                "maqam": _("recognise the maqam"),
                "interval": _("name the interval"),
                "degree": _("name the scale degree"),
                "jins": _("recognise the jins"),
                "tuning": _("hear the quarter tone"),
                "callresponse": _("call and response"),
            }.get(mode, mode)

        def _start_mode(self, mode):
            self.log(_("Mode: {m}.").format(m=self._mode_label(mode)))
            ctx_maqam, tonic = self._host.practice_context()
            q = self._host.trainer.start(mode, context_maqam=ctx_maqam,
                                         context_tonic_midi=tonic)
            self._present(q)

        def _present(self, q):
            if not q:
                return
            self._last_freqs = q.get("play")
            self._last_note_seconds = q.get("note_seconds", 0.34)
            self._last_gap = q.get("gap", 0.02)
            if self._last_freqs:
                self._host.play_phrase(self._last_freqs, self._last_note_seconds,
                                       self._last_gap)
            self.log(q.get("say", ""))
            # for call-and-response, start capturing played notes
            if self._host.trainer.mode == "callresponse":
                self._host.begin_capture()

        def _repeat(self):
            if self._last_freqs:
                self._host.play_phrase(self._last_freqs, self._last_note_seconds,
                                       self._last_gap)

        def _next(self):
            q = self._host.trainer.next_question()
            self._present(q)

        def _answer(self, n):
            tr = self._host.trainer
            if tr.mode == "callresponse":
                return
            correct, fb = tr.answer(n)
            self.log(fb)
            if correct is not None:   # None: that number was not on offer
                self._next()

        def _finish_response(self):
            tr = self._host.trainer
            if tr.mode != "callresponse":
                return
            played = self._host.end_capture()
            correct, fb = tr.score_callresponse(played)
            self.log(fb)
            self._next()

        def on_key(self, evt):
            key = evt.GetKeyCode()
            ch = _typed_char(evt)
            in_cr = (self._host.trainer.mode == "callresponse")
            # In call-and-response, the NUMBER ROW 1..8 plays the scale degrees
            # (1 = tonic, 8 = the octave), so you answer with one hand without the
            # letter keys clashing with S (score) and R (repeat). In the other
            # modes the number keys 1..9 pick the multiple-choice answer.
            if ch and ch in "123456789":
                if in_cr:
                    # 0-based scale degree (0 = tonic)
                    self._host.play_degree(int(ch) - 1)
                    return True
                self._answer(int(ch))
                return True
            if ch == "r":
                self._repeat(); return True
            if ch == "n":
                self._next(); return True
            if ch == "m":
                self._mode_index = (self._mode_index + 1) % len(self._host.trainer.MODES)
                self._start_mode(self._host.trainer.MODES[self._mode_index])
                return True
            if ch == "s":
                self.log(self._host.trainer.summary()); return True
            if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._finish_response(); return True
            if key == wx.WXK_SPACE:
                self._repeat(); return True
            if ch == "h":
                for ln in [
                    _("In call-and-response, the number keys 1 to 8 play the scale from the tonic up; play the phrase back, then press Enter."),
                    _("In the other games, number keys 1 to 4 answer. R hears it again, N is the next question."),
                    _("M switches game. S reads your score. Escape stops practising."),
                ]:
                    self.log(ln)
                return True
            return False

        def on_closing(self):
            try:
                summary = self._host.trainer.stop()
                self._host.practice_closed()
                _say(summary)
            except Exception:
                pass


    def _nameless_panel(parent):
        """wx calls a panel "panel", in English, and NVDA reads that out."""
        panel = wx.Panel(parent, name="")
        panel.SetLabel("")
        return panel

    class MenuBarWindow(wx.Frame):
        """A classic Windows menu bar in its own small window. Using a real
        wx.MenuBar gives exactly the expected behaviour, fully accessible to
        NVDA, with no custom key handling needed:

            Left / Right arrows   move between the top-level menus
            Up / Down arrows      move through the items of an open menu
            Right arrow           opens a submenu (on a submenu item)
            Left arrow            closes a submenu and returns to its parent
            Enter                 activates the selected item
            Escape                closes the menu (and then the window)
            a letter              jumps to / activates an item by its mnemonic

        The window itself is tiny and transient: it opens with the menu already
        dropped down, runs the chosen command, and closes. The host passes a
        menu model (the same MenuItem tree the popup used) and a callback to run
        when an item is chosen.
        """

        _current = None

        def __init__(self, parent, menus, on_command, title=None, on_close=None):
            # asking for the menu twice replaces it. The old window's callback is
            # dropped: it would hand the letter keys back to the instrument while
            # the new menu is open.
            old = MenuBarWindow._current
            if old:
                old._on_close_cb = None
                old.Close()
            super(MenuBarWindow, self).__init__(
                parent, title=title or _("Maqamusic menu"),
                style=wx.CAPTION | wx.CLOSE_BOX | wx.FRAME_FLOAT_ON_PARENT)
            MenuBarWindow._current = self
            self._on_command = on_command
            self._on_close_cb = on_close
            self._id_cb = {}
            self._pending = None
            # a real, visible size so the frame genuinely hosts the menu bar and
            # can take keyboard focus (a near-zero-height frame does neither
            # reliably, which broke opening the menu).
            self.SetClientSize((520, 120))

            panel = _nameless_panel(self)
            sizer = wx.BoxSizer(wx.VERTICAL)
            # a short hint line, so the window reads sensibly if focus lands here
            hint = wx.StaticText(panel, label=_(
                "Press Alt to enter the menu bar, then use the arrow keys. "
                "Left and Right move between menus, Up and Down through items, "
                "Right opens a submenu and Left closes it, Enter chooses, Escape closes."))
            try:
                hint.Wrap(500)
            except Exception:
                pass
            sizer.Add(hint, 0, wx.ALL, 10)
            panel.SetSizer(sizer)
            self._panel = panel

            bar = wx.MenuBar()
            for top in menus:
                wxmenu = wx.Menu()
                self._build_menu(wxmenu, top.children)
                # the top-level label; wx uses & for the access key. our labels
                # already contain & mnemonics where wanted.
                bar.Append(wxmenu, top.label)
            self.SetMenuBar(bar)
            self.Bind(wx.EVT_MENU, self._on_menu)
            # Escape closes the window. (We deliberately do not auto-close on
            # focus loss: entering the menu bar can momentarily deactivate the
            # frame, and closing then would dismiss the menu before it appears.)
            self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
            self.Bind(wx.EVT_CLOSE, self._on_close)
            try:
                self.CentreOnParent()
            except Exception:
                pass

        def _build_menu(self, wxmenu, items):
            for it in items:
                if getattr(it, "separator", False):
                    wxmenu.AppendSeparator()
                elif it.is_submenu():
                    sub = wx.Menu()
                    self._build_menu(sub, it.children)
                    wxmenu.AppendSubMenu(sub, it.label)
                else:
                    mi = wxmenu.Append(wx.ID_ANY, it.full_label())
                    if it.callback:
                        self._id_cb[mi.GetId()] = it.callback

        def open_first_menu(self):
            """Bring the window up focused and ready. The user enters the menu bar
            with Alt (or F10) — the standard, expected gesture — and then the
            arrow keys navigate it. We deliberately do NOT inject a synthetic
            keystroke here: doing that sent the key into whatever window happened
            to have focus and could trigger a stray command, which is what
            previously interrupted the menu from opening."""
            try:
                self.Raise()
            except Exception:
                pass
            try:
                # focus the panel inside the window so the keypress goes to this
                # window and nowhere else.
                if getattr(self, "_panel", None) is not None:
                    self._panel.SetFocus()
                else:
                    self.SetFocus()
            except Exception:
                pass

            def _enter_menu_bar():
                # Try to drop into the menu bar automatically, but ONLY by sending
                # the message to THIS window's handle (scoped, never global), so it
                # can't leak to another window or trigger a stray command. If it
                # doesn't work on a given system, the user simply presses Alt.
                try:
                    if not self:  # window already closed
                        return
                    import ctypes
                    hwnd = self.GetHandle()
                    if not hwnd:
                        return
                    WM_SYSCOMMAND = 0x0112
                    SC_KEYMENU = 0xF100
                    # posting SC_KEYMENU to our own window enters its menu bar,
                    # exactly as pressing Alt would, but targeted at us alone.
                    ctypes.windll.user32.PostMessageW(hwnd, WM_SYSCOMMAND,
                                                      SC_KEYMENU, 0)
                except Exception:
                    pass

            try:
                wx.CallLater(150, _enter_menu_bar)
            except Exception:
                pass

        def _on_menu(self, evt):
            cb = self._id_cb.get(evt.GetId())
            # close the menu window first, then run the command, so any window
            # the command opens (e.g. a dialog) gets focus cleanly.
            self._pending = cb
            wx.CallAfter(self._run_pending)

        def _run_pending(self):
            cb = getattr(self, "_pending", None)
            self._pending = None
            try:
                self.Close()
            except Exception:
                pass
            if cb:
                try:
                    self._on_command(cb)
                except Exception:
                    _say_failed()

        def _on_char_hook(self, evt):
            if evt.GetKeyCode() == wx.WXK_ESCAPE:
                self.Close()
            else:
                evt.Skip()

        def _on_close(self, evt):
            # let the host know (so it re-enables the musical-key hook) and
            # restore NVDA's popup state.
            if MenuBarWindow._current is self:
                MenuBarWindow._current = None
            try:
                if self._on_close_cb is not None:
                    self._on_close_cb()
            except Exception:
                pass
            _post_popup()
            self.Destroy()


    class _AddNoteDialog(wx.Dialog):
        """A dialog for adding a note by choosing from lists rather than typing.

        For a melodic layer it offers: note name (C..B), accidental (natural /
        sharp / flat), octave, a microtone/quarter-tone choice, duration (as
        familiar note values), and velocity. For a percussion layer it offers a
        drum chosen by name instead of a pitch. Everything is a dropdown, so it's
        quick and error-free with a screen reader."""

        # familiar note-value durations, in ticks at 480 PPQ (the format's default)
        _DURATIONS = [
            (_("Whole note"), 1920), (_("Half note"), 960),
            (_("Dotted quarter"), 720), (_("Quarter note"), 480),
            (_("Dotted eighth"), 360), (_("Eighth note"), 240),
            (_("Sixteenth note"), 120), (_("Thirty-second"), 60),
        ]
        _MICROTONES = [
            (_("None (equal-tempered)"), 0),
            (_("Half-flat (quarter tone down)"), -50),
            (_("Half-sharp (quarter tone up)"), 50),
            (_("Comma flat (about an eighth down)"), -25),
            (_("Comma sharp (about an eighth up)"), 25),
        ]
        _DRUMS = [
            (_("Kick / bass drum"), 36), (_("Snare"), 38), (_("Side stick / rim"), 37),
            (_("Hand clap"), 39), (_("Closed hi-hat"), 42), (_("Open hi-hat"), 46),
            (_("Pedal hi-hat"), 44), (_("Low tom"), 45), (_("Mid tom"), 47),
            (_("High tom"), 50), (_("Floor tom"), 41), (_("Crash cymbal"), 49),
            (_("Ride cymbal"), 51), (_("Ride bell"), 53), (_("Splash"), 55),
            (_("China"), 52), (_("Cowbell"), 56), (_("Tambourine (riqq)"), 54),
            (_("Shaker"), 82), (_("Maracas"), 70), (_("Cabasa"), 69),
            (_("Claves"), 75), (_("Woodblock"), 76), (_("Bongo"), 60),
            (_("Conga"), 63), (_("Triangle"), 81),
        ]

        def __init__(self, parent, percussion, default_start=0,
                     ticks_per_quarter=480):
            super(_AddNoteDialog, self).__init__(
                parent, title=_("Add a note"))
            self._perc = percussion
            self._tpq = int(ticks_per_quarter) or 480
            panel = _nameless_panel(self)
            grid = wx.FlexGridSizer(0, 2, 6, 8)

            def row(text, make, **kw):
                # the label must be CREATED before its control: NVDA names a
                # field after the text just before it, so making the control
                # first gave every field the name of the one above
                grid.Add(wx.StaticText(panel, label=text), 0,
                         wx.ALIGN_CENTER_VERTICAL)
                ctrl = make(panel, **kw)
                grid.Add(ctrl, 0, wx.EXPAND)
                return ctrl

            # start time (ticks) — prefilled with a sensible default
            self.start = row(_("Start (ticks):"), wx.TextCtrl, value=str(int(default_start)))

            if not percussion:
                self.note = row(_("Note:"), wx.Choice, choices=list("CDEFGAB"))
                self.note.SetSelection(0)

                self.acc = row(_("Accidental:"), wx.Choice, choices=[
                    _("Natural"), _("Sharp (#)"), _("Flat (b)")])
                self.acc.SetSelection(0)

                self.octave = row(_("Octave:"), wx.Choice, choices=[str(o) for o in range(0, 9)])
                self.octave.SetSelection(4)   # octave 4 (middle)

                self.micro = row(_("Microtone:"), wx.Choice, choices=[m[0] for m in self._MICROTONES])
                self.micro.SetSelection(0)
            else:
                self.drum = row(_("Drum:"), wx.Choice, choices=[d[0] for d in self._DRUMS])
                self.drum.SetSelection(0)

            self.dur = row(_("Duration:"), wx.Choice, choices=[d[0] for d in self._DURATIONS])
            self.dur.SetSelection(3)   # quarter note

            self.vel = row(_("Velocity:"), wx.Choice, choices=[
                _("Very soft (30)"), _("Soft (55)"), _("Medium (80)"),
                _("Loud (100)"), _("Very loud (120)")])
            self.vel.SetSelection(3)   # loud (100)

            self.tied = row(_("Tied:"), wx.CheckBox, label=_("Tie into the next note"))

            outer = wx.BoxSizer(wx.VERTICAL)
            panel.SetSizer(grid)
            outer.Add(panel, 1, wx.ALL | wx.EXPAND, 12)
            # the buttons belong to the dialog, so they go in its own sizer;
            # newer wx refuses them in the panel's
            btns = self.CreateButtonSizer(wx.OK | wx.CANCEL)
            if btns:
                outer.Add(btns, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
            self.SetSizerAndFit(outer)
            try:
                self.CentreOnParent()
            except Exception:
                pass

        _VEL_VALUES = [30, 55, 80, 100, 120]

        def result_line(self):
            """Build the .mqm note line from the chosen values."""
            try:
                start = int(self.start.GetValue().strip() or "0")
            except Exception:
                start = 0
            # the list is written for 480 ticks per quarter; the piece may differ
            dur = max(1, int(round(self._DURATIONS[self.dur.GetSelection()][1]
                                   * self._tpq / 480.0)))
            vel = self._VEL_VALUES[self.vel.GetSelection()]
            if self._perc:
                drum = self._DRUMS[self.drum.GetSelection()][1]
                parts = [str(start), str(dur), str(drum), str(vel)]
                # note the drum name as a comment for readability
                line = "  ".join(parts)
                line += "   # %s" % self._DRUMS[self.drum.GetSelection()][0]
                return line
            # melodic: build the note name
            letter = list("CDEFGAB")[self.note.GetSelection()]
            acc = ["", "#", "b"][self.acc.GetSelection()]
            octave = self.octave.GetSelection()   # 0..8 maps to index
            name = "%s%s%d" % (letter, acc, octave)
            parts = [str(start), str(dur), name, str(vel)]
            opts = []
            cents = self._MICROTONES[self.micro.GetSelection()][1]
            if cents:
                opts.append("cents=%+d" % cents)
            if self.tied.GetValue():
                opts.append("tied")
            if opts:
                parts.append(" ".join(opts))
            return "  ".join(parts)


    class MqmEditorWindow(wx.Frame):
        """A layered text editor for MIDI and .mqm files, with its own menu bar.

        The whole piece is loaded into a Score; each track (layer) is shown as
        editable Maqamusic-format (.mqm) text. The user can:
          * pick a layer from the list and read/rewrite its notes as text;
          * apply the edited text back into that layer;
          * mute, solo, delete a layer, or set its volume or pan;
          * play one layer or the whole piece;
          * save the piece as .mqm, or export it back to a .mdi/.mid MIDI file.

        Nothing is lost: a MIDI opened and exported again with no edits produces the
        same music (the .mqm format round-trips losslessly).

        The host provides callbacks (open/save/play/export) so all the real work
        stays in the plugin; this window is the accessible face.
        """

        def __init__(self, parent, host, title=None):
            super(MqmEditorWindow, self).__init__(
                parent, title=title or _("Maqamusic — layer editor"),
                style=wx.DEFAULT_FRAME_STYLE | wx.FRAME_FLOAT_ON_PARENT)
            self._host = host
            self._layer_index = 0
            self._loaded_text = ""    # the layer text as last loaded or applied
            self._unsaved = False     # changes not yet saved to any file
            self.SetClientSize((760, 560))
            self._build_ui()
            self._build_menubar()
            self.Bind(wx.EVT_CLOSE, self._on_close)
            try:
                self.CentreOnParent()
            except Exception:
                pass
            self.refresh_layers(select=0)
            self.layer_list.SetFocus()

        # -- UI ---------------------------------------------------------------
        def _build_ui(self):
            panel = _nameless_panel(self)
            root = wx.BoxSizer(wx.VERTICAL)

            # top row: the layer list and per-layer controls
            top = wx.BoxSizer(wx.HORIZONTAL)
            lbox = wx.BoxSizer(wx.VERTICAL)
            lbox.Add(wx.StaticText(panel, label=_("Layers:")), 0)
            self.layer_list = wx.ListBox(panel, style=wx.LB_SINGLE)
            self.layer_list.Bind(wx.EVT_LISTBOX, self._on_pick_layer)
            lbox.Add(self.layer_list, 1, wx.EXPAND | wx.TOP, 2)
            top.Add(lbox, 0, wx.EXPAND | wx.ALL, 6)

            # the editable text of the selected layer
            ebox = wx.BoxSizer(wx.VERTICAL)
            ebox.Add(wx.StaticText(panel, label=_(
                "Layer text (edit the notes here, then Apply):")), 0)
            self.text = wx.TextCtrl(
                panel, style=wx.TE_MULTILINE | wx.TE_RICH2 | wx.HSCROLL)
            try:
                # a monospace font makes the columns line up for reading
                self.text.SetFont(wx.Font(wx.FontInfo(10).Family(wx.FONTFAMILY_TELETYPE)))
            except Exception:
                pass
            ebox.Add(self.text, 1, wx.EXPAND | wx.TOP, 2)
            top.Add(ebox, 1, wx.EXPAND | wx.ALL, 6)
            root.Add(top, 1, wx.EXPAND)

            # a status line
            self.status = wx.StaticText(panel, label="")
            root.Add(self.status, 0, wx.EXPAND | wx.ALL, 6)

            panel.SetSizer(root)
            self._panel = panel

        def _build_menubar(self):
            bar = wx.MenuBar()
            self._id_cb = {}

            filem = wx.Menu()
            self._mi(filem, _("Open MIDI file...\tCtrl+O"), self._cmd_open_midi)
            self._mi(filem, _("Open Maqamusic (.mqm) file..."), self._cmd_open_mqm)
            filem.AppendSeparator()
            self._mi(filem, _("Save as Maqamusic (.mqm)...\tCtrl+S"), self._cmd_save_mqm)
            self._mi(filem, _("Export to MIDI..."), self._cmd_export_midi)
            filem.AppendSeparator()
            self._mi(filem, _("Close\tEscape"), self._cmd_close)
            bar.Append(filem, _("&File"))

            layerm = wx.Menu()
            self._mi(layerm, _("Apply the edited text to this layer\tCtrl+Enter"),
                     self._cmd_apply)
            self._mi(layerm, _("Revert this layer's text"), self._cmd_revert)
            layerm.AppendSeparator()
            self._mi(layerm, _("Next layer\tCtrl+Down"), self._cmd_next)
            self._mi(layerm, _("Previous layer\tCtrl+Up"), self._cmd_prev)
            layerm.AppendSeparator()
            self._mi(layerm, _("Play this layer\tF5"), self._cmd_play_layer)
            self._mi(layerm, _("Play the whole piece\tF6"), self._cmd_play_all)
            self._mi(layerm, _("Stop playing\tF7"), self._cmd_stop)
            layerm.AppendSeparator()
            self._mi(layerm, _("Mute or unmute this layer\tCtrl+M"), self._cmd_mute)
            self._mi(layerm, _("Solo or unsolo this layer\tCtrl+L"), self._cmd_solo)
            self._mi(layerm, _("Set this layer's volume..."), self._cmd_volume)
            self._mi(layerm, _("Set this layer's stereo position..."), self._cmd_pan)
            self._mi(layerm, _("Rename this layer..."), self._cmd_rename)
            self._mi(layerm, _("Delete this layer"), self._cmd_delete)
            self._mi(layerm, _("Add a new empty layer"), self._cmd_add_layer)
            bar.Append(layerm, _("&Layer"))

            notem = wx.Menu()
            self._mi(notem, _("Add a note here (choose from lists)...\tCtrl+I"),
                     self._cmd_add_note)
            self._mi(notem, _("Play the note(s) at the cursor or selection\tF8"),
                     self._cmd_play_cursor_notes)
            self._mi(notem, _("Read the note at the cursor\tCtrl+R"),
                     self._cmd_read_cursor_note)
            bar.Append(notem, _("&Notes"))

            helpm = wx.Menu()
            self._mi(helpm, _("How the layer editor works"), self._cmd_help)
            self._mi(helpm, _("The Maqamusic (.mqm) text format"), self._cmd_help_format)
            bar.Append(helpm, _("&Help"))

            self.SetMenuBar(bar)
            self.Bind(wx.EVT_MENU, self._on_menu)
            self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

        def _mi(self, menu, label, cb):
            mi = menu.Append(wx.ID_ANY, label)
            self._id_cb[mi.GetId()] = cb

        def _on_menu(self, evt):
            cb = self._id_cb.get(evt.GetId())
            if cb:
                self._run(cb)

        def _run(self, cb):
            try:
                cb()
            except Exception:
                _say_failed()

        def _on_char_hook(self, evt):
            key = evt.GetKeyCode()
            ctrl = evt.ControlDown()
            if key == wx.WXK_ESCAPE:
                self.Close(); return
            if ctrl and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._run(self._cmd_apply); return
            if ctrl and key == wx.WXK_DOWN:
                self._run(self._cmd_next); return
            if ctrl and key == wx.WXK_UP:
                self._run(self._cmd_prev); return
            if key == wx.WXK_F5:
                self._run(self._cmd_play_layer); return
            if key == wx.WXK_F6:
                self._run(self._cmd_play_all); return
            if key == wx.WXK_F7:
                self._run(self._cmd_stop); return
            if key == wx.WXK_F8:
                self._run(self._cmd_play_cursor_notes); return
            if ctrl and key == ord("I"):
                self._run(self._cmd_add_note); return
            if ctrl and key == ord("R"):
                self._run(self._cmd_read_cursor_note); return
            evt.Skip()

        # -- helpers ----------------------------------------------------------
        def set_status(self, text):
            try:
                self.status.SetLabel(text)
            except Exception:
                pass
            _say(text)

        def refresh_layers(self, select=None):
            """Rebuild the layer list from the host's score and show the selected
            layer's text."""
            names = self._host.layer_names()
            self.layer_list.Set(names if names else [_("(no layers)")])
            if select is not None:
                self._layer_index = select
            if self._layer_index >= len(names):
                self._layer_index = max(0, len(names) - 1)
            if names:
                self.layer_list.SetSelection(self._layer_index)
                self._load_layer_text(self._layer_index)
            else:
                # the last layer is gone: do not leave its notes on screen
                self._show_text("")

        def _load_layer_text(self, index):
            try:
                txt = self._host.layer_text(index)
            except Exception:
                txt = ""
            self._show_text(txt or "")

        def _show_text(self, txt):
            """Replace the text, leaving the cursor on the line it was on. The
            text is rebuilt after every Apply, mute or volume change, and each
            time it threw the reader back to the top."""
            row = self._current_line_index()
            self.text.SetValue(txt)
            self._loaded_text = self.text.GetValue()
            pos = self.text.XYToPosition(0, min(row, self.text.GetNumberOfLines() - 1))
            self.text.SetInsertionPoint(max(0, pos))

        def _has_unapplied_text(self):
            return self.text.GetValue() != self._loaded_text

        def _commit_text(self):
            """Put edited text into its layer before anything that would replace
            the text or use the layer. Returns False, having said why, when the
            text has a mistake in it; the text is then left alone."""
            if not self._has_unapplied_text():
                return True
            ok, msg = self._host.apply_layer_text(self._layer_index,
                                                  self.text.GetValue())
            self.set_status(msg)
            if ok:
                self._loaded_text = self.text.GetValue()
                self._unsaved = True
            return ok

        def _may_discard(self):
            """Before losing the piece: offer to save it. False means stay."""
            if not (self._unsaved or self._has_unapplied_text()):
                return True
            answer = self._ask_save_changes()
            if answer == wx.ID_NO:
                return True
            if answer != wx.ID_YES:
                return False
            self._cmd_save_mqm()
            return not (self._unsaved or self._has_unapplied_text())

        def _ask_save_changes(self):
            dlg = wx.MessageDialog(
                # Translators: asked when closing the layer editor, or opening
                # another file in it, with changes that are not saved.
                self, _("This piece has changes that are not saved. Save them now?"),
                _("Please confirm"), wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
            try:
                return dlg.ShowModal()
            finally:
                dlg.Destroy()

        def _on_pick_layer(self, evt):
            idx = self.layer_list.GetSelection()
            if idx < 0 or not self._host.layer_names():
                return
            if idx == self._layer_index and self._has_unapplied_text():
                return
            if not self._commit_text():
                self.layer_list.SetSelection(self._layer_index)
                return
            self._layer_index = idx
            self._load_layer_text(idx)
            self.set_status(self._host.layer_summary(idx))

        # -- commands ---------------------------------------------------------
        def _cmd_apply(self):
            txt = self.text.GetValue()
            ok, msg = self._host.apply_layer_text(self._layer_index, txt)
            self.set_status(msg)
            if ok:
                self._unsaved = True
                self.refresh_layers(select=self._layer_index)

        def _cmd_revert(self):
            self._load_layer_text(self._layer_index)
            self.set_status(_("Reverted this layer's text."))

        def _cmd_next(self):
            n = len(self._host.layer_names())
            if n and self._commit_text():
                self._layer_index = (self._layer_index + 1) % n
                self.refresh_layers(select=self._layer_index)
                self.set_status(self._host.layer_summary(self._layer_index))

        def _cmd_prev(self):
            n = len(self._host.layer_names())
            if n and self._commit_text():
                self._layer_index = (self._layer_index - 1) % n
                self.refresh_layers(select=self._layer_index)
                self.set_status(self._host.layer_summary(self._layer_index))

        def _cmd_play_layer(self):
            if self._commit_text():
                self.set_status(self._host.play_layer(self._layer_index))

        def _cmd_play_all(self):
            if self._commit_text():
                self.set_status(self._host.play_all())

        def _cmd_stop(self):
            self.set_status(self._host.stop_playback())

        # -- adding and auditioning individual notes --------------------------
        def _cmd_add_note(self):
            """Add a note to the current layer by choosing from lists, instead of
            typing the line by hand. Builds a note line and inserts it at the
            cursor. The dialog offers the note name, octave, duration, velocity and
            a microtone (quarter-tone) choice — everything a note needs."""
            perc = self._host.layer_is_percussion(self._layer_index)
            dlg = _AddNoteDialog(self, perc,
                                 default_start=self._suggested_start(),
                                 ticks_per_quarter=self._ticks_per_quarter())
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return
                line = dlg.result_line()
            finally:
                dlg.Destroy()
            if not line:
                return
            self._insert_line_at_cursor(line)
            self.set_status(_("Added: {line}").format(line=line))

        def _cmd_play_cursor_notes(self):
            """Play whatever note(s) the cursor is on, or all the notes in the
            selection if text is selected. Parses just those lines through the host
            and plays them with the layer's instrument."""
            lines = self._selected_or_current_lines()
            if not lines:
                self.set_status(_("No note here to play."))
                return
            msg = self._host.play_note_lines(self._layer_index, lines)
            self.set_status(msg)

        def _cmd_read_cursor_note(self):
            """Speak the note the cursor is on, in words."""
            line = self._current_line_text()
            spoken = self._host.describe_note_line(line)
            self.set_status(spoken)

        # -- text-cursor helpers ---------------------------------------------
        def _current_line_index(self):
            # wx gives us the (x, y) via PositionToXY; y is the line number
            try:
                ok, x, y = self.text.PositionToXY(self.text.GetInsertionPoint())
                if ok:
                    return y
            except Exception:
                pass
            return 0

        def _all_lines(self):
            return self.text.GetValue().split("\n")

        def _current_line_text(self):
            lines = self._all_lines()
            i = self._current_line_index()
            if 0 <= i < len(lines):
                return lines[i]
            return ""

        def _selected_or_current_lines(self):
            """The lines covered by the selection, or just the cursor's line."""
            sel = self.text.GetStringSelection()
            if sel:
                return [ln for ln in sel.split("\n")]
            return [self._current_line_text()]

        def _suggested_start(self):
            """A sensible default start tick for a new note: just after the last
            note in the layer, so added notes land in sequence by default."""
            try:
                end = self._host.layer_next_start(self._layer_index)
            except Exception:
                end = 0
            # notes just typed or added are only in the text until Apply; counting
            # the layer alone put every added note on top of the last
            for ln in self._all_lines() if self._has_unapplied_text() else ():
                parts = ln.split()
                if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
                    end = max(end, int(parts[0]) + int(parts[1]))
            return end

        def _ticks_per_quarter(self):
            return getattr(getattr(self._host, "score", None),
                           "ticks_per_quarter", 480) or 480

        def _insert_line_at_cursor(self, line):
            """Insert a note line on its own line at the cursor position."""
            try:
                pos = self.text.GetInsertionPoint()
                ok, x, y = self.text.PositionToXY(pos)
                lines = self._all_lines()
                if not ok:
                    y = len(lines) - 1
                # insert after the current line
                insert_at = y + 1
                lines.insert(insert_at, line)
                self.text.SetValue("\n".join(lines))
                # move the cursor to the newly inserted line
                newpos = self.text.XYToPosition(0, insert_at)
                if newpos >= 0:
                    self.text.SetInsertionPoint(newpos)
            except Exception:
                # fallback: append at the end
                cur = self.text.GetValue()
                if cur and not cur.endswith("\n"):
                    cur += "\n"
                self.text.SetValue(cur + line + "\n")

        def _cmd_mute(self):
            if not self._commit_text():
                return
            self.set_status(self._host.toggle_mute(self._layer_index))
            self.refresh_layers(select=self._layer_index)

        def _cmd_solo(self):
            if not self._commit_text():
                return
            self.set_status(self._host.toggle_solo(self._layer_index))
            self.refresh_layers(select=self._layer_index)

        def _cmd_volume(self):
            if not self._commit_text():
                return
            cur = self._host.layer_volume(self._layer_index)
            val = self._ask_number(_("Layer volume"),
                                   _("Volume 0 to 100 percent:"), cur, 0, 100)
            if val is not None:
                self.set_status(self._host.set_layer_volume(self._layer_index, val))
                self.refresh_layers(select=self._layer_index)

        def _cmd_pan(self):
            if not self._commit_text():
                return
            cur = self._host.layer_pan(self._layer_index)
            val = self._ask_number(
                _("Stereo position"),
                _("Position -100 (left) to 100 (right), 0 is centre:"),
                cur, -100, 100)
            if val is not None:
                self.set_status(self._host.set_layer_pan(self._layer_index, val))
                self._unsaved = True
                self.refresh_layers(select=self._layer_index)

        def _cmd_rename(self):
            if not self._commit_text():
                return
            cur = self._host.layer_name(self._layer_index)
            dlg = wx.TextEntryDialog(self, _("New layer name:"),
                                     _("Rename layer"), cur or "")
            try:
                if dlg.ShowModal() == wx.ID_OK:
                    self.set_status(self._host.set_layer_name(
                        self._layer_index, dlg.GetValue()))
                    self._unsaved = True
                    self.refresh_layers(select=self._layer_index)
            finally:
                dlg.Destroy()

        def _cmd_delete(self):
            if self._host.layer_names() and self._confirm(
                    _("Delete this layer? This cannot be undone.")):
                self.set_status(self._host.delete_layer(self._layer_index))
                self._unsaved = True
                self.refresh_layers(select=max(0, self._layer_index - 1))

        def _cmd_add_layer(self):
            if not self._commit_text():
                return
            self.set_status(self._host.add_layer())
            self._unsaved = True
            self.refresh_layers(select=len(self._host.layer_names()) - 1)

        def _cmd_open_midi(self):
            if not self._may_discard():
                return
            path = self._ask_open_file(
                _("Open a MIDI file"),
                _("MIDI files") + " (*.mid;*.midi)|*.mid;*.midi|" +
                _("All files") + " (*.*)|*.*")
            if path:
                before = getattr(self._host, "score", None)
                self.set_status(self._host.load_midi(path))
                if getattr(self._host, "score", None) is not before:
                    self._unsaved = False
                    self.refresh_layers(select=0)

        def _cmd_open_mqm(self):
            if not self._may_discard():
                return
            path = self._ask_open_file(
                _("Open a Maqamusic file"),
                _("Maqamusic files") + " (*.mqm)|*.mqm|" +
                _("All files") + " (*.*)|*.*")
            if path:
                before = getattr(self._host, "score", None)
                self.set_status(self._host.load_mqm(path))
                if getattr(self._host, "score", None) is not before:
                    self._unsaved = False
                    self.refresh_layers(select=0)

        def _cmd_save_mqm(self):
            if not self._commit_text():
                return
            path = self._ask_save_file(
                _("Save as Maqamusic file"), "mqm",
                _("Maqamusic files") + " (*.mqm)|*.mqm")
            if path:
                self.set_status(self._host.save_mqm(path))
                self._note_saved(path)

        def _note_saved(self, path):
            """The host only answers with a sentence, so look at the file itself
            to know whether the piece is safe."""
            try:
                if time.time() - os.path.getmtime(path) < 60 and os.path.getsize(path):
                    self._unsaved = False
            except OSError:
                pass

        def _cmd_export_midi(self):
            if not self._commit_text():
                return
            path = self._ask_save_file(
                _("Export to MIDI"), "mid",
                _("MIDI files") + " (*.mid)|*.mid")
            if path:
                self.set_status(self._host.export_midi(path))

        def _cmd_close(self):
            self.Close()

        def _cmd_help(self):
            for ln in [
                _("This window shows a piece as layers. Pick a layer from the list on the left; its notes appear as text on the right."),
                _("Edit the notes as text, then choose Apply on the Layer menu (or Control Enter) to put your changes back into the layer."),
                _("The Layer menu also lets you mute, solo, delete, rename, or set the volume or stereo position of a layer, and play one layer or the whole piece."),
                _("The File menu opens a MIDI or .mqm file, saves the piece as .mqm, or exports it back to MIDI with no loss."),
            ]:
                _say(ln)

        def _cmd_help_format(self):
            for ln in [
                _("Each note is one line: start, duration, pitch, then velocity. Start and duration are in ticks; pitch is a name like C4 or a number."),
                _("After the velocity you can add options: cents for a microtone, for example cents=-50 for a half-flat; tied to tie into the next note."),
                _("Lines starting with a hash are comments. A line in square brackets starts a layer and sets its instrument, channel and stereo position."),
            ]:
                _say(ln)

        # -- small dialogs ----------------------------------------------------
        def _ask_number(self, title, prompt, cur, lo, hi):
            dlg = wx.TextEntryDialog(self, prompt, title, str(int(cur)))
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return None
                raw = dlg.GetValue().strip()
                v = int(round(float(raw)))
                return max(lo, min(hi, v))
            except Exception:
                _say(_("Please type a number."))
                return None
            finally:
                dlg.Destroy()

        def _confirm(self, msg):
            # OK and Cancel rather than Yes and No, which Escape cannot answer;
            # Cancel is the default because this is for things with no undo
            dlg = wx.MessageDialog(self, msg, _("Please confirm"),
                                   wx.OK | wx.CANCEL | wx.CANCEL_DEFAULT | wx.ICON_QUESTION)
            try:
                return dlg.ShowModal() == wx.ID_OK
            finally:
                dlg.Destroy()

        def _ask_open_file(self, title, wildcard):
            dlg = wx.FileDialog(self, title, wildcard=wildcard,
                                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
            try:
                if dlg.ShowModal() == wx.ID_OK:
                    return dlg.GetPath()
            finally:
                dlg.Destroy()
            return None

        def _ask_save_file(self, title, ext, wildcard):
            dlg = wx.FileDialog(self, title, wildcard=wildcard,
                                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
            try:
                dlg.SetFilename("piece." + ext)
                if dlg.ShowModal() == wx.ID_OK:
                    p = dlg.GetPath()
                    if not p.lower().endswith("." + ext):
                        p += "." + ext
                    return p
            finally:
                dlg.Destroy()
            return None

        def _on_close(self, evt):
            # NVDA shutting down cannot be refused, so it is not asked then
            if evt.CanVeto() and not self._may_discard():
                evt.Veto()
                return
            try:
                self._host.editor_closed()
            except Exception:
                pass
            _post_popup()
            self.Destroy()
