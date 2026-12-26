# -*- coding: utf-8 -*-
"""The plug-in's side of the audio engine that plays the keys."""
import sys
import types

import pytest


class Board(object):
    def __init__(self):
        self.calls, self.live, self.no_device = [], True, False

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a: self.calls.append((name,) + a)


@pytest.fixture
def wired(env, monkeypatch):
    """A plug-in that believes there is an engine."""
    board, mod = Board(), env.mod
    if mod.LATENCY is None:
        pytest.skip("latency.py is not there")
    out = types.SimpleNamespace(board=board, tests=[], connected=[])
    monkeypatch.setattr(mod.LIVESOUND, "board", lambda: board)
    monkeypatch.setattr(mod.ENGINELINK, "engine_path", lambda: "engine")
    monkeypatch.setattr(mod.ENGINELINK, "get_link", lambda: "link")

    def connect(b, link, load, save, say):
        out.load, out.save, out.say = load, save, say
        out.settings = mod.LATENCY.Settings(load, save)
        return out.settings

    class Test(object):
        def __init__(self, link, b, settings, say, done):
            self.done, self.cancelled, self.started = done, False, False
            out.tests.append(self)

        def start(self): self.started = True
        def cancel(self): self.cancelled = True
    monkeypatch.setattr(mod.LATENCY, "connect", connect)
    monkeypatch.setattr(mod.LATENCY, "DeviceTest", Test)
    monkeypatch.setattr(mod.LATENCY, "report", lambda link, b, done: done(["One.", "Two."]))
    out.plugin = env.new_plugin()
    return out


def test_the_device_is_held_while_the_keyboard_is_on(env, wired):
    for off in ("NVDA+shift+p", "escape"):
        env.chord("NVDA+shift+p")
        env.pump()
        assert wired.board.calls[-1] == ("hold", True)
        env.press(off) if off == "escape" else env.chord(off)
        env.pump()
        assert not wired.plugin.play_mode and wired.board.calls[-1] == ("hold", False)


def test_the_commands(env, wired):
    env.chord("NVDA+shift+p")
    env.chord("NVDA+alt+shift+r")
    env.pump()
    assert env.spoken[-1] == "One. Two."
    env.chord("NVDA+alt+shift+t")
    env.pump()
    test = wired.tests[0]
    assert test.started and not test.cancelled
    env.chord("NVDA+alt+shift+t")
    env.pump()
    assert test.cancelled and len(wired.tests) == 1
    test.done("Cancelled.")
    env.pump()
    assert env.spoken[-1] == "Cancelled." and wired.board.calls[-1] == ("hold", True)
    wired.board.live = False
    env.chord("NVDA+alt+shift+t")
    env.pump()
    assert "Try again" in env.spoken[-1] and len(wired.tests) == 1
    wired.board.no_device = True            # a computer without a sound card
    env.chord("NVDA+alt+shift+t")
    env.pump()
    assert env.spoken[-1] == "No sound device is open." and len(wired.tests) == 1


def test_the_setting(env, wired):
    panel = env.mod.MaqamSettingsPanel(env.gui.mainFrame)
    panel.makeSettings(sys.modules["wx"].BoxSizer())
    panel.onSave()
    assert ("reopen",) not in wired.board.calls
    ids = [m[0] for m in env.mod.LATENCY.MODES]
    panel.latencyChoice.SetSelection(1)
    panel.onSave()
    env.pump()
    assert ("reopen",) in wired.board.calls
    assert wired.load("latencyMode") == wired.settings.mode == ids[1]


def test_everything_works_without_an_engine(env, monkeypatch):
    # on Windows the shipped engine is there and would be found
    monkeypatch.setattr(env.mod.ENGINELINK, "engine_path", lambda: None)
    plugin = env.new_plugin()
    assert plugin._latency is None
    plugin.script_reportLatency(None)
    plugin.script_testSoundDevice(None)
    assert "not available" in env.spoken[-1]


def test_the_board_is_let_go_before_the_engine(env, wired):
    wired.plugin.terminate()
    env.plugins[:] = [p for p in env.plugins if p is not wired.plugin]
    assert ("shutdown",) in wired.board.calls
