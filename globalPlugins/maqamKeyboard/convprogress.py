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

    # --- called from the worker thread ---
    def _report(self, fraction, status=None):
        if self._cancel_flag.is_set():
            return
        try:
            f = max(0.0, min(1.0, float(fraction)))
        except Exception:
            f = 0.0
        self._last_fraction = f
        if wx is not None:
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
        self._cancel_flag.set()
        if self._text is not None:
            try:
                self._text.SetLabel(_("Cancelling..."))
            except Exception:
                pass

    def _check_stall(self, troubleshoot):
        """Timer callback: if we've made no real progress for a while, show a
        troubleshooting hint."""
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
            wx.CallAfter(self._finish, result, error, cancelled, on_done)

        t = threading.Thread(target=thread_body, daemon=True)
        t.start()

        # modal so keystrokes go to the dialog (and the caller has set the
        # keyboard-suppression flag around this whole call)
        try:
            self._dlg.ShowModal()
        except Exception:
            try:
                self._dlg.Show()
            except Exception:
                pass

    def _finish(self, result, error, cancelled, on_done):
        if self._done_called:
            return
        self._done_called = True
        try:
            self._timer.Stop()
        except Exception:
            pass
        try:
            if self._dlg is not None:
                self._dlg.EndModal(wx.ID_OK)
        except Exception:
            try:
                self._dlg.Destroy()
            except Exception:
                pass
        try:
            on_done(result, error, cancelled)
        except Exception:
            pass


def _(s):
    """Fallback gettext if the host hasn't installed one (keeps this importable
    standalone). NVDA installs a real _ into builtins at runtime."""
    try:
        import builtins
        f = getattr(builtins, "_", None)
        if f is not None and f is not _:
            return f(s)
    except Exception:
        pass
    return s
