# -*- coding: UTF-8 -*-
"""The studio window with real wxPython, if this computer has it: the checks
are in studio_window_check.py and run in another process, since the other
tests replace wx by a stub."""
import os
import shutil
import subprocess
import sys

import pytest

from studio import actions, commands

HERE = os.path.dirname(os.path.abspath(__file__))


def python_with_wx():
    for name in (sys.executable, "python3.13", "python3.12", "python3"):
        path = shutil.which(name)
        if path and subprocess.run([path, "-c", "import wx; wx.version()"],
                                   capture_output=True).returncode == 0:
            return path
    return None


def test_the_window():
    python = python_with_wx()
    if python is None:
        pytest.skip("wxPython is not installed")
    command = [python, os.path.join(HERE, "studio_window_check.py")]
    if os.name != "nt" and not os.environ.get("DISPLAY"):
        if not shutil.which("xvfb-run"):
            pytest.skip("no display")
        command = ["xvfb-run", "-a"] + command
    for _try in range(4):
        done = subprocess.run(command, capture_output=True, text=True, timeout=240)
        # xvfb-run -a can lose a race for a display number against another one.
        if "unable to initialize wxWidgets" not in done.stdout + done.stderr:
            break
    assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-3000:]


def test_every_command_exists_has_help_and_a_key_of_its_own():
    table, keys = commands.table(), {}
    for c in table:
        assert c.name and c.help.endswith(".") and c.menu in commands.menu_names()
        if c.target == "studio":
            assert callable(getattr(actions.Studio, c.method))
        if c.key:
            assert c.key not in keys, "%s and %s" % (c.name, keys[c.key])
            keys[c.key] = c.name
    assert len({c.id for c in table}) == len(table)
