# -*- coding: UTF-8 -*-
"""The "Load sounds" window: sounds, drum kits and styles from other keyboards.

Only native controls. Everything slow runs on the worker of soundlibrary.Sounds,
so this window never waits, and NVDA never waits for it."""

import wx

import score as SCORE
import soundlibrary

try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s


class LoadSoundsDialog(wx.Dialog):

    OCTAVES = (3, 2, 1, 0, -1, -2, -3)

    def __init__(self, parent, plugin, sounds):
        # Translators: title of the window for sounds from other keyboards
        super(LoadSoundsDialog, self).__init__(
            parent, title=_("Load sounds"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._plugin, self._sounds = plugin, sounds
        self._closed = False
        self._found = []
        outer = wx.BoxSizer(wx.VERTICAL)

        def field(label, make, proportion=0):
            # NVDA names a field after the text created just before it
            outer.Add(wx.StaticText(self, label=label), flag=wx.LEFT | wx.TOP, border=8)
            control = make()
            outer.Add(control, proportion=proportion,
                      flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)
            return control

        # Translators: label of a list: which loaded sets to look in
        self.setChoice = field(_("Look &in:"), lambda: wx.Choice(self))
        self._kinds = ["", "program", "kit", "style", "favourite"]
        # Translators: label of a list: which kind of sound to show
        self.kindChoice = field(_("S&how:"), lambda: wx.Choice(self, choices=[
            # Translators: what the list of sounds shows
            _("Everything"), _("Instruments"), _("Drum kits"), _("Styles"), _("Favourites")]))
        self.kindChoice.SetSelection(0)
        # Translators: label of the search field
        self.search = field(_("S&earch:"), lambda: wx.TextCtrl(self))
        # Translators: label of the list of sounds
        self.list = field(_("&Sounds:"), lambda: wx.ListBox(self, style=wx.LB_SINGLE),
                          proportion=1)
        self.list.SetMinSize((620, 260))
        # Translators: label of a list: by how many octaves to move the chosen sound
        self.octaveChoice = field(_("O&ctave of this sound:"), lambda: wx.Choice(
            self, choices=[self._octave_text(n) for n in self.OCTAVES]))
        # Translators: label of a list: how much of a style accompanies the player
        self.partsChoice = field(_("S&tyle plays:"), lambda: wx.Choice(self, choices=[
            # Translators: how much of a style accompanies the player
            _("Drums only"), _("Drums and bass"), _("All its instruments")]))
        self.partsChoice.SetSelection(("drums", "bass", "all").index(plugin._style_parts))

        self._buttons = []
        for row in (
                # Translators: buttons of the Load sounds window
                ((_("Load a &file..."), self.onFile), (_("Load a f&older..."), self.onFolder),
                 (_("&Remove this set from the list"), self.onForget)),
                ((_("&Preview or stop"), self.onPreview), (_("&Use while playing"), self.onUse),
                 (_("Give to a &layer..."), self.onLayer),
                 (_("Add to the stu&dio"), self.onStudio),
                 (_("Fa&vourite on or off"), self.onFavourite))):
            sizer = wx.BoxSizer(wx.HORIZONTAL)
            for label, act in row:
                button = wx.Button(self, label=label)
                button.Bind(wx.EVT_BUTTON, act)
                sizer.Add(button, flag=wx.RIGHT, border=8)
                self._buttons.append(button)
            outer.Add(sizer, flag=wx.ALL, border=8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.gauge = wx.Gauge(self, range=100)
        # Translators: stops what is being loaded
        self.stopButton = wx.Button(self, label=_("Stop loadin&g"))
        self.stopButton.Bind(wx.EVT_BUTTON, lambda evt: self._sounds.worker.cancel())
        self.stopButton.Disable()
        close = wx.Button(self, wx.ID_CANCEL, label=_("Close"))
        close.Bind(wx.EVT_BUTTON, lambda evt: self.finish(wx.ID_CANCEL))
        row.Add(self.gauge, proportion=1, flag=wx.RIGHT, border=8)
        row.Add(self.stopButton, flag=wx.RIGHT, border=8)
        row.Add(close)
        outer.Add(row, flag=wx.EXPAND | wx.ALL, border=8)
        self.SetSizerAndFit(outer)

        self.setChoice.Bind(wx.EVT_CHOICE, self.fill)
        self.kindChoice.Bind(wx.EVT_CHOICE, self.fill)
        self.search.Bind(wx.EVT_TEXT, self.fill)
        self.partsChoice.Bind(wx.EVT_CHOICE, self.onParts)
        self.octaveChoice.Bind(wx.EVT_CHOICE, self.onOctave)
        self.list.Bind(wx.EVT_LISTBOX, self.show_octave)
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, self.onUse)
        self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)
        self.Bind(wx.EVT_CLOSE, lambda evt: self.finish(wx.ID_CANCEL))
        self._sounds.worker.progress = self._progress
        self.fill_sets()
        # With nothing loaded yet, the first thing to do is load.
        (self.list if self._found else self._buttons[0]).SetFocus()

    @staticmethod
    def _octave_text(n):
        if not n:
            # Translators: the octave of a sound is left as its maker saved it
            return _("As saved")
        # Translators: how far a sound is moved; {n} is a number of octaves
        return (_("Up {n}") if n > 0 else _("Down {n}")).format(n=abs(n))

    def show_octave(self, evt=None):
        n = self.list.GetSelection()
        found = self._found[n] if 0 <= n < len(self._found) else None
        self.octaveChoice.Enable(bool(found) and found[1]["kind"] == "program")
        self.octaveChoice.SetSelection(self.OCTAVES.index(
            self._sounds.library.octave(*found) if found else 0))

    def onOctave(self, evt):
        n = self.list.GetSelection()
        if 0 <= n < len(self._found):
            self._sounds.stop_preview()
            entry, item = self._found[n]
            octaves = self.OCTAVES[self.octaveChoice.GetSelection()]
            self._save(lambda: self._sounds.library.set_octave(entry, item, octaves))

    def _offer(self, shift):
        """What to say about a sound that is whole octaves away from its keys."""
        if not shift:
            return ""
        # Translators: a sound plays in another octave than the keys pressed.
        # {where} is what to choose in the list "Octave of this sound", as "Up 1"
        return " " + _("It sounds {n} octaves away from the keys. To bring it to them, choose "
                       "{where} under Octave of this sound in the Load sounds window.").format(
                           n=abs(shift), where=self._octave_text(shift))

    def _gone(self):
        # wx makes a window false once it is destroyed
        return not self or self._closed

    def _say(self, text):
        self._plugin._msg(text)

    # ---- the lists ----
    def fill_sets(self, chosen=None):
        sets = self._sounds.library.sets
        self.setChoice.Set(
            # Translators: look in every loaded set; then a set and what kind it is
            [_("All loaded sets")] + ["%s, %s" % (s["name"], s["format"]) for s in sets])
        self.setChoice.SetSelection(sets.index(chosen) + 1 if chosen in sets else 0)
        self.fill()

    def _set(self):
        n = self.setChoice.GetSelection()
        return self._sounds.library.sets[n - 1] if n > 0 else None

    def _text(self, entry, item):
        # Translators: kinds of sound, said after the name of one
        kinds = {"program": _("instrument"), "kit": _("drum kit"), "style": _("style")}
        parts = [item["name"], kinds.get(item["kind"], ""), item["details"]]
        if self.setChoice.GetSelection() <= 0:
            parts.append(entry["name"])
        if self._sounds.library.is_favourite(entry, item):
            # Translators: said after the name of a sound that is a favourite
            parts.append(_("favourite"))
        if item["problem"]:
            # Translators: said after the name of a sound
            parts.append(_("cannot be used"))
        return ", ".join(p for p in parts if p)

    def fill(self, evt=None, keep=None):
        self._found = self._sounds.library.search(
            self.search.GetValue(), self._kinds[max(0, self.kindChoice.GetSelection())], self._set())
        self.list.Set([self._text(e, i) for e, i in self._found])
        if self._found:
            at = [n for n, (e, i) in enumerate(self._found) if i is keep]
            self.list.SetSelection(at[0] if at else 0)
        self.show_octave()

    def _current(self):
        """(set, item), or None after saying why."""
        n = self.list.GetSelection()
        if not 0 <= n < len(self._found):
            # Translators: a command needs a sound, and the list is empty
            self._say(_("No sound is chosen. Load a file or a folder first."))
            return None
        if self._found[n][1]["problem"]:
            self._say(self._found[n][1]["problem"])
            return None
        return self._found[n]

    # ---- jobs ----
    def _job(self, start, then):
        """start(done) starts a job. then(result) runs when it went well."""
        def done(result, error):
            if self._gone():
                return
            if wx.Window.FindFocus() is self.stopButton:
                self.list.SetFocus()    # a button that goes grey loses the focus
            self.stopButton.Disable()
            self.gauge.SetValue(0)
            if error is None:
                # Translators: loading was cancelled
                self._say(_("Stopped."))
            elif error:
                self._say(error)
            else:
                then(result)
        if start(done):
            self.stopButton.Enable()
        else:
            # Translators: another sound is still being loaded
            self._say(_("Still loading. Wait, or use Stop loading."))

    def _progress(self, part, text):
        if not self._gone():
            self.gauge.SetValue(int(part * 100))

    def _load(self, path):
        if not path:
            return

        def loaded(result):
            entry, warnings = result
            self.kindChoice.SetSelection(0)
            self.search.ChangeValue("")
            self.fill_sets(entry)
            self.list.SetFocus()
            counts = [sum(i["kind"] == k for i in entry["items"])
                      for k in ("program", "kit", "style")]
            # Translators: a set of sounds was opened
            text = _("Loaded {name}. Instruments: {p}. Drum kits: {k}. Styles: {s}.").format(
                name=entry["name"], p=counts[0], k=counts[1], s=counts[2])
            # Once here, and not again at every sound that the arrows pass.
            why = {}
            for i in entry["items"]:
                if i["problem"]:
                    why[i["problem"]] = why.get(i["problem"], 0) + 1
            for reason, n in sorted(why.items(), key=lambda x: -x[1])[:2]:
                # Translators: how many sounds of a set are out of reach, and why;
                # {reason} is a full sentence about one of them
                text += " " + _("Cannot be used: {n}. {reason}").format(n=n, reason=reason)
            self._say(" ".join([text] + warnings))
        self._sounds.stop_preview()
        # Translators: a file is being opened
        self._say(_("Loading..."))
        self._job(lambda done: self._sounds.load(path, done), loaded)

    def onFile(self, evt):
        filters = self._sounds.soundsets.FORMATS
        every = ";".join(sorted(set("*" + self._ext(e) for f in filters for e in f[2])))
        # Translators: file kinds in the window that opens a file
        wildcard = _("All sounds that can be loaded") + "|" + (every or "*.*")
        for _id, name, extensions in filters:
            if extensions:
                wildcard += "|%s|%s" % (name, ";".join("*" + self._ext(e) for e in extensions))
        wildcard += "|" + _("All files (*.*)") + "|*.*"
        self._load(self._plugin._run_file_dialog(wx.FileDialog(
            # Translators: title of the window that opens a file
            self, _("Choose a file of sounds"), wildcard=wildcard,
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)))

    @staticmethod
    def _ext(extension):
        return "." + extension.lstrip("*.")

    def onFolder(self, evt):
        self._load(self._plugin._run_file_dialog(wx.DirDialog(
            # Translators: title of the window that chooses a folder
            self, _("Choose a folder of sounds (a Korg SET is a folder)"),
            style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST)))

    def onForget(self, evt):
        n = self.list.GetSelection()
        entry = self._set() or (self._found[n][0] if 0 <= n < len(self._found) else None)
        if entry is None:
            return
        self._sounds.stop_preview()
        self._save(lambda: self._sounds.library.remove(entry))
        self.fill_sets()
        # Translators: a set was taken off the list; its files were not deleted
        self._say(_("Removed {name} from the list. Its files are untouched.").format(
            name=entry["name"]))

    def _save(self, change):
        try:
            return change()
        except OSError as e:
            # Translators: the disk refused; reason comes from Windows
            self._say(_("The list could not be saved: {reason}").format(reason=e.strerror or e))

    def onFavourite(self, evt):
        n = self.list.GetSelection()
        if not 0 <= n < len(self._found):
            return
        entry, item = self._found[n]
        self._save(lambda: self._sounds.library.toggle_favourite(entry, item))
        now = self._sounds.library.is_favourite(entry, item)
        self.fill(keep=item)
        # Translators: a sound became a favourite, or is one no more
        self._say(_("Favourite") if now else _("No longer a favourite"))

    def onPreview(self, evt):
        if self._sounds.previewing:
            self._sounds.stop_preview()
            return
        found = self._current()
        if found:
            self._job(lambda done: self._sounds.preview(found[0], found[1], done),
                      lambda shift: shift and self._say(self._offer(shift).strip()))

    def onParts(self, evt):
        self._plugin._style_parts = ("drums", "bass", "all")[self.partsChoice.GetSelection()]

    def onUse(self, evt):
        found = self._current()
        if not found:
            return
        item = found[1]
        self._sounds.stop_preview()

        def ready(result):
            if item["kind"] == "style":
                self._plugin._use_style(result, self._plugin._style_parts)
                # Translators: a style is now the rhythm; bpm is its tempo
                text = _("Style {name}, tempo {bpm}. The rhythm key turns it off and on.").format(
                    name=item["name"], bpm=self._plugin.bpm)
            else:
                # Translators: a loaded sound is on the musical keyboard now
                text = _("The keyboard now plays {name}.").format(name=item["name"])
                text += self._offer(result)
            self.finish(wx.ID_OK)
            self._say(text)
        self._job(lambda done: self._sounds.use(found[0], item, done), ready)

    def onLayer(self, evt):
        found = self._current()
        if not found:
            return
        item = found[1]
        if item["kind"] == "style":
            # Translators: refusal
            self._say(_("A style cannot play a layer. Use it while playing, or add it to the studio."))
            return
        session = self._plugin._session
        if session is None or not session.layer_count():
            # Translators: refusal, with what to do instead
            self._say(_("There are no layers yet. A layer recorded while this sound is on the "
                        "keyboard keeps it."))
            return
        # Translators: a layer in a list: its name and how many notes it has
        names = [_("{name}, notes: {n}").format(name=t.name, n=len(t.notes))
                 for t in session.score.tracks]
        # Translators: a question and the title of its window
        dlg = wx.SingleChoiceDialog(self, _("Which layer should play {name}?").format(
            name=item["name"]), _("Layers"), names)
        n = dlg.GetSelection() if dlg.ShowModal() == wx.ID_OK else -1
        dlg.Destroy()
        if n >= 0:
            self._sounds.stop_preview()
            self._job(lambda done: self._sounds.give_layer(n, found[0], item, done),
                      # Translators: a layer was given another sound
                      lambda shift: self._say(_("{layer} now plays {name}.").format(
                          layer=session.score.tracks[n].name, name=item["name"]) +
                          self._offer(shift)))

    def onStudio(self, evt):
        found = self._current()
        if not found:
            return
        item = found[1]
        self._sounds.stop_preview()

        def ready(result):
            plugin = self._plugin
            self.finish(wx.ID_OK)       # a modal window would lock the studio
            if item["kind"] == "style":
                score, _marks = soundlibrary.style_score(result, SCORE,
                                                         harmony=plugin._style_harmony())
                plugin._with_studio(lambda studio: studio.add_score(score, item["name"]))
            else:
                plugin._with_studio(lambda studio: studio.add_sampled(item["name"], result))
        self._job(lambda done: self._sounds.for_studio(found[0], item, done), ready)

    # ---- leaving ----
    def onCharHook(self, evt):
        key = evt.GetKeyCode()
        focus = wx.Window.FindFocus()
        if key == wx.WXK_ESCAPE:
            self.finish(wx.ID_CANCEL)
        elif focus is self.list and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.onUse(None)
        elif focus is self.list and key == wx.WXK_SPACE:
            self.onPreview(None)
        elif focus is self.search and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_DOWN):
            self.list.SetFocus()
        else:
            evt.Skip()

    def finish(self, result):
        if self._closed:
            return
        self._closed = True
        self._sounds.worker.progress = None
        self._sounds.close()
        self.EndModal(result)
