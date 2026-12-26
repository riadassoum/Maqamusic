# -*- coding: utf-8 -*-
"""Test-only NVDA plug-in: lets run_nvda.py look inside a running NVDA.

It goes in the scratchpad of a throw-away portable copy and is never shipped.
It runs whatever Python it is sent on a loopback port, so it must never be
installed anywhere but a disposable test machine."""

import faulthandler
import json
import os
import socketserver
import sys
import threading
import traceback

import globalPluginHandler
import wx
from logHandler import log

PORT = 48270
SPEECH = []       # every sentence NVDA spoke, in order
RAISED = []       # every exception raised inside the add-on, swallowed or not
STARTED = []
NAMESPACE = {"SPEECH": SPEECH, "RAISED": RAISED, "STARTED": STARTED}


def _on_speech(speechSequence=None, **kwargs):
    text = " ".join(x for x in (speechSequence or []) if isinstance(x, str)).strip()
    if text:
        SPEECH.append(text)


def _watch_exceptions():
    """The add-on guards nearly everything with `except: pass`, which keeps
    NVDA safe but hides faults from the log. The interpreter can still tell us."""
    mon = sys.monitoring
    tool = mon.DEBUGGER_ID
    mon.use_tool_id(tool, "maqamusic-tests")

    def on_raise(code, offset, exc):
        if "maqamKeyboard" not in code.co_filename or len(RAISED) > 5000:
            return
        line = None
        tb = exc.__traceback__
        while tb is not None:
            if tb.tb_frame.f_code is code:
                line = tb.tb_lineno
            tb = tb.tb_next
        if line is None:
            line = next((p[0] for i, p in enumerate(code.co_positions())
                         if i == offset // 2), None)
        RAISED.append({"type": type(exc).__name__,
                       "text": str(exc)[:300] + repr(getattr(exc, "doc", ""))[:300],
                       "file": os.path.basename(code.co_filename), "line": line,
                       "function": code.co_qualname})

    mon.register_callback(tool, mon.events.RAISE, on_raise)
    mon.set_events(tool, mon.events.RAISE)


def _addon():
    for p in globalPluginHandler.runningPlugins:
        if type(p).__module__.split(".")[-1] == "maqamKeyboard":
            return p
    return None


def dump_stacks(seconds=4):
    """From now on write every thread's stack to a file, again and again: should
    NVDA not get out, the last ones show where it stands."""
    faulthandler.dump_traceback_later(seconds, repeat=True, file=_stacks)


_stacks = None
if os.environ.get("MAQAMUSIC_STACKS"):
    _stacks = open(os.environ["MAQAMUSIC_STACKS"], "a")
    faulthandler.enable(_stacks)        # a crash in native code says where, too
NAMESPACE["dump_stacks"] = dump_stacks


def _run(code):
    NAMESPACE["addon"] = _addon()
    try:
        try:
            expression = compile(code, "<test>", "eval")
        except SyntaxError:
            expression = None
        if expression is not None:
            return {"ok": True, "r": eval(expression, NAMESPACE)}
        NAMESPACE.pop("result", None)
        exec(compile(code, "<test>", "exec"), NAMESPACE)
        return {"ok": True, "r": NAMESPACE.get("result")}
    except Exception:
        return {"ok": False, "e": traceback.format_exc()}


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        for raw in self.rfile:
            msg = json.loads(raw)
            if msg.get("thread") == "any":
                reply = _run(msg["code"])
            else:
                done = threading.Event()
                box = {}

                def call():
                    box["r"] = _run(msg["code"])
                    done.set()
                wx.CallAfter(call)
                if done.wait(msg.get("timeout", 20)):
                    reply = box["r"]
                else:
                    reply = {"ok": False, "e": "NVDA's main thread did not answer"}
            self.wfile.write((json.dumps(reply, default=repr) + "\n").encode("utf-8"))


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def __init__(self):
        super().__init__()
        import core
        import speech.extensions
        speech.extensions.pre_speech.register(_on_speech)
        core.postNvdaStartup.register(self._on_started)
        try:
            _watch_exceptions()
        except Exception:
            log.warning("test driver: cannot watch exceptions", exc_info=True)
        self._server = _Server(("127.0.0.1", PORT), _Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _on_started(self):
        STARTED.append(True)

    def terminate(self):
        self._server.shutdown()
        self._server.server_close()
        super().terminate()
