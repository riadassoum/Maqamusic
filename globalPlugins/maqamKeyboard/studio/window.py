# -*- coding: UTF-8 -*-
"""The studio window. Only native controls, so that a screen reader reads them
by itself; what an action did is spoken through one function handed in.

    open_studio(speak, config_dir, play_state=None)   opens it or brings it forward
    close_studio(quiet=False)                         quiet: no questions; unsaved
                                                      work stays as a recovery copy

Keys are handled here from the table in commands.py and not as menu
accelerators, because wx would also take them in text fields, and because on an
Arabic keyboard layout the bracket and punctuation keys have to be recognised
by their place.
"""

import os
import time

import wx

from . import actions, commands, imports, model, plugins, projectfile, templates
from .i18n import _, lib
from .model import beats_text, number

try:
    import gui as _nvda_gui
except Exception:
    _nvda_gui = None

_frame = None

_KEY_NAMES = {
    wx.WXK_LEFT: "Left", wx.WXK_RIGHT: "Right", wx.WXK_UP: "Up", wx.WXK_DOWN: "Down",
    wx.WXK_PAGEUP: "PageUp", wx.WXK_PAGEDOWN: "PageDown", wx.WXK_HOME: "Home",
    wx.WXK_END: "End", wx.WXK_SPACE: "Space", wx.WXK_RETURN: "Enter",
    wx.WXK_NUMPAD_ENTER: "Enter", wx.WXK_DELETE: "Delete", wx.WXK_INSERT: "Insert",
    wx.WXK_ESCAPE: "Escape", wx.WXK_TAB: "Tab",
}
_KEY_NAMES.update({wx.WXK_F1 + i: "F%d" % (i + 1) for i in range(12)})
# Keys named by their place on the keyboard, whatever the layout prints on them.
_PLACES = {0x1A: "[", 0x1B: "]", 0x27: ";", 0x28: "'", 0x33: ",", 0x34: ".", 0x0C: "-", 0x0D: "="}
_SHIFTED = {"{": "[", "}": "]", ":": ";", '"': "'", "<": ",", ">": ".", "_": "-", "+": "="}

# The musical keyboard: four rows, an octave each, a degree of the maqam per key.
_ROWS = ("ZXCVBNM,./", "ASDFGHJKL;'", "QWERTYUIOP[]", "1234567890-=")
_NOTE_KEYS = {key: (row, column) for row, keys in enumerate(_ROWS)
              for column, key in enumerate(keys)}


def key_name(event):
    """"S", "[", "PageUp" ... without the modifiers."""
    code = event.GetKeyCode()
    if code in _KEY_NAMES:
        return _KEY_NAMES[code]
    if wx.Platform == "__WXMSW__":
        place = (event.GetRawKeyFlags() >> 16) & 0xFF
        if place in _PLACES:
            return _PLACES[place]
    if 0 < code < 128:
        # With Control held some platforms report control characters.
        char = chr(code + 64) if 1 <= code <= 26 else chr(code)
        return _SHIFTED.get(char, char.upper())
    return ""


def chord(event):
    name = key_name(event)
    if not name:
        return ""
    parts = [word for word, down in (("Ctrl", event.ControlDown()), ("Alt", event.AltDown()),
                                     ("Shift", event.ShiftDown())) if down]
    return "+".join(parts + [name])


def _normal(key):
    """One spelling for a key, whatever order its modifiers were written in."""
    parts = key.split("+")
    return "+".join([m for m in ("Ctrl", "Alt", "Shift") if m in parts[:-1]] + parts[-1:])


def _guard(fn):
    """No error may escape into NVDA; the user hears that it failed."""
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            lib("enginelink")._log_exception("studio command")
            if _frame is not None:
                # Translators: spoken when a command failed unexpectedly.
                _frame.speak(_("That did not work."))
    return run


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

class Dialog(wx.Dialog):
    """A resizable dialog that closes on Escape and has a help text on F1."""

    help_text = ""

    def __init__(self, parent, title):
        wx.Dialog.__init__(self, parent, title=title,
                           style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.frame = parent if isinstance(parent, StudioFrame) else parent.frame
        self.studio = self.frame.studio
        self.keys = {}
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(self.sizer)
        self.Bind(wx.EVT_CHAR_HOOK, _guard(self._on_key))

    def add(self, control, grow=0):
        self.sizer.Add(control, grow, wx.ALL | wx.EXPAND, 4)
        return control

    def labelled(self, label, control, grow=0):
        """A screen reader takes the static text made just before a control as
        its name, so the label is made first: `control` is a function."""
        self.add(wx.StaticText(self, label=label))
        made = control()
        made.SetName(label.replace("&", ""))
        return self.add(made, grow)

    def button(self, label, action, sizer=None):
        b = wx.Button(self, label=label)
        b.Bind(wx.EVT_BUTTON, _guard(lambda event: action()))
        if sizer is None:
            self.add(b)
        else:
            sizer.Add(b, 0, wx.ALL, 3)
        return b

    def row(self):
        sizer = wx.WrapSizer(wx.HORIZONTAL)
        self.sizer.Add(sizer, 0, wx.EXPAND)
        return sizer

    def ok_cancel(self):
        self.sizer.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 6)

    def close_button(self):
        # Translators: a button that closes a window.
        b = wx.Button(self, wx.ID_CANCEL, _("Close"))
        self.add(b)

    def show(self):
        self.Fit()
        self.SetMinSize((360, 200))
        self.CentreOnParent()
        result = self.ShowModal()
        self.Destroy()
        return result

    def _on_key(self, event):
        key = chord(event)
        if key == "F1":
            self.frame.speak(self.help_text or self.GetTitle())
            return
        action = self.keys.get(key)
        focus = wx.Window.FindFocus()
        if action is not None and not (isinstance(focus, wx.TextCtrl) and "+" not in key
                                       and not key.startswith("F")):
            action()
            return
        event.Skip()


class Form(Dialog):
    """A dialog made from a list of fields:
    (name, label, kind, value, choices); kind is text, check, choice or list."""

    def __init__(self, parent, title, fields, help_text=""):
        Dialog.__init__(self, parent, title)
        self.help_text = help_text
        self.controls = {}
        for name, label, kind, value, choices in fields:
            if kind == "check":
                control = self.add(wx.CheckBox(self, label=label))
                control.SetValue(bool(value))
            elif kind == "text":
                control = self.labelled(label, lambda: wx.TextCtrl(self, value=str(value)))
            else:
                make = wx.Choice if kind == "choice" else wx.ListBox
                control = self.labelled(label, lambda: make(self, choices=list(choices)),
                                        1 if kind == "list" else 0)
                if choices:
                    control.SetSelection(value or 0)
            self.controls[name] = control
        self.ok_cancel()

    def ask(self):
        """{name: value} or None. Choices give their index."""
        self.Fit()
        self.CentreOnParent()
        next(iter(self.controls.values())).SetFocus()
        try:
            if self.ShowModal() != wx.ID_OK:
                return None
            return {name: c.GetSelection() if isinstance(c, (wx.Choice, wx.ListBox))
                    else c.GetValue() for name, c in self.controls.items()}
        finally:
            self.Destroy()


class Rows(wx.ListCtrl):
    """A list with one line per row. When an action changes the row the user is
    on, NVDA would read all of it after our own short answer ("muted"), so the
    add-on asks choose_overlay() below to keep such rows quiet."""

    alive = []

    def __init__(self, parent, name):
        wx.ListCtrl.__init__(self, parent, size=(460, 200), style=wx.LC_REPORT
                             | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER)
        self.InsertColumn(0, name, width=440)
        self.SetName(name)
        self.busy = False
        Rows.alive.append(self)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._gone)

    def _gone(self, event):
        Rows.alive[:] = [r for r in Rows.alive if r is not self]
        event.Skip()

    def fill(self, texts, selected=None):
        """Show these rows, touching only what is different."""
        self.busy = True
        try:
            while self.GetItemCount() > len(texts):
                self.DeleteItem(self.GetItemCount() - 1)
            for i, text in enumerate(texts):
                if i >= self.GetItemCount():
                    self.InsertItem(i, text)
                elif self.GetItemText(i) != text:
                    self.SetItem(i, 0, text)
            if texts:
                self.choose(self.chosen() if selected is None else selected)
        finally:
            self.busy = False

    def chosen(self):
        return self.GetFirstSelected()

    def choose(self, index):
        index = max(0, min(self.GetItemCount() - 1, index))
        if self.GetItemCount() and (index != self.GetFirstSelected()
                                    or index != self.GetFocusedItem()):
            self.Select(index)
            self.Focus(index)


# ---------------------------------------------------------------------------
# Plug-ins
# ---------------------------------------------------------------------------

class PluginBrowser(Dialog):
    """Choose a plug-in: type to search, favourites come first."""

    def __init__(self, parent, kind=None):
        # Translators: title of the window for choosing a plug-in.
        Dialog.__init__(self, parent, _("Choose a plug-in"))
        # Translators: help for the plug-in browser.
        self.help_text = _("Type part of a name or maker, then press Tab to reach the list. "
                           "Control F makes the plug-in a favourite, and favourites come first.")
        self.choice = None
        # Translators: the field for searching plug-ins.
        self.words = self.labelled(_("&Search"), lambda: wx.TextCtrl(self))
        self.kinds = (None, "instrument", "effect")
        # Translators: which plug-ins are listed.
        self.kind = self.labelled(_("&Kind"), lambda: wx.Choice(
            # Translators: kinds of plug-ins.
            self, choices=[_("all"), _("instruments"), _("effects")]))
        self.kind.SetSelection(self.kinds.index(kind))
        # Translators: the list of plug-ins.
        self.list = self.labelled(_("&Plug-ins"), lambda: Rows(self, _("Plug-ins")), 1)
        self.words.Bind(wx.EVT_TEXT, lambda e: self.refresh())
        self.kind.Bind(wx.EVT_CHOICE, lambda e: self.refresh())
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.accept())
        self.Bind(wx.EVT_BUTTON, lambda e: self.accept(), id=wx.ID_OK)
        self.keys["Ctrl+F"] = self.favourite
        self.ok_cancel()
        self.refresh()

    def refresh(self):
        catalogue = self.studio.catalogue
        self.found = catalogue.search(self.words.GetValue(),
                                      self.kinds[self.kind.GetSelection()])
        rows = []
        for d in self.found:
            parts = [d["name"], d.get("vendor", ""), d.get("format", "").upper()]
            if d.get("bits") == 32:
                # Translators: an older plug-in made for 32-bit programs.
                parts.append(_("32 bit"))
            if plugins.key_of(d) in catalogue.favourites:
                parts.append(_("favourite"))
            rows.append(", ".join(p for p in parts if p))
        self.list.fill(rows, 0)

    def favourite(self):
        i = self.list.chosen()
        if i >= 0:
            on = self.studio.catalogue.toggle_favourite(self.found[i])
            self.frame.speak(_("favourite") if on else _("not a favourite"))
            self.refresh()

    def accept(self):
        i = self.list.chosen()
        if i >= 0:
            self.choice = self.found[i]
            self.EndModal(wx.ID_OK)
        else:
            # Translators: spoken when a search has no result.
            self.frame.speak(_("Nothing found"))

    def ask(self):
        self.Fit()
        try:
            return self.choice if self.ShowModal() == wx.ID_OK else None
        finally:
            self.Destroy()


class ParamDialog(Dialog):
    """The parameters of one plug-in, in the plug-in's own units."""

    def __init__(self, parent, fid):
        self.fid = fid
        _t, f = parent.frame.studio.project.find_fx(fid) if not isinstance(
            parent, StudioFrame) else parent.studio.project.find_fx(fid)
        # Translators: title of the window with a plug-in's settings.
        Dialog.__init__(self, parent, _("Parameters of {name}").format(name=f.name))
        # Translators: help for the parameter window.
        self.help_text = _(
            "In the list, Left and Right arrow change the value, with Shift in small steps and "
            "with Control in large ones. Enter goes to the field where you can type a value, such "
            "as 400 Hz. Control F keeps the parameter at the top, Control D returns to its "
            "default, Control R says the value again, Control M automates it, and Control Space "
            "plays or stops.")
        self.rows = []
        self.sending = self.waiting = self.asked = None
        # Translators: the field for searching parameters.
        self.words = self.labelled(_("&Search"), lambda: wx.TextCtrl(self))
        # Translators: the list of parameters.
        self.list = self.labelled(_("&Parameters"), lambda: Rows(self, _("Parameters")), 1)
        # Translators: a slider for a parameter's value.
        self.slider = self.labelled(_("&Value"), lambda: wx.Slider(self, maxValue=1000))
        # Translators: a field for typing a parameter's value; Enter sets it.
        self.typed = self.labelled(_("&Type a value and press Enter"), lambda: wx.TextCtrl(
            self, style=wx.TE_PROCESS_ENTER))
        self.close_button()
        self.words.Bind(wx.EVT_TEXT, lambda e: self.show_rows())
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self.selected())
        self.slider.Bind(wx.EVT_SLIDER, _guard(lambda e: self.set_value(
            self.slider.GetValue() / 1000.0)))
        self.typed.Bind(wx.EVT_TEXT_ENTER, _guard(lambda e: self.set_text()))
        for keys, step in (("", 0.01), ("Shift+", 0.001), ("Ctrl+", 0.1)):
            self.keys[keys + "Left"] = lambda s=step: self.nudge(-s)
            self.keys[keys + "Right"] = lambda s=step: self.nudge(s)
        self.keys["Enter"] = self.enter
        self.keys["Ctrl+F"] = self.favourite
        self.keys["Ctrl+D"] = lambda: self.current() and self.set_value(self.current()["def"])
        self.keys["Ctrl+R"] = lambda: self.current() and self.frame.speak(self.current()["text"])
        self.keys["Ctrl+M"] = self.automate
        self.keys["Ctrl+Space"] = lambda: self.frame.speak(self.studio.play_stop())
        self.keys["Ctrl+Z"] = lambda: (self.frame.speak(self.studio.undo()), self.load())
        self.load()

    def _on_key(self, event):
        # The arrows belong to the list; elsewhere they do what they always do.
        name = key_name(event)
        if name in ("Left", "Right", "Enter") and not self.list.HasFocus():
            event.Skip()
            return
        Dialog._on_key(self, event)

    def load(self):
        def loaded(rows):
            if not self:
                return              # closed meanwhile
            self.rows = rows or []
            self.show_rows()
        self.studio.fx_params(self.fid, loaded)

    def show_rows(self):
        now = self.current()
        words = self.words.GetValue().lower().split()
        self.shown = [p for p in self.rows if 
            lib("saynames").matches(words, p["name"], p.get("group", ""))]
        ids = [p["id"] for p in self.shown]
        self.list.fill([self.row_text(p) for p in self.shown],
                       ids.index(now["id"]) if now and now["id"] in ids else 0)
        self.selected()

    def row_text(self, p):
        parts = [p.get("said", p["name"]), p["text"]]
        if p.get("favourite"):
            parts.append(_("favourite"))
        if p.get("readOnly"):
            # Translators: a value that is only shown and cannot be changed.
            parts.append(_("read only"))
        t, _f = self.studio.project.find_fx(self.fid)
        lane = t.lane("fx:%s:%s" % (self.fid, p["id"])) if t else None
        if lane and lane["points"]:
            # Translators: a parameter that automation controls.
            parts.append(_("automated"))
        return ", ".join(parts)

    shown = ()

    def current(self):
        i = self.list.chosen()
        return self.shown[i] if 0 <= i < len(self.shown) else None

    def selected(self):
        p = self.current()
        if p is not None and not self.list.busy:
            self.slider.SetValue(int(round(p["value"] * 1000)))
            self.typed.ChangeValue(p["text"])

    def nudge(self, step):
        p = self.current()
        if p is None:
            return
        if p.get("steps"):
            step = (1 if step > 0 else -1) / float(p["steps"])   # switches go by position
        # From the value last asked for: the answer may still be on its way.
        base = self.asked[1] if self.sending and self.asked[0] is p else p["value"]
        self.set_value(max(0.0, min(1.0, base + step)))

    def set_value(self, value):
        """One request at a time; while it is under way only the newest value
        waits, so holding a key down never builds a queue."""
        p = self.current()
        if p is None or p.get("readOnly"):
            return
        self.asked = (p, value)
        if self.sending:
            self.waiting = (p, value)
            return
        self.sending = p
        self.studio.set_param(self.fid, p, value=value, done=lambda text: self.changed(p, text))
        # An answer that never comes must not block the dialog for good.
        wx.CallLater(1500, self.unblock, p)

    def unblock(self, p):
        if self and self.sending is p:
            self.sending = None

    def changed(self, p, text):
        if not self:
            return
        self.sending = None
        if self.waiting:
            (q, value), self.waiting = self.waiting, None
            if q is self.current():
                self.set_value(value)
                return
        self.frame.speak(text)
        self.update(p)

    def update(self, p):
        if p in self.shown:
            self.list.SetItem(self.shown.index(p), 0, self.row_text(p))
        if p is self.current():
            self.slider.SetValue(int(round(p["value"] * 1000)))
            self.typed.ChangeValue(p["text"])

    def set_text(self):
        p = self.current()
        if p is not None:
            self.studio.set_param(self.fid, p, text=self.typed.GetValue(),
                                  done=lambda text: self.changed(p, text))

    def enter(self):
        self.typed.SetFocus()
        self.typed.SelectAll()

    def favourite(self):
        p = self.current()
        if p is not None:
            self.frame.speak(self.studio.toggle_favourite_param(self.fid, p["id"]))
            p["favourite"] = not p.get("favourite")
            self.update(p)

    def automate(self):
        p = self.current()
        if p is None:
            return
        t, f = self.studio.project.find_fx(self.fid)
        self.studio.track_id = t.id
        AutomationDialog(self, "fx:%s:%s" % (self.fid, p["id"]), p["name"], p["value"]).show()
        self.update(p)


class PresetDialog(Dialog):
    """Presets of a plug-in: Enter loads one and the list stays open, so they
    can be compared by ear."""

    def __init__(self, parent, fid):
        self.fid = fid
        studio = parent.studio if isinstance(parent, StudioFrame) else parent.frame.studio
        _t, f = studio.project.find_fx(fid)
        # Translators: title of the window with a plug-in's presets.
        Dialog.__init__(self, parent, _("Presets of {name}").format(name=f.name))
        # Translators: help for the preset window.
        self.help_text = _("Enter loads the preset and leaves the list open. Control Space plays "
                           "or stops. Your own presets come first.")
        self.found, self.shown = [], []
        self.words = self.labelled(_("&Search"), lambda: wx.TextCtrl(self))
        # Translators: the list of presets.
        self.list = self.labelled(_("&Presets"), lambda: Rows(self, _("Presets")), 1)
        row = self.row()
        # Translators: button that loads a preset.
        self.button(_("&Load"), self.load, row)
        # Translators: button that stores the present settings as a preset.
        self.button(_("Save as &my preset"), self.save, row)
        self.close_button()
        self.words.Bind(wx.EVT_TEXT, lambda e: self.refresh())
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, _guard(lambda e: self.load()))
        self.keys["Ctrl+Space"] = lambda: self.frame.speak(self.studio.play_stop())
        self.fetch()

    def fetch(self):
        def got(found):
            if self:
                self.found = found
                self.refresh()
        self.studio.fx_presets(self.fid, got)

    def refresh(self):
        words = self.words.GetValue().lower().split()
        self.shown = [p for p in self.found if lib("saynames").matches(words, p[2])]
        # Translators: marks a preset saved by the user.
        self.list.fill([self.studio.preset_text(self.fid, p[2], p[0]) + (", " + _("mine") if p[0] == "own" else "") for p in self.shown], 0)

    def load(self):
        i = self.list.chosen()
        if 0 <= i < len(self.shown):
            self.frame.speak(self.studio.load_preset(self.fid, *self.shown[i]))
        else:
            # Translators: spoken when a plug-in offers no presets.
            self.frame.speak(_("This plug-in offers no presets. You can save your own."))

    def save(self):
        # Translators: asks for a name.
        name = self.frame.ask_text(_("Name of the preset"), "", self)
        if name:
            self.frame.speak(self.studio.save_preset(self.fid, name))
            wx.CallLater(400, lambda: self and self.fetch())


class ChainDialog(Dialog):
    """The plug-ins of one track, in the order the sound goes through them."""

    def __init__(self, parent, tid):
        self.tid = tid
        t = parent.studio.project.track(tid)
        # Translators: title of the window with a track's plug-ins.
        Dialog.__init__(self, parent, _("Plug-ins of {name}").format(name=t.name))
        # Translators: help for the window with a track's plug-ins.
        self.help_text = _(
            "Enter opens the parameters. B switches the plug-in off and on, Delete removes it, "
            "Control Up and Control Down change the order, P opens the presets, W its own window, "
            "and C compares two versions of the settings.")
        # Translators: the list of plug-ins on a track.
        self.list = self.labelled(_("&Plug-ins, in order"), lambda: Rows(self, _("Plug-ins")), 1)
        s, one = self.studio, self.with_fx
        row = self.row()
        # Translators: buttons in the window with a track's plug-ins.
        self.button(_("&Add"), self.insert, row)
        self.button(_("Para&meters"), one(lambda f: ParamDialog(self, f).show()), row)
        self.button(_("P&resets"), one(lambda f: PresetDialog(self, f).show()), row)
        self.button(_("&Bypass"), one(s.toggle_bypass), row)
        self.button(_("R&emove"), one(s.remove_fx), row)
        self.button(_("Its own &window"), one(s.open_editor), row)
        self.button(_("&Compare A and B"), one(s.switch_snapshot), row)
        self.button(_("&More"), self.more, row)
        self.close_button()
        self.keys.update({
            "Enter": self.enter, "Insert": self.insert, "Delete": one(s.remove_fx),
            "B": one(s.toggle_bypass), "C": one(s.switch_snapshot), "W": one(s.open_editor),
            "P": one(lambda f: PresetDialog(self, f).show()),
            "Ctrl+Up": one(lambda f: s.move_fx(f, -1), -1),
            "Ctrl+Down": one(lambda f: s.move_fx(f, 1), 1),
            "Ctrl+C": one(s.copy_fx), "Ctrl+V": lambda: self.said(s.paste_fx()),
            "Ctrl+Z": lambda: self.said(s.undo()), "Ctrl+Y": lambda: self.said(s.redo()),
            "I": one(s.fx_details), "Ctrl+Space": lambda: self.said(s.play_stop())})
        self.refresh(0)
        s.changed_hooks.append(self.refresh_later)

    def show(self):
        self.studio.select_track(self.tid)
        try:
            return Dialog.show(self)
        finally:
            self.studio.changed_hooks.remove(self.refresh_later)

    def refresh_later(self):
        wx.CallAfter(lambda: self and self.refresh())

    def chain(self):
        t = self.studio.project.track(self.tid)
        return t.fx if t else []

    def refresh(self, select=None):
        chain = self.chain()
        # Translators: a track without plug-ins.
        self.list.fill([self.studio.fx_text(f) for f in chain] or [_("No plug-ins. Press Insert "
                                                                    "to add one.")], select)

    def said(self, text):
        if text:
            self.frame.speak(text)
        self.refresh()

    def with_fx(self, action, follow=0):
        def run():
            i, chain = self.list.chosen(), self.chain()
            if not 0 <= i < len(chain):
                # Translators: refusal.
                self.frame.speak(_("There is no plug-in here."))
                return
            text = action(chain[i].id)
            self.refresh(i + follow)
            if isinstance(text, str) and text:
                self.frame.speak(text)
        return run

    def enter(self):
        focus = wx.Window.FindFocus()
        if isinstance(focus, wx.Button):
            focus.ProcessWindowEvent(wx.CommandEvent(wx.wxEVT_BUTTON, focus.GetId()))
        elif self.chain():
            self.with_fx(lambda f: ParamDialog(self, f).show())()
        else:
            self.insert()

    def insert(self):
        t = self.studio.project.track(self.tid)
        desc = PluginBrowser(self, "effect" if t.kind != "track" or t.instrument else None).ask()
        if desc is not None:
            self.said(self.studio.add_fx(desc, tid=self.tid))
            self.refresh(len(self.chain()) - 1)

    def more(self):
        s, one = self.studio, self.with_fx
        choices = [
            # Translators: further commands for a plug-in.
            (_("Details"), one(s.fx_details)),
            (_("How quarter tones reach it"), one(self.tuning)),
            (_("Run in a process of its own (safer), or inside the engine (faster)"), one(s.toggle_isolated)),
            (_("Load again after a crash"), one(s.reload_fx)),
            (_("Copy this plug-in"), one(s.copy_fx)),
            (_("Copy the whole chain"), lambda: self.said(s.copy_fx())),
            (_("Paste plug-ins"), lambda: self.said(s.paste_fx())),
            (_("Save the chain"), self.save_chain),
            (_("Load a saved chain"), self.load_chain)]
        # Translators: title of a list of further commands.
        i = self.frame.ask_choice(_("More for this plug-in"), [c[0] for c in choices], 0, self)
        if i is not None:
            choices[i][1]()

    def tuning(self, fid):
        s = self.studio
        _t, f = s.project.find_fx(fid)
        routes = s.TUNING_ROUTES
        i = self.frame.ask_choice(_("How quarter tones reach it"),
                                  [s.tuning_route_text(r) for r in routes],
                                  routes.index(f.tuning), self)
        return None if i is None else s.set_tuning(fid, routes[i])

    def save_chain(self):
        # Translators: asks for a name.
        name = self.frame.ask_text(_("Name of the chain"), "", self)
        if name:
            self.said(self.studio.save_chain(name))

    def load_chain(self):
        names = self.studio.catalogue.chains()
        # Translators: title of the list of saved plug-in chains.
        i = self.frame.ask_choice(_("Saved chains"), names, 0, self)
        if i is not None:
            self.said(self.studio.load_chain(names[i]))


# ---------------------------------------------------------------------------
# Notes, automation, mixer
# ---------------------------------------------------------------------------

class NotesDialog(Dialog):
    """Every note of an item as a row; each is heard as it is reached."""

    def __init__(self, parent):
        # Translators: title of the note editor.
        Dialog.__init__(self, parent, _("Notes"))
        # Translators: help for the note editor.
        self.help_text = _(
            "Up and Down go from note to note and you hear each one. Alt Up and Alt Down move the "
            "note along the maqam; with Shift by quarter tones; Control Up and Control Down by "
            "semitones, with Shift by one cent. Alt Left and Alt Right move it in time, with Shift "
            "they change its length. Minus and equals change how hard it is played. Control Space "
            "selects several notes. Insert adds a note, Delete removes it, F2 types a pitch, C the "
            "exact cents. Q quantises, S snaps to the maqam, T opens all tools, I tells "
            "everything about the note, Space plays or stops.")
        # Translators: the list of notes.
        self.list = self.labelled(_("&Notes"), lambda: Rows(self, _("Notes")), 1)
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, _guard(lambda e: self.reached()))
        row, s = self.row(), self.studio
        # Translators: buttons in the note editor.
        self.button(_("&Add note"), self.insert, row)
        self.button(_("&Tools"), self.tools, row)
        self.close_button()
        grid = lambda n: n * s.project.grid                     # noqa: E731
        do = self.do
        self.keys.update({
            "Alt+Up": do(s.change_degree, 1), "Alt+Down": do(s.change_degree, -1),
            "Alt+Shift+Up": do(s.change_pitch, 50), "Alt+Shift+Down": do(s.change_pitch, -50),
            "Ctrl+Up": do(s.change_pitch, 100), "Ctrl+Down": do(s.change_pitch, -100),
            "Ctrl+Shift+Up": do(s.change_pitch, 1), "Ctrl+Shift+Down": do(s.change_pitch, -1),
            "Alt+Right": lambda: do(s.move_notes, grid(1))(),
            "Alt+Left": lambda: do(s.move_notes, grid(-1))(),
            "Alt+Shift+Right": lambda: do(s.change_length, grid(1))(),
            "Alt+Shift+Left": lambda: do(s.change_length, grid(-1))(),
            "-": do(s.change_velocity, -5), "=": do(s.change_velocity, 5),
            "Ctrl+Space": do(s.toggle_note), "Ctrl+A": do(s.select_notes),
            "Delete": do(s.delete_notes), "Insert": self.insert, "F2": self.type_pitch,
            "C": self.type_cents, "Q": self.quantise, "S": do(s.snap_to_maqam), "T": self.tools,
            "I": lambda: self.frame.speak(s.note_full_text()),
            "Space": lambda: self.frame.speak(s.play_stop()), "P": do(s.play_note),
            "Ctrl+C": do(s.copy_notes), "Ctrl+X": do(s.copy_notes, True),
            "Ctrl+V": do(s.paste_notes), "Ctrl+Z": do(s.undo), "Ctrl+Y": do(s.redo)})
        self.refresh()

    def do(self, action, *args):
        def run():
            text = action(*args)
            self.refresh()
            if text:
                self.frame.speak(text)
        return run

    def refresh(self):
        s = self.studio
        c = s.current_item()
        if c is None or c.kind != "midi":
            self.shown = []
            self.list.fill([])
            return
        visible = s.visible_notes(c)
        self.shown = [i for i, _n in visible]
        rows = [(_("selected") + ", " if i in s.note_selection else "") + s.note_text(n, c)
                for i, n in visible]
        if s.note_index not in self.shown and self.shown:
            s.note_index = self.shown[0]
        self.list.fill(rows, self.shown.index(s.note_index) if self.shown else None)

    def reached(self):
        i = self.list.chosen()
        if self.list.busy or not 0 <= i < len(self.shown):
            return
        s = self.studio
        s.note_index = self.shown[i]
        c = s.current_item()
        n = c.take.notes[s.note_index]
        s.cursor = s.note_place(c, n)
        s._sound([n], c)

    def insert(self):
        s = self.studio
        now = s.project.maqam_at(s.cursor)[1]
        try:
            now = s.current_note().pitch
        except actions_cannot():
            pass
        pitch = self.ask_pitch(now)
        if pitch is None:
            return
        answer = Form(self, _("Add note"), [
            # Translators: where a new note goes, as bar and beat like "2 1.5".
            ("place", _("Bar and beat"), "text", "%d %s" % (
                s.project.bar_beat(s.cursor)[0], number(s.project.bar_beat(s.cursor)[1], 3)), None),
            # Translators: the length of a new note.
            ("length", _("Length in beats"), "text", number(s.project.grid, 3), None)]).ask()
        if answer is None:
            return
        beat = self.frame.read_place(answer["place"])
        length = self.frame.read_number(answer["length"])
        if beat is not None and length:
            self.do(s.add_note, pitch, length, 0.8, beat)()

    def ask_pitch(self, now):
        """A pitch by degree of the maqam or as a name; absolute cents."""
        s = self.studio
        name, tonic = s.project.maqam_at(s.cursor)
        degrees = s.project.degrees(name)
        pitches = [tonic + 1200.0 * o + d for o in range(-3, 4) for d in degrees]
        nearest = min(range(len(pitches)), key=lambda i: abs(pitches[i] - now))
        i = self.frame.ask_choice(
            # Translators: title of the list of pitches of a maqam.
            _("Pitch, in {maqam}").format(maqam=s.maqam_text()),
            ["%s, %s" % (model.pitch_name(p), s.degree_text(p, s.cursor)) for p in pitches],
            nearest, self)
        return None if i is None else pitches[i]

    def type_pitch(self):
        try:
            now = self.studio.current_note().pitch
        except actions_cannot() as reason:
            self.frame.speak(str(reason))
            return
        pitch = self.ask_pitch(now)
        if pitch is not None:
            self.do(self.studio.set_pitch, pitch)()

    def type_cents(self):
        try:
            now = self.studio.current_note().cents
        except actions_cannot() as reason:
            self.frame.speak(str(reason))
            return
        # Translators: asks for a note's exact tuning.
        value = self.frame.ask_number(_("Cents from the key, minus 100 to 100"), now, self)
        if value is not None:
            self.do(self.studio.set_cents, value)()

    def quantise(self):
        s = self.studio
        grids = s.GRIDS
        now = min(range(len(grids)), key=lambda i: abs(grids[i] - s.project.grid))
        # Translators: title and fields of the window that evens out timing.
        answer = Form(self, _("Quantise"), [
            ("grid", _("Grid"), "choice", now, [beats_text(g) for g in grids]),
            ("strength", _("Strength in percent"), "text", "100", None),
            ("swing", _("Swing in percent, up to 50"), "text", "0", None),
            ("ends", _("Also round the lengths"), "check", False, None)]).ask()
        if answer is None:
            return
        strength = self.frame.read_number(answer["strength"])
        swing = self.frame.read_number(answer["swing"])
        if strength is not None and swing is not None:
            self.do(s.quantise, grids[answer["grid"]], strength / 100.0,
                    max(0.0, min(0.5, swing / 100.0)), answer["ends"])()

    def tools(self):
        s = self.studio
        choices = [
            # Translators: tools of the note editor.
            (_("Quantise"), self.quantise), (_("Snap to maqam"), self.do(s.snap_to_maqam)),
            (_("Change to another maqam"), self.other_maqam),
            (_("Which maqam is this"), self.do(s.identify_maqam)),
            (_("Humanise"), self.do(s.humanise)), (_("Legato"), self.do(s.make_legato)),
            (_("Staccato"), self.do(s.make_staccato)), (_("Invert"), self.do(s.invert_notes)),
            (_("Crescendo"), self.do(s.crescendo, 40, 110)),
            (_("Diminuendo"), self.do(s.crescendo, 110, 40)),
            (_("Even velocity"), self.do(s.even_velocity)),
            (_("Select all notes of this pitch"), self.do(s.select_notes, True))]
        # Translators: title of the list of note tools.
        i = self.frame.ask_choice(_("Tools"), [c[0] for c in choices], 0, self)
        if i is not None:
            choices[i][1]()

    def other_maqam(self):
        name = self.frame.ask_maqam(self)
        if name:
            self.do(self.studio.change_maqam_of_notes, name)()


def actions_cannot():
    from .base import Cannot
    return Cannot


class AutomationDialog(Dialog):
    """The automation points of one thing on the current track."""

    def __init__(self, parent, target=None, name="", value=0.0):
        studio = parent.studio if isinstance(parent, StudioFrame) else parent.frame.studio
        t = studio._track()
        # Translators: title of the automation window.
        Dialog.__init__(self, parent, _("Automation of {name}").format(name=t.name))
        # Translators: help for the automation window.
        self.help_text = _(
            "Choose what to automate, then go through its points with Up and Down. Insert adds a "
            "point at the cursor, Enter types a value, minus and equals change it, S changes how "
            "it goes on to the next point, Delete removes it, and R makes a ramp over the time "
            "selection. Page Up and Page Down move the cursor by bars.")
        self.name, self.value = name, value
        s = self.studio
        self.targets = s.automation_targets(t)
        if target and target not in [x[0] for x in self.targets]:
            self.targets.append((target, s.param_name(target, name)))
        # Translators: what is automated.
        self.what = self.labelled(_("&What"), lambda: wx.Choice(
            self, choices=[x[1] for x in self.targets]))
        self.what.SetSelection([x[0] for x in self.targets].index(target) if target else 0)
        # Translators: the list of automation points.
        self.list = self.labelled(_("&Points"), lambda: Rows(self, _("Points")), 1)
        row = self.row()
        # Translators: buttons in the automation window.
        self.button(_("&Add point at the cursor"), self.insert, row)
        self.button(_("&Ramp over the time selection"), self.ramp, row)
        self.button(_("&Delete point"), self.delete, row)
        self.close_button()
        self.what.Bind(wx.EVT_CHOICE, lambda e: self.refresh())
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self.reached())
        self.keys.update({
            "Insert": self.insert, "Delete": self.delete, "R": self.ramp, "S": self.shape,
            "Enter": self.enter, "-": lambda: self.nudge(-1), "=": lambda: self.nudge(1),
            "PageUp": lambda: self.frame.speak(s.step_bar(-1)),
            "PageDown": lambda: self.frame.speak(s.step_bar(1)),
            "Space": lambda: self.frame.speak(s.play_stop()),
            "Ctrl+Z": lambda: self.do(s.undo), "Ctrl+Y": lambda: self.do(s.redo)})
        self.refresh()

    def target(self):
        return self.targets[self.what.GetSelection()][0]

    def points(self):
        lane = self.studio._track().lane(self.target())
        return lane["points"] if lane else []

    def refresh(self):
        s, points = self.studio, self.points()
        here = [i for i, p in enumerate(points) if abs(p[0] - s.cursor) < 1e-3]
        # Translators: a lane without automation points.
        self.list.fill([s.point_text(self.target(), p) for p in points]
                       or [_("No points. Press Insert to add one.")], here[0] if here else None)

    def reached(self):
        i, points = self.list.chosen(), self.points()
        if not self.list.busy and 0 <= i < len(points):
            self.studio.place_cursor(points[i][0])

    def do(self, action, *args, **kwargs):
        text = action(*args, **kwargs)
        self.refresh()
        self.frame.speak(text)

    def insert(self):
        value = self.ask_value(self.studio.automation_value(self.target(), self.studio.cursor)
                               if self.points() or not self.name else self.value)
        if value is not None:
            self.do(self.studio.add_point, self.target(), value,
                    name=self.name if self.target().startswith("fx:") else "")

    def delete(self):
        self.do(self.studio.delete_points, self.target())

    def is_db(self):
        return self.target() == "vol" or self.target().startswith("send:")

    def ask_value(self, now, question=None):
        """Decibels, or percent for everything else (pan from -100 to 100)."""
        if self.target() == "mute":
            # Translators: automation of mute has two values.
            i = self.frame.ask_choice(_("Mute"), [_("unmuted"), _("muted")], int(now >= 0.5), self)
            return i
        if self.is_db():
            # Translators: asks for a level.
            return self.frame.ask_number(question or _("Level in decibels"), round(now, 2), self)
        if question is None:
            # Translators: asks for a pan position.
            question = _("Pan, from minus 100 left to 100 right") if self.target() == "pan" else \
                _("Value in percent")
        value = self.frame.ask_number(question, round(now * 100, 2), self)
        return None if value is None else value / 100.0

    def enter(self):
        focus = wx.Window.FindFocus()
        if isinstance(focus, wx.Button):
            focus.ProcessWindowEvent(wx.CommandEvent(wx.wxEVT_BUTTON, focus.GetId()))
            return
        i, points = self.list.chosen(), self.points()
        if 0 <= i < len(points):
            value = self.ask_value(points[i][1])
            if value is not None:
                self.do(self.studio.change_point, self.target(), value=value)
        else:
            self.insert()

    def nudge(self, side):
        self.do(self.studio.change_point, self.target(),
                delta=side * (1.0 if self.is_db() else 0.01))

    def shape(self):
        i, points, shapes = self.list.chosen(), self.points(), self.studio.SHAPES
        if 0 <= i < len(points):
            following = shapes[(shapes.index(points[i][2]) + 1) % len(shapes)]
            self.do(self.studio.change_point, self.target(), shape=following)

    def ramp(self):
        s = self.studio
        if not s.time_selection:
            self.frame.speak(_("Select some time first."))
            return
        # Translators: the two ends of an automation ramp.
        first = self.ask_value(s.automation_value(self.target(), s.time_selection[0]),
                               _("Value at the start"))
        if first is None:
            return
        last = self.ask_value(first, _("Value at the end"))
        if last is not None:
            self.do(s.ramp, self.target(), first, last,
                    name=self.name if self.target().startswith("fx:") else "")


class MixerDialog(Dialog):
    """All tracks with their levels, and the settings of the one selected."""

    def __init__(self, parent):
        # Translators: title of the mixer window.
        Dialog.__init__(self, parent, _("Mixer"))
        # Translators: help for the mixer.
        self.help_text = _(
            "Choose a track in the list, then press Tab for its settings. In the list, Left and "
            "Right change the volume by one decibel, with Shift by a tenth; Control Left and "
            "Control Right pan. F5 mutes, F6 is solo, V says the level, Space plays or stops.")
        s, speak = self.studio, self.frame.speak
        # Translators: the list of tracks.
        self.list = self.labelled(_("&Tracks"), lambda: Rows(self, _("Tracks")), 1)
        # Translators: settings of a track in the mixer.
        enter = lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)    # noqa: E731
        self.vol = self.labelled(_("&Volume in decibels, Enter sets it"), enter)
        self.pan = self.labelled(_("&Pan, minus 100 to 100, Enter sets it"), enter)
        self.width = self.labelled(_("Stereo &width in percent, Enter sets it"), enter)
        self.out = self.labelled(_("Plays &through"), lambda: wx.Choice(self))
        self.input = self.labelled(_("&Records"), lambda: wx.Choice(self, choices=[
            _("the keyboard"), _("stereo input"), _("input 1"), _("input 2"),
            _("input 3"), _("input 4")]))
        self.sends = self.labelled(_("&Sends"), lambda: Rows(self, _("Sends")))
        row = self.row()
        self.button(_("&Add or change a send"), self.set_send, row)
        self.button(_("Re&move the send"), self.remove_send, row)
        self.close_button()
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self.chosen())
        self.vol.Bind(wx.EVT_TEXT_ENTER, _guard(lambda e: self.typed(self.vol, s.set_volume, 1)))
        self.pan.Bind(wx.EVT_TEXT_ENTER, _guard(lambda e: self.typed(self.pan, s.set_pan, 100.0)))
        self.width.Bind(wx.EVT_TEXT_ENTER, _guard(
            lambda e: self.typed(self.width, s.set_width, 100.0)))
        self.out.Bind(wx.EVT_CHOICE, _guard(lambda e: self.said(
            s.set_output(self.outs[self.out.GetSelection()].id))))
        self.input.Bind(wx.EVT_CHOICE, _guard(lambda e: self.set_input()))

        def key(action, *args):
            return lambda: self.said(action(*args))
        self.list_keys = {
            "Left": key(s.nudge_volume, -1.0), "Right": key(s.nudge_volume, 1.0),
            "Shift+Left": key(s.nudge_volume, -0.1), "Shift+Right": key(s.nudge_volume, 0.1),
            "Ctrl+Left": key(s.nudge_pan, -0.05), "Ctrl+Right": key(s.nudge_pan, 0.05),
            "V": key(s.peak_text), "Space": lambda: speak(s.play_stop())}
        self.keys.update({"F5": key(s.toggle_mute), "F6": key(s.toggle_solo),
                          "F7": key(s.toggle_arm), "Ctrl+Z": key(s.undo), "Ctrl+Y": key(s.redo)})
        self.refresh()

    def _on_key(self, event):
        action = self.list_keys.get(chord(event)) if self.list.HasFocus() else None
        if action is not None:
            action()
        else:
            Dialog._on_key(self, event)

    def refresh(self):
        s = self.studio
        tracks = s.project.all_tracks()
        self.list.fill([s.track_text(t) for t in tracks],
                       [t.id for t in tracks].index(s.track_id))
        self.show_track()

    def chosen(self):
        if not self.list.busy:
            tracks = self.studio.project.all_tracks()
            self.studio.select_track(tracks[self.list.chosen()].id)
            self.show_track()

    def show_track(self):
        s, t = self.studio, self.studio._track()
        self.vol.ChangeValue(number(t.vol))
        self.pan.ChangeValue(number(t.pan * 100, 1))
        self.width.ChangeValue(number(t.width * 100, 1))
        self.outs = s.destinations(t) if t.kind != "master" else []
        self.out.Set([o.name for o in self.outs])
        ids = [o.id for o in self.outs]
        self.out.Enable(bool(ids))
        if t.output in ids:
            self.out.SetSelection(ids.index(t.output))
        self.input.Enable(t.kind == "track")
        self.input.SetSelection(0 if t.input["kind"] == "midi"
                                else min(5, t.input.get("channel", 0) + 1))
        # Translators: a track without sends.
        self.sends.fill([s._send_text(x) for x in t.sends] or [_("no sends")], None)

    def said(self, text):
        self.refresh()
        if text:
            self.frame.speak(text)

    def typed(self, field, action, scale):
        value = self.frame.read_number(field.GetValue())
        if value is not None:
            self.said(action(value / scale))

    def set_input(self):
        i = self.input.GetSelection()
        self.said(self.studio.set_input("midi") if i == 0 else
                  self.studio.set_input("audio", i - 1))

    def set_send(self):
        s, t = self.studio, self.studio._track()
        where = [b for b in s.destinations(t) if b.kind == "bus"] if t.kind != "master" else []
        if not where:
            # Translators: refusal.
            self.frame.speak(_("Make a bus first, then tracks can send to it."))
            return
        now = {x["to"]: x for x in t.sends}
        i = self.sends.chosen()
        first = [b.id for b in where].index(t.sends[i]["to"]) if 0 <= i < len(t.sends) else 0
        have = now.get(where[first].id, {"level": -12.0, "pre": False, "sidechain": False})
        # Translators: title and fields of the window for a send.
        answer = Form(self, _("Send"), [
            ("to", _("To"), "choice", first, [b.name for b in where]),
            ("level", _("Level in decibels"), "text", number(have["level"]), None),
            ("pre", _("Before the track's own volume"), "check", have["pre"], None),
            ("side", _("Only as a side chain for the bus's compressor or gate"), "check",
             have.get("sidechain"), None)]).ask()
        level = self.frame.read_number(answer["level"]) if answer else None
        if level is not None:
            self.said(s.set_send(where[answer["to"]].id, level, answer["pre"], answer["side"]))

    def remove_send(self):
        t, i = self.studio._track(), self.sends.chosen()
        if 0 <= i < len(t.sends):
            self.said(self.studio.remove_send(t.sends[i]["to"]))


class MarkersDialog(Dialog):
    def __init__(self, parent):
        # Translators: title of the window with markers and regions.
        Dialog.__init__(self, parent, _("Markers and regions"))
        # Translators: help for the window with markers and regions.
        self.help_text = _("Enter goes there and closes the window. F2 renames a marker, Delete "
                           "removes it.")
        self.list = self.labelled(_("&Markers and regions"),
                                  lambda: Rows(self, _("Markers and regions")), 1)
        self.close_button()
        self.keys.update({"Enter": self.go, "Delete": self.delete, "F2": self.rename})
        self.refresh()

    def refresh(self):
        p, s = self.studio.project, self.studio
        self.rows = sorted([(m["pos"], "marker", m) for m in p.markers]
                           + [(r["start"], "region", r) for r in p.regions], key=lambda x: x[0])
        texts = []
        for at, kind, x in self.rows:
            text = "%s, %s" % (x["name"], s._where(at))
            if kind == "region":
                # Translators: a region in the list of markers, with its length.
                text = _("{text}, region of {length}").format(
                    text=text, length=beats_text(x["end"] - x["start"]))
            texts.append(text)
        self.list.fill(texts, None)

    def _row(self):
        i = self.list.chosen()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def go(self):
        row = self._row()
        if row:
            self.EndModal(wx.ID_OK)
            self.frame.speak_soon(self.studio.go_to(row[0]) if row[1] == "marker" else
                                  self.studio.select_region(row[2]["id"]))

    def delete(self):
        row = self._row()
        if row:
            s = self.studio
            self.frame.speak(s.delete_marker(row[2]["id"]) if row[1] == "marker"
                             else s.delete_region(row[2]["id"]))
            self.refresh()

    def rename(self):
        row = self._row()
        if row and row[1] == "marker":
            name = self.frame.ask_text(_("New name"), row[2]["name"], self)
            if name:
                self.frame.speak(self.studio.rename_marker(name, row[2]["id"]))
                self.refresh()


class TextDialog(Dialog):
    """Longer text to read line by line and copy."""

    def __init__(self, parent, title, text):
        Dialog.__init__(self, parent, title)
        self.text = self.add(wx.TextCtrl(self, value=text, size=(560, 320),
                                         style=wx.TE_MULTILINE | wx.TE_READONLY), 1)
        self.text.SetName(title)
        self.close_button()
        self.text.SetInsertionPoint(0)
        self.text.SetFocus()


class CommandDialog(Dialog):
    """Search every command by any word of its name or explanation."""

    def __init__(self, parent):
        # Translators: title of the command search.
        Dialog.__init__(self, parent, _("Find a command"))
        # Translators: help for the command search.
        self.help_text = _("Type a word, go down the list, and press Enter to run the command.")
        self.words = self.labelled(_("&Search"), lambda: wx.TextCtrl(self))
        # Translators: the list of commands.
        self.list = self.labelled(_("&Commands"), lambda: Rows(self, _("Commands")), 1)
        self.close_button()
        self.words.Bind(wx.EVT_TEXT, lambda e: self.refresh())
        self.keys["Enter"] = self.run
        self.keys["Down"] = self.down
        self.chosen = None
        self.refresh()

    def _on_key(self, event):
        # Enter runs from the search field too.
        key = chord(event)
        if key == "Enter" and not isinstance(wx.Window.FindFocus(), wx.Button):
            self.run()
        elif key == "Down" and self.words.HasFocus():
            self.down()
        else:
            event.Skip() if key != "F1" else Dialog._on_key(self, event)

    def refresh(self):
        words = self.words.GetValue().lower().split()
        self.found = [c for c in self.frame.commands
                      if all(w in (c.name + " " + c.help).lower() for w in words)]
        self.list.fill(["%s. %s" % (c.label(), c.help) for c in self.found], 0)

    def down(self):
        self.list.SetFocus()

    def run(self):
        i = self.list.chosen()
        if 0 <= i < len(self.found):
            self.chosen = self.found[i]
            self.EndModal(wx.ID_OK)
        else:
            self.frame.speak(_("Nothing found"))


# ---------------------------------------------------------------------------
# The window itself
# ---------------------------------------------------------------------------

class StudioFrame(wx.Frame):

    def __init__(self, speak, config_dir, link=None):
        # Translators: title of the studio window.
        wx.Frame.__init__(self, None, title=_("Maqamusic studio"), size=(860, 560))
        self._speak = speak
        self._timers = []
        self.config_dir = config_dir
        self._begun, self._waiting = False, []
        self.studio = actions.Studio(
            link or lib("enginelink").get_link(), config_dir, say=self.speak, post=self.post,
            after=self.after, changed=self.refresh_soon)
        self.studio.changed_hooks = [self.refresh]
        self.studio.announce_markers = self.studio.settings.get("announce_markers", False)
        self.commands = commands.table()
        self.keys = {_normal(c.key): c for c in self.commands if c.key}
        self.key_help = False
        self.playing_keys = False
        self._down = {}                 # musical keys held: key -> voice
        self._where = (0.0, "")
        self._refreshing = False
        self._build_menus()
        self._build_body()
        self.Bind(wx.EVT_CHAR_HOOK, _guard(self._on_key))
        self.Bind(wx.EVT_CLOSE, _guard(self._on_close))
        self.Bind(wx.EVT_ACTIVATE, self._on_activate)
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, _guard(self._on_timer), self.timer)
        self.timer.Start(100)
        self._next_autosave = time.monotonic() + 60
        self.refresh()
        self.tracks.SetFocus()

    # ---- speech and time ----
    def speak(self, text):
        if text:
            self._speak(text)
            if self:
                self.SetStatusText(text)

    def speak_soon(self, text):
        """After a dialog closed: a screen reader first announces the window
        that comes back, and would cut the sentence off."""
        if text:
            self.after(0.2, lambda: self.speak(text))

    def post(self, fn):
        def run():
            if self:
                _guard(fn)()
        try:
            wx.CallAfter(run)
        except Exception:
            pass                        # wx is shutting down

    def after(self, seconds, fn):
        def run():
            self._timers = [t for t in self._timers if t.IsRunning()]
            if self:
                _guard(fn)()
        self._timers.append(wx.CallLater(max(1, int(seconds * 1000)), run))

    def _on_timer(self, event):
        s = self.studio
        if s.transport in ("playing", "recording"):
            s.poll_meters()
            s.tick()
        now = time.monotonic()
        if now > self._next_autosave:
            self._next_autosave = now + 60
            s.autosave()

    # ---- building ----
    def _build_menus(self):
        names, bar, menus = commands.menu_names(), wx.MenuBar(), {}
        for c in self.commands:
            if c.menu not in menus:
                menus[c.menu] = wx.Menu()
                bar.Append(menus[c.menu], names[c.menu])
            item = menus[c.menu].Append(wx.ID_ANY, c.label().replace("&", "&&"), c.help)
            self.Bind(wx.EVT_MENU, _guard(lambda event, c=c: self.run(c)), item)
        self.SetMenuBar(bar)
        self.CreateStatusBar()

    def _build_body(self):
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        # Translators: the list of tracks in the studio window.
        sizer.Add(wx.StaticText(panel, label=_("Tracks")), 0, wx.ALL, 4)
        self.tracks = Rows(panel, _("Tracks"))
        sizer.Add(self.tracks, 1, wx.EXPAND | wx.ALL, 4)
        # Translators: the list of the items of a track in the studio window.
        sizer.Add(wx.StaticText(panel, label=_("Items of the track")), 0, wx.ALL, 4)
        self.items = Rows(panel, _("Items of the track"))
        sizer.Add(self.items, 1, wx.EXPAND | wx.ALL, 4)
        panel.SetSizer(sizer)
        self.tracks.Bind(wx.EVT_LIST_ITEM_SELECTED, _guard(lambda e: self._track_chosen()))
        self.items.Bind(wx.EVT_LIST_ITEM_SELECTED, _guard(lambda e: self._item_chosen()))
        for control in (self.tracks, self.items):
            control.Bind(wx.EVT_KEY_DOWN, _guard(self._note_down))
            control.Bind(wx.EVT_KEY_UP, _guard(self._note_up))
            control.Bind(wx.EVT_KILL_FOCUS, _guard(self._release_all))

    def refresh_soon(self):
        """After a change; several in a row redraw once."""
        if not self._refreshing:
            self._refreshing = True
            wx.CallAfter(self._refresh_now)

    def _refresh_now(self):
        self._refreshing = False
        if self:
            for hook in list(self.studio.changed_hooks):
                _guard(hook)()

    def refresh(self):
        s = self.studio
        tracks = s.project.all_tracks()
        ids = [t.id for t in tracks]
        self.tracks.fill([s.track_text(t) for t in tracks],
                         ids.index(s.track_id) if s.track_id in ids else 0)
        t = s.project.track(s.track_id)
        clips = t.clips if t else []
        chosen = [c.id for c in clips].index(s.item_id) if s.item_id in [
            c.id for c in clips] else None
        # Translators: a track without items.
        self.items.fill([s.item_text(c) for c in clips] or [_("no items")], chosen)
        # Translators: the window title with the project's name.
        title = _("{name} - Maqamusic studio").format(name=s.project_name())
        if self.GetTitle() != title:
            self.SetTitle(title)

    def _track_chosen(self):
        i, tracks = self.tracks.chosen(), self.studio.project.all_tracks()
        if not self.tracks.busy and 0 <= i < len(tracks) and tracks[i].id != self.studio.track_id:
            self.studio.select_track(tracks[i].id)
            self.refresh()

    def _item_chosen(self):
        i, t = self.items.chosen(), self.studio.project.track(self.studio.track_id)
        if not self.items.busy and t and 0 <= i < len(t.clips):
            s, c = self.studio, t.clips[i]
            s.item_id, s.selected = c.id, {c.id}
            s.place_cursor(c.pos)

    # ---- keys and commands ----
    def _on_key(self, event):
        key = chord(event)
        if self.playing_keys and key in _NOTE_KEYS and not self.key_help:
            event.Skip()                # to _note_down
            return
        c = self.keys.get(key)
        if c is None:
            if self.key_help and key and key_name(event) not in ("Up", "Down", "Tab"):
                # Translators: a key without a function, while keys are described.
                self.speak(_("No command"))
                return
            event.Skip()
            return
        if self.key_help and c.method != "toggle_key_help":
            self.speak("%s. %s" % (c.name, c.help))
            return
        self.run(c)

    def run(self, c):
        target = self if c.target == "window" else self.studio
        text = getattr(target, c.method)(*c.args)
        if not self:
            return                      # the command closed the window
        self.refresh()
        if isinstance(text, str) and text:
            self.speak(text)

    def toggle_key_help(self):
        self.key_help = not self.key_help
        # Translators: every key now says what it does, or works again.
        return _("Keys are described. Press F12 again to use them.") if self.key_help else \
            _("Keys work again.")

    # ---- the musical keyboard ----
    def toggle_keys(self):
        self.playing_keys = not self.playing_keys
        self._release_all()
        if not self.playing_keys:
            # Translators: letters are commands again.
            return _("Commands")
        # Translators: letters are musical keys now.
        return _("Keyboard plays {maqam}. Press F9 for commands.").format(
            maqam=self.studio.maqam_text())

    def _note_down(self, event):
        key = chord(event)
        if not self.playing_keys or key not in _NOTE_KEYS:
            event.Skip()
            return
        if key in self._down:
            return                      # the key repeats while held
        s = self.studio
        row, column = _NOTE_KEYS[key]
        name, tonic = s.project.maqam_at(s.play_position())
        degrees = s.project.degrees(name)
        up, step = divmod(column, len(degrees))
        n = model.Note(0, 1, 60)
        n.set_pitch(tonic + (row - 1 + up) * 1200.0 + degrees[step])
        voice = s.link.note_on(n.key, n.cents, 0.8)
        self._down[key] = voice
        if not voice:
            self.speak(_("The audio engine is not running.") if not s.link.ready else
                       # Translators: refusal.
                       _("Choose a track with an instrument first."))

    def _note_up(self, event):
        voice = self._down.pop(key_name(event), None)
        if voice:
            self.studio.link.note_off(voice)
        elif voice is None:
            event.Skip()

    def _release_all(self, event=None):
        for voice in self._down.values():
            if voice:
                self.studio.link.note_off(voice)
        self._down = {}
        if event is not None:
            event.Skip()

    def _on_activate(self, event):
        if not event.GetActive():
            self._release_all()
        event.Skip()

    # ---- asking ----
    def ask_text(self, question, value="", parent=None):
        d = wx.TextEntryDialog(parent or self, question, self.GetTitle(), value)
        try:
            return d.GetValue().strip() if d.ShowModal() == wx.ID_OK else None
        finally:
            d.Destroy()

    def read_number(self, text):
        """A typed number; Arabic digits and a decimal comma are fine too."""
        try:
            clean = text.strip().replace("\u066b", ".").replace(",", ".")
            return float("".join(str(int(c)) if c.isdigit() else c for c in clean))
        except ValueError:
            # Translators: refusal.
            self.speak_soon(_("That is not a number."))
            return None

    def read_place(self, text):
        """"3" or "3 2.5" -> beat."""
        parts = [self.read_number(x) for x in text.split()]
        if not parts or None in parts:
            return None
        p = self.studio.project
        start = p.bar_start(int(parts[0]))
        _s, _b, _num, den = p.meter_at(start)
        return start + (parts[1] - 1 if len(parts) > 1 else 0) * 4.0 / den

    def ask_number(self, question, value, parent=None):
        text = self.ask_text(question, number(value, 3), parent)
        return None if text is None else self.read_number(text)

    def ask_choice(self, title, choices, selected=0, parent=None):
        if not choices:
            # Translators: spoken when a list would be empty.
            self.speak(_("There is nothing to choose from."))
            return None
        d = wx.SingleChoiceDialog(parent or self, title, title, choices)
        d.SetSelection(selected)
        try:
            return d.GetSelection() if d.ShowModal() == wx.ID_OK else None
        finally:
            d.Destroy()

    def ask_yes(self, question, buttons=wx.YES_NO):
        d = wx.MessageDialog(self, question, self.GetTitle(), buttons | wx.ICON_QUESTION)
        try:
            return d.ShowModal()
        finally:
            d.Destroy()

    def ask_file(self, title, wildcard, save=False, name=""):
        style = wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT if save else wx.FD_OPEN | wx.FD_FILE_MUST_EXIST
        folder = self.studio.settings.get("folder", "")
        d = wx.FileDialog(self, title, folder if os.path.isdir(folder) else "", name, wildcard,
                          style)
        try:
            if d.ShowModal() != wx.ID_OK:
                return None
            path = d.GetPath()
            self.studio.settings["folder"] = os.path.dirname(path)
            if save and not os.path.splitext(path)[1]:
                # The ending chosen in the list of kinds.
                path += wildcard.split("|")[1::2][d.GetFilterIndex()].split(";")[0].lstrip("*")
            return path
        finally:
            d.Destroy()

    def ask_maqam(self, parent=None):
        maqamat = lib("maqamat")
        say = lib("saynames").say
        names = [m["n"] for m in maqamat.MAQAMS]
        now = self.studio.project.maqam_at(self.studio.cursor)[0]
        # Translators: title of the list of maqams.
        i = self.ask_choice(_("Maqam"), [say(n) for n in names],
                            names.index(now) if now in names else 0, parent)
        return None if i is None else names[i]

    # ---- file commands ----
    def _project_wildcard(self):
        # Translators: a kind of file.
        return _("Maqamusic project") + "|*" + projectfile.EXTENSION

    def _leave_project(self, then):
        """Ask about unsaved work, then go on; `then` may run later."""
        if not self.studio.dirty:
            then()
            return
        # Translators: asked before a changed project is closed.
        answer = self.ask_yes(_("Do you want to save the changes to {name}?").format(
            name=self.studio.project_name()), wx.YES_NO | wx.CANCEL)
        if answer == wx.ID_YES:
            self.save(lambda ok: ok and then())
        elif answer == wx.ID_NO:
            then()

    def new_project(self):
        ready = templates.ready_made()
        own = self.studio.templates.names("projects")
        # Translators: a project with nothing in it.
        choices = [_("Empty project")] + [text for _k, text, _m in ready] + own
        # Translators: title of the list of templates.
        i = self.ask_choice(_("New project"), choices)
        if i is None:
            return
        template = None if i == 0 else ("ready", ready[i - 1][0]) if i <= len(ready) else (
            "own", own[i - 1 - len(ready)])

        def go():
            text = self.studio.new_project(template)
            self.refresh()
            self.speak_soon(text)
        self._leave_project(go)

    def open_project(self):
        def go():
            path = self.ask_file(_("Open project"), self._project_wildcard())
            if path:
                self.studio.open_project(path, lambda ok: self.refresh())
        self._leave_project(go)

    def save(self, done=None):
        if self.studio.path:
            return self.studio.save_project(done=done)
        return self.save_as(done)

    def save_as(self, done=None):
        path = self.ask_file(_("Save as"), self._project_wildcard(), True,
                             self.studio.project.name)
        if path:
            self.studio.save_project(path, done)
        return ""

    def import_file(self):
        kinds = ";".join("*" + x for x in imports.SCORES + imports.AUDIO)
        # Translators: a kind of file.
        path = self.ask_file(_("Import"), _("Music and sound") + "|" + kinds)
        return self.studio.import_file(path, lambda ok: self.refresh()) if path else ""

    def import_recording(self):
        folder = os.path.join(self.config_dir, "recordings")
        try:
            names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
        except OSError:
            names = []
        # Translators: title of the list of recordings made with the keyboard.
        i = self.ask_choice(_("Keyboard recordings"), [os.path.splitext(n)[0] for n in names])
        return "" if i is None else self.studio.import_file(
            os.path.join(folder, names[i]), lambda ok: self.refresh())

    def export_notes(self):
        # Translators: kinds of files for notes.
        kinds = [(_("MIDI file"), "*.mid"), (_("Maqamusic text"), "*.mqm"),
                 (_("MusicXML"), "*.musicxml"), (_("ABC notation"), "*.abc")]
        path = self.ask_file(_("Export notes"), "|".join("%s|%s" % k for k in kinds), True,
                             self.studio.project_name())
        return self.studio.export_notes(path) if path else ""

    def render(self):
        formats = ["wav24", "wav16", "wav32f", "flac"]
        goals = [None, "peak", -14.0, -16.0, -23.0]
        # Translators: title and fields of the window for making sound files.
        answer = Form(self, _("Render to sound"), [
            ("what", _("What"), "choice", 0, [
                _("the whole project"), _("the time selection"), _("every region by itself")]),
            ("format", _("Format"), "choice", 0, [
                _("WAV, 24 bit"), _("WAV, 16 bit"), _("WAV, 32 bit float"), _("FLAC")]),
            ("goal", _("Loudness"), "choice", 0, [
                _("as it is"), _("highest peak at full level"),
                _("minus 14 LUFS, for streaming"), _("minus 16 LUFS, for podcasts and phones"),
                _("minus 23 LUFS, for broadcasting")]),
            ("stems", _("Also one file for each track"), "check", False, None)]).ask()
        if answer is None:
            return
        fmt = formats[answer["format"]]
        extension = ".flac" if fmt == "flac" else ".wav"
        # Translators: a kind of file.
        path = self.ask_file(_("Render to sound"), _("Sound file") + "|*" + extension, True,
                             self.studio.project_name())
        if not path:
            return
        spoken = [0]

        def progress(x):
            quarter = int(x * 4)
            if quarter > spoken[0] and quarter < 4:
                spoken[0] = quarter
                self.speak(_("{percent} percent").format(percent=quarter * 25))
        text = self.studio.render(path, ("project", "selection", "regions")[answer["what"]], fmt,
                                  answer["stems"], goals[answer["goal"]], progress=progress)
        self.speak_soon(text)

    def _name_then(self, question, action, value=""):
        name = self.ask_text(question, value)
        if name:
            self.speak_soon(action(name))

    def save_template(self):
        # Translators: asks for a name.
        self._name_then(_("Name of the template"), self.studio.save_as_template)

    def save_track_template(self):
        self._name_then(_("Name of the template"), self.studio.save_track_template)

    # ---- edit and track commands ----
    def paste(self):
        board = self.studio.clipboard
        return self.studio.paste_fx() if board and board["kind"] == "fx" else \
            self.studio.paste_items()

    def _choose_instrument(self):
        """(desc, preset) or None. The everyday instruments come first."""
        ready = [("pluck", "Oud", _("Oud")), ("pluck", "Qanun", _("Qanun")),
                 # Translators: an instrument.
                 ("pluck", "Buzuq", _("Buzuq")), ("analog", "Ney", _("Ney")),
                 ("analog", "Violin", _("Violin")), ("percussion", "Darbuka", _("Darbuka")),
                 ("percussion", "Riqq", _("Riqq")),
                 # Translators: an instrument.
                 ("percussion", "Drum kit", _("Drum kit"))]
        # Translators: entries of the list of instruments.
        i = self.ask_choice(_("Instrument"), [x[2] for x in ready] + [
            _("One of the General MIDI instruments"), _("Another plug-in")])
        if i is None:
            return None
        if i < len(ready):
            return plugins.builtin(ready[i][0]), ready[i][1]
        if i == len(ready):
            names = lib("mqm").GM_NAMES
            k = self.ask_choice(_("Instrument"), [lib("saynames").say(n) for n in names])
            return None if k is None else (plugins.soundfont(), names[k])
        desc = PluginBrowser(self, "instrument").ask()
        return (desc, "") if desc else None

    def new_track(self):
        chosen = self._choose_instrument()
        if chosen:
            desc, preset = chosen
            if desc["format"] != "builtin":
                self.studio.catalogue.used(desc)
            self.speak_soon(self.studio.add_track(desc=desc, preset=preset))

    def new_bus(self):
        # Translators: asks for a name.
        self._name_then(_("Name of the bus"), self.studio.add_bus, _("Bus"))

    def make_folder(self):
        # Translators: asks for a name.
        self._name_then(_("Name of the folder"), self.studio.make_folder, _("Folder"))

    def track_from_template(self):
        names = self.studio.templates.names("tracks")
        i = self.ask_choice(_("New track from template"), names)
        if i is not None:
            self.speak_soon(self.studio.add_track_from_template(names[i]))

    def rename_track(self):
        self._name_then(_("New name"), self.studio.rename_track, self.studio._track().name)

    def rename_item(self):
        c = self.studio.current_item()
        self._name_then(_("New name"), self.studio.rename_item, c.name if c else "")

    def describe_track(self):
        return self.studio.track_text(full=True)

    def mixer(self):
        MixerDialog(self).show()

    # ---- item commands ----
    def notes(self):
        text = self.studio.open_notes()
        c = self.studio.current_item()
        if c is None or c.kind != "midi":
            return text
        NotesDialog(self).show()
        return ""

    def repeat_items(self):
        # Translators: asks for a number.
        n = self.ask_number(_("How many copies"), 3)
        if n:
            self.speak_soon(self.studio.duplicate_items(max(1, min(200, int(n)))))

    def nudge_items(self, side):
        return self.studio.move_items(side * self.studio.project.grid)

    def item_length(self):
        c = self.studio.current_item()
        n = self.ask_number(_("Length in beats"), c.len if c else 4)
        if n:
            self.speak_soon(self.studio.set_item_length(n))

    def transpose_items(self):
        # Translators: asks for an interval.
        n = self.ask_number(_("Semitones, for example minus 2, or 0.5 for a quarter tone"), 0)
        if n:
            self.speak_soon(self.studio.transpose_items(n))

    def item_rate(self):
        c = self.studio.current_item()
        n = self.ask_number(_("Speed in percent"), c.take.rate * 100 if c else 100)
        if n:
            self.speak_soon(self.studio.set_rate(n / 100.0))

    def item_stretch(self):
        c = self.studio.current_item()
        n = self.ask_number(
            # Translators: asks for a length; 100 is as recorded.
            _("Length in percent of the recording, 25 to 400"),
            c.take.stretch * 100 if c else 100)
        if n:
            self.speak_soon(self.studio.set_stretch(n / 100.0))

    def item_pitch(self):
        c = self.studio.current_item()
        n = self.ask_number(_("Semitones, for example minus 2, or 0.5 for a quarter tone"),
                            c.take.pitch / 100.0 if c else 0)
        if n is not None:
            self.speak_soon(self.studio.set_item_pitch(n))

    # ---- time commands ----
    def go_to_bar(self):
        # Translators: asks for a place, like "5" or "5 3".
        text = self.ask_text(_("Bar, or bar and beat"), str(
            self.studio.project.bar_beat(self.studio.cursor)[0]))
        beat = self.read_place(text) if text else None
        if beat is not None:
            self.speak_soon(self.studio.go_to(beat))

    def name_marker(self):
        m = self.studio.marker_here()
        # Translators: asks for a name.
        name = self.ask_text(_("Name of the marker"), m["name"] if m else "")
        if name:
            self.speak_soon(self.studio.rename_marker(name) if m else self.studio.add_marker(name))

    def markers(self):
        MarkersDialog(self).show()

    def add_region(self):
        if not self.studio.time_selection:
            return _("Select some time first.")
        # Translators: asks for a name.
        self._name_then(_("Name of the region"), self.studio.add_region)

    def _here_or_change(self, title, fields):
        """A form with a last field: for the project so far, or from here on."""
        if self.studio.cursor > 0:
            # Translators: a tempo or maqam begins at the cursor.
            fields = fields + [("change", _("Only from the cursor on"), "check", False, None)]
        return Form(self, title, fields).ask()

    def tempo(self):
        answer = self._here_or_change(_("Tempo"), [
            # Translators: asks for the tempo.
            ("bpm", _("Beats per minute"), "text",
             number(self.studio.project.bpm_at(self.studio.cursor), 3), None)])
        bpm = self.read_number(answer["bpm"]) if answer else None
        if bpm is not None:
            self.speak_soon(self.studio.set_tempo(bpm, answer.get("change", False)))

    def meter(self):
        _s, _b, num, den = self.studio.project.meter_at(self.studio.cursor)
        # Translators: asks for a time signature.
        text = self.ask_text(_("Metre from this bar on, like 10 8"), "%d %d" % (num, den))
        parts = [self.read_number(x) for x in text.replace("/", " ").split()] if text else []
        if parts and None not in parts:
            self.speak_soon(self.studio.set_meter(*parts) if len(parts) == 2 else
                            _("That is not a time signature."))

    def insert_time(self):
        if self.studio.time_selection:
            return self.studio.insert_time()
        # Translators: asks for a length.
        n = self.ask_number(_("How many beats"),
                            self.studio.project.bar_length(self.studio.cursor))
        if n and n > 0:
            self.speak_soon(self.studio.insert_time(n))

    def where(self):
        now = time.monotonic()
        text = self.studio.where_text()
        again = now - self._where[0] < 1.0
        self._where = (0.0 if again else now, text)
        if again:
            full = self.studio.where_text(full=True).replace(", ", "\n")
            # Translators: title of the window that tells everything.
            TextDialog(self, _("Where am I"), full).show()
            return ""
        return text

    # ---- play commands ----
    def metronome(self):
        n = self.ask_number(_("Level in decibels"), self.studio.project.metronome["volume"])
        if n is not None:
            self.speak_soon(self.studio.set_metronome(volume=n))

    # ---- plug-in commands ----
    def chain(self):
        ChainDialog(self, self.studio._track().id).show()

    def master_chain(self):
        back = self.studio.track_id
        ChainDialog(self, model.MASTER).show()
        self.studio.select_track(back)

    def _first_fx(self, dialog):
        t = self.studio._track()
        f = t.instrument or (t.fx[0] if t.fx else None)
        if f is None:
            return _("There are no plug-ins on {name}.").format(name=t.name)
        if f.id not in self.studio.sync.info:
            return _("{name} is not running.").format(name=f.name)
        dialog(self, f.id).show()
        return ""

    def instrument_params(self):
        return self._first_fx(ParamDialog)

    def instrument_presets(self):
        return self._first_fx(PresetDialog)

    def scan(self):
        spoken = [time.monotonic()]

        def progress(done, total, path):
            # A word every few seconds shows that it is alive.
            if time.monotonic() - spoken[0] > 4:
                spoken[0] = time.monotonic()
                # Translators: progress of the search for plug-ins.
                self.speak(_("{done} of {total}, {name}").format(
                    done=done, total=total, name=os.path.basename(path.replace("\\", "/"))))
        return self.studio.scan_plugins(progress=progress)

    def plugin_folders(self):
        cat = self.studio.catalogue
        # Translators: entries of the list of plug-in folders.
        i = self.ask_choice(_("Folders to search"), [_("Add a folder")] + [
            _("Remove {folder}").format(folder=p) for p in cat.paths])
        if i is None:
            return
        if i == 0:
            d = wx.DirDialog(self, _("Add a folder"))
            if d.ShowModal() == wx.ID_OK and d.GetPath() not in cat.paths:
                cat.paths.append(d.GetPath())
            d.Destroy()
        else:
            del cat.paths[i - 1]
        cat.save()

    # ---- automation, maqam ----
    def automation(self):
        AutomationDialog(self).show()

    def maqam(self):
        maqamat, s = lib("maqamat"), self.studio
        say = lib("saynames").say
        names = [m["n"] for m in maqamat.MAQAMS]
        name, tonic = s.project.maqam_at(s.cursor)
        # A quarter tone apart, two octaves around the usual tonics.
        tonics = [4800.0 + 50 * i for i in range(49)]
        # Translators: the tonic a maqam usually has.
        answer = self._here_or_change(_("Maqam"), [
            ("maqam", _("Maqam"), "choice", names.index(name), [say(n) for n in names]),
            # Translators: the first degree of the maqam.
            ("tonic", _("Tonic"), "choice", 0, [_("the usual one")] + [
                model.pitch_name(t) for t in tonics])])
        if answer:
            chosen = answer["tonic"]
            if chosen == 0 and names[answer["maqam"]] == name:
                pitch = tonic
            else:
                pitch = None if chosen == 0 else tonics[chosen - 1]
            self.speak_soon(s.set_maqam(names[answer["maqam"]], pitch,
                                        answer.get("change", False)))

    def intonation(self):
        found = self.studio.intonations()
        i = self.ask_choice(_("Intonation"), [name for _k, name in found],
                            [k for k, _n in found].index(self.studio.project.intonation))
        if i is not None:
            self.speak_soon(self.studio.set_intonation(found[i][0]))

    def iqaa(self):
        iqaat = lib("iqaat").IQAAT
        say = lib("saynames").say
        # Translators: title and fields of the window that makes a rhythm.
        answer = Form(self, _("Add rhythm"), [
            ("iqaa", _("Rhythm"), "choice", 0, [say(x["n"]) for x in iqaat]),
            ("Darbuka", _("Darbuka"), "check", True, None),
            ("Riqq", _("Riqq"), "check", True, None),
            # Translators: a large frame drum.
            ("Daff", _("Daff"), "check", False, None),
            ("fills", _("Fills"), "choice", 1, [
                _("none"), _("every 4 cycles"), _("every 8 cycles")])]).ask()
        if answer:
            layers = [x for x in ("Darbuka", "Riqq", "Daff") if answer[x]]
            if layers:
                self.speak_soon(self.studio.add_iqaa(
                    iqaat[answer["iqaa"]]["n"], layers, (0, 4, 8)[answer["fills"]]))

    def double(self):
        chosen = self._choose_instrument()
        if chosen:
            self.speak_soon(self.studio.double_melody(*chosen))

    def concert_pitch(self):
        # Translators: asks for the frequency of the note A.
        n = self.ask_number(_("Frequency of A in hertz"), self.studio.project.a4)
        if n:
            self.speak_soon(self.studio.set_a4(n))

    # ---- options ----
    def device(self):
        self.studio.devices(self._choose_device)

    def _choose_device(self, types):
        if not types:
            return
        now = self.studio.settings.get("device", {})
        # Translators: let the system decide.
        rows, outputs = [_("automatic")], [{}]
        inputs = [{}]
        in_rows = [_("automatic")]
        for t in types:
            for o in t.get("outputs", ()):
                rows.append("%s, %s" % (o["name"], t["type"]))
                outputs.append({"type": t["type"], "output": o["id"]})
            for i in t.get("inputs", ()):
                in_rows.append("%s, %s" % (i["name"], t["type"]))
                inputs.append({"type": t["type"], "input": i["id"]})
        out = [i for i, o in enumerate(outputs) if o and o["output"] == now.get("output")
               and o["type"] == now.get("type")]
        into = [i for i, o in enumerate(inputs) if o and o["input"] == now.get("input")]
        blocks, rates = [0, 64, 128, 256, 512, 1024], [0, 44100, 48000, 96000]
        # Translators: title and fields of the window for the sound device.
        answer = Form(self, _("Sound device"), [
            ("output", _("Output"), "choice", out[0] if out else 0, rows),
            ("input", _("Input"), "choice", into[0] if into else 0, in_rows),
            ("rate", _("Samples per second"), "choice",
             rates.index(now.get("rate", 0)) if now.get("rate", 0) in rates else 0,
             [_("automatic")] + [str(r) for r in rates[1:]]),
            ("block", _("Samples per block; fewer mean less delay but more risk of dropouts"),
             "choice", blocks.index(now.get("block", 0)) if now.get("block", 0) in blocks else 0,
             [_("automatic")] + [str(b) for b in blocks[1:]]),
            ("exclusive", _("Try exclusive mode, which silences your screen reader"), "check",
             False, None)]).ask()
        if answer is None:
            return
        choice = dict(outputs[answer["output"]])
        source = inputs[answer["input"]]
        if source and source["type"] == choice.get("type", source["type"]):
            choice.update(source)
        choice["rate"], choice["block"] = rates[answer["rate"]] or None, \
            blocks[answer["block"]] or None
        agreed = False
        if answer["exclusive"]:
            agreed = self.ask_yes(self.studio.exclusive_warning(),
                                  wx.YES_NO | wx.NO_DEFAULT) == wx.ID_YES
            choice["exclusive"] = agreed
        self.studio.set_device(choice, exclusive_confirmed=agreed)

    def restart_engine(self):
        if self.studio.link.ready:
            # Translators: the audio program needs no restart.
            return _("The audio engine is running.")
        self.studio.start()
        # Translators: the audio program is being started.
        return _("Starting the audio engine")

    def toggle_preview(self):
        self.studio.preview = not self.studio.preview
        # Translators: notes are heard while editing, or not.
        return _("Notes are heard while editing") if self.studio.preview else \
            _("Notes are silent while editing")

    def toggle_marker_speech(self):
        on = self.studio.announce_markers = not self.studio.announce_markers
        self.studio.settings["announce_markers"] = on
        # Translators: marker names are spoken while playing, or not.
        return _("Markers are spoken while playing") if on else \
            _("Markers are not spoken while playing")

    # ---- help ----
    def help(self):
        where = _("Items of the track") if self.items.HasFocus() else _("Tracks")
        keys = {c.method: c.key_text() for c in reversed(self.commands)}
        # Translators: help in the studio window; the braces hold key names.
        return _("{where}. Up and Down go through the list, Tab goes to the other list. "
                 "{new} adds a track, {rec} records, {play} plays or stops. Left and Right move "
                 "the cursor by the grid. {notes} opens the notes of an item, {fx} the plug-ins. "
                 "{find} searches all commands, {keys} lets every key explain itself.").format(
                     where=where, new=keys["new_track"], rec=keys["record"],
                     play=keys["play_stop"], notes=keys["notes"], fx=keys["chain"],
                     find=keys["find_command"], keys=keys["toggle_key_help"])

    def find_command(self):
        d = CommandDialog(self)
        d.Fit()
        d.ShowModal()
        c = d.chosen
        d.Destroy()
        if c is not None:
            wx.CallAfter(_guard(self.run), c)

    def key_list(self):
        names, text, menu = commands.menu_names(), [], None
        for c in self.commands:
            if c.menu != menu:
                menu = c.menu
                text.append("\n%s" % names[menu].replace("&", ""))
            text.append("%s: %s. %s" % (c.key_text() or _("no key"), c.name, c.help))
        # Translators: title of the list of all commands.
        TextDialog(self, _("All commands and keys"), "\n".join(text).strip()).show()

    # ---- beginning and end ----
    def begin(self):
        self.studio.start(lambda ok: self.refresh())
        left = self.studio.abandoned()
        if left:
            path, name, original, _when = left[0]
            # Translators: asked when the last session ended badly.
            if self.ask_yes(_("The studio did not close properly last time. Do you want to "
                              "recover {name}?").format(
                                  name=name or _("untitled project"))) == wx.ID_YES:
                self.studio.recover(path, original)
            else:
                projectfile.Autosave.remove(path)
        self._begun = True
        waiting, self._waiting = self._waiting, []
        for fn in waiting:
            _guard(fn)()

    def when_begun(self, fn):
        """Run fn once the window has asked whatever it asks at the start."""
        if self._begun:
            fn()
        else:
            self._waiting.append(fn)

    def add_sampled(self, name, path):
        """A new track that plays an SFZ instrument."""
        self.studio.add_track(name, dict(plugins.builtin("sampler"), path=path))
        self.refresh()

    def add_score(self, score, name):
        """Tracks from a Score made elsewhere in the add-on."""
        self.studio._import_score(score, name)
        self.refresh()

    def _on_close(self, event):
        if event.CanVeto():
            event.Veto()
            self._leave_project(self.finish)
        else:
            self.finish(keep=True)

    def finish(self, keep=False):
        """keep: unsaved work stays as a recovery copy, nobody was asked."""
        global _frame
        if not self:
            return
        self.timer.Stop()
        self._release_all()
        self.studio.close(keep=keep)
        for t in self._timers:
            t.Stop()
        if _frame is self:
            _frame = None
        if _nvda_gui is not None and hasattr(_nvda_gui, "mainFrame"):
            try:
                _nvda_gui.mainFrame.postPopup()
            except Exception:
                pass
        self.Destroy()


def choose_overlay(obj, classes):
    """For chooseNVDAObjectOverlayClasses of the global plug-in: a row of ours
    that changes under the focus updates the braille display and says nothing,
    because the action that changed it has spoken."""
    handle = getattr(obj, "windowHandle", None)
    if not handle or not any(r and r.GetHandle() == handle for r in list(Rows.alive)):
        return
    try:
        classes.insert(0, _quiet_row())
    except ImportError:
        pass


_quiet = None


def _quiet_row():
    global _quiet
    if _quiet is None:
        import braille
        from NVDAObjects import NVDAObject

        class QuietRow(NVDAObject):
            def event_nameChange(self):
                braille.handler.handleUpdate(self)
        _quiet = QuietRow
    return _quiet


def open_studio(speak, config_dir, play_state=None, link=None):
    """Open the studio, or bring it to the front if it is open already."""
    global _frame
    if _frame:
        if _frame.IsIconized():
            _frame.Restore()
        _frame.Raise()
        return _frame
    if _nvda_gui is not None and hasattr(_nvda_gui, "mainFrame"):
        try:
            _nvda_gui.mainFrame.prePopup()
        except Exception:
            pass
    _frame = StudioFrame(speak, config_dir, link)
    _frame.Show()
    _frame.Raise()
    wx.CallAfter(_guard(_frame.begin))
    return _frame


def close_studio(quiet=False):
    if _frame:
        if quiet:
            _frame.finish(keep=True)
        else:
            _frame.Close()
