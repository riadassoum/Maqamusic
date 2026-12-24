# -*- coding: utf-8 -*-
"""A progress dialog for the audio<->MIDI conversions.

Shows a status line, a percentage progress bar, and a Cancel button while a
conversion runs on a background thread. Key points that the rest of the add-on
relies on:

  * While this dialog (or any file dialog opened alongside it) is up, the musical
    keyboard must NOT capture keystrokes — the caller sets the plugin's
    _dialog_open flag around the whole flow.
  * The work runs on a daemon thread and keeps going even if the dialog is closed
    or the add-on's main window is closed; closing the dialog just stops us
    *showing* progress, it doesn't kill the render.
  * If no progress is reported for a while (stuck at 0%), the dialog surfaces a
    plain-language troubleshooting hint — most often "FFmpeg wasn't found, try
    WAV" — so the user isn't left staring at a frozen bar.

This module only builds UI when wx is importable; it's imported lazily by the
plugin so the add-on still loads on systems where something is off.
"""

import time
import threading

# Translations: bind _() to this add-on's own catalogue (see __init__.py).
try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s

try:
    import wx
except Exception:  # pragma: no cover
    wx = None


def _say(text):
    """Speak a line. A label that changes on screen is not read by NVDA, so
    anything the user must know is also said."""
    try:
        import ui
        ui.message(text)
    except Exception:
        pass


def _lower_thread_priority():
    """Lower the current thread's scheduling priority on Windows so foreground
    apps stay responsive while a conversion runs in the background. No-op on other
    platforms or if the call isn't available."""
    try:
        import sys
        if not sys.platform.startswith("win"):
            return
        import ctypes
        # THREAD_PRIORITY_LOWEST = -2 (below normal, but not idle so it still
        # makes steady progress). GetCurrentThread returns a pseudo-handle.
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetCurrentThread()
        THREAD_PRIORITY_LOWEST = -2
        kernel32.SetThreadPriority(handle, THREAD_PRIORITY_LOWEST)
    except Exception:
        pass


class ConversionProgress(object):
    """Runs a worker function while showing progress. Usage:

        prog = ConversionProgress(parent, title, initial_status)
        prog.run(worker, on_done, troubleshoot=troubleshoot_fn)

    worker(report, should_cancel) does the actual work:
        * report(fraction, status=None) — 0..1 progress and an optional message
        * should_cancel() — returns True if the user pressed Cancel; the worker
          should stop cooperatively and return.
    worker returns a result object (or raises). on_done(result, error, cancelled)
    is then called on the UI thread.

    troubleshoot() -> str|None is called if progress sits at ~0 for a while; if it
    returns a message we show it as the status so the user knows what's wrong.
    """

    STALL_SECONDS = 6.0   # no progress beyond ~0 for this long -> troubleshoot
    CANCEL_SECONDS = 3.0  # how long a cancelled worker may keep the dialog open

    def __init__(self, parent, title, initial_status=""):
        self._parent = parent
        self._title = title
        self._initial = initial_status
        self._dlg = None
        self._gauge = None
        self._text = None
        self._cancel_flag = threading.Event()
        self._last_fraction = 0.0
        self._start_time = 0.0
        self._stalled_notified = False
        self._done_called = False
        self._last_shown = None     # the last (percent, status) sent to the dialog
        self._outcome = None        # (result, error, cancelled) once finished
        self._cancel_time = None

    # --- called from the worker thread ---
    def _report(self, fraction, status=None):
        if self._cancel_flag.is_set():
            return
        try:
            f = max(0.0, min(1.0, float(fraction)))
        except Exception:
            f = 0.0
        self._last_fraction = f
        # workers report many times a second; queueing each one swamped NVDA's
        # main thread, so only what changes the dialog is passed on
        shown = (int(f * 100), status)
        if wx is not None and shown != self._last_shown:
            self._last_shown = shown
            wx.CallAfter(self._update_ui, f, status)

    def _should_cancel(self):
        return self._cancel_flag.is_set()

    # --- UI thread ---
    def _update_ui(self, fraction, status):
        if self._gauge is not None:
            try:
                self._gauge.SetValue(int(fraction * 100))
            except Exception:
                pass
        if status and self._text is not None:
            try:
                self._text.SetLabel(status)
            except Exception:
                pass

    def _on_cancel(self, evt):
        if self._cancel_flag.is_set():
            return
        self._cancel_flag.set()
        self._cancel_time = time.time()
        _say(_("Cancelling..."))
        if self._text is not None:
            try:
                self._text.SetLabel(_("Cancelling..."))
            except Exception:
                pass

    def _check_stall(self, troubleshoot):
        """Timer callback: if we've made no real progress for a while, show a
        troubleshooting hint."""
        # A worker stuck in one long step (reading a file, FFmpeg) may not notice
        # the cancel for minutes. The dialog is modal, so do not hold the user in
        # it: the worker is told to stop and its result is thrown away.
        if self._cancel_time is not None and \
                time.time() - self._cancel_time >= self.CANCEL_SECONDS:
            self._finish(None, None, True)
            return
        if self._stalled_notified or self._cancel_flag.is_set():
            return
        if (time.time() - self._start_time) >= self.STALL_SECONDS and self._last_fraction < 0.02:
            self._stalled_notified = True
            msg = None
            if troubleshoot is not None:
                try:
                    msg = troubleshoot()
                except Exception:
                    msg = None
            if msg:
                _say(msg)
            if msg and self._text is not None:
                try:
                    self._text.SetLabel(msg)
                except Exception:
                    pass

    def run(self, worker, on_done, troubleshoot=None):
        if wx is None:
            # no UI available: run synchronously, best effort
            try:
                result = worker(lambda *a, **k: None, lambda: False)
                on_done(result, None, False)
            except Exception as e:
                on_done(None, e, False)
            return

        self._dlg = wx.Dialog(self._parent, title=self._title,
                              style=wx.CAPTION | wx.RESIZE_BORDER)
        panel = wx.Panel(self._dlg)
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._text = wx.StaticText(panel, label=self._initial or _("Working..."))
        sizer.Add(self._text, 0, wx.ALL | wx.EXPAND, 12)
        self._gauge = wx.Gauge(panel, range=100, size=(360, 22))
        sizer.Add(self._gauge, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)
        btns = wx.BoxSizer(wx.HORIZONTAL)
        self._cancel_btn = wx.Button(panel, wx.ID_CANCEL, _("Cancel"))
        self._cancel_btn.SetDefault()
        self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_cancel)
        btns.AddStretchSpacer()
        btns.Add(self._cancel_btn, 0, wx.ALL, 8)
        sizer.Add(btns, 0, wx.EXPAND)
        panel.SetSizer(sizer)
        sizer.Fit(self._dlg)
        self._dlg.Bind(wx.EVT_CLOSE, self._on_cancel)

        self._start_time = time.time()

        # a light timer to catch stalls (FFmpeg missing, etc.)
        self._timer = wx.Timer(self._dlg)
        self._dlg.Bind(wx.EVT_TIMER, lambda e: self._check_stall(troubleshoot))
        self._timer.Start(1000)

        def thread_body():
            # Ask Windows to run this background work at a LOWER priority than the
            # foreground, so switching to another app while a conversion runs keeps
            # that app responsive instead of the render hogging the CPU. This only
            # changes scheduling priority — it does not slow the render when the
            # machine is otherwise idle, but yields readily when something else
            # needs the processor. Harmless no-op off Windows or if it fails.
            _lower_thread_priority()
            result = None
            error = None
            try:
                result = worker(self._report, self._should_cancel)
            except Exception as e:
                error = e
            cancelled = self._cancel_flag.is_set()
            wx.CallAfter(self._finish, result, error, cancelled)

        t = threading.Thread(target=thread_body, daemon=True)
        t.start()

        # modal so keystrokes go to the dialog (and the caller has set the
        # keyboard-suppression flag around this whole call)
        try:
            self._dlg.ShowModal()
        except Exception:
            # the caller will start again without a dialog; stop this worker
            self._cancel_flag.set()
            self._done_called = True
            raise
        self._timer.Stop()
        dlg, self._dlg, self._gauge, self._text = self._dlg, None, None, None
        dlg.Destroy()
        # only now, with the dialog really gone: on_done may speak or open a
        # window of its own, which must not end up inside this one's modal loop
        result, error, cancelled = self._outcome or (None, None, True)
        try:
            on_done(result, error, cancelled)
        except Exception:
            pass

    def _finish(self, result, error, cancelled):
        """The work is over, or given up on. Closes the dialog; run() goes on."""
        if self._done_called or self._dlg is None:
            return
        self._done_called = True
        self._outcome = (result, error, cancelled)
        self._dlg.EndModal(wx.ID_OK)
