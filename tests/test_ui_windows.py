# -*- coding: utf-8 -*-
"""Runs ui_windows_real.py with the real wxPython, if any Python here has it."""
import os
import shutil
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


def python_with_wx():
    for exe in (sys.executable, "/usr/bin/python3", "/usr/bin/python3.12"):
        if os.path.exists(exe) and subprocess.run(
                [exe, "-c", "import wx._core"], capture_output=True).returncode == 0:
            return exe
    return None


def test_real_windows():
    exe = python_with_wx()
    if exe is None:
        pytest.skip("wxPython is not installed")
    cmd = [exe, os.path.join(HERE, "ui_windows_real.py")]
    if sys.platform.startswith("linux"):
        if not shutil.which("xvfb-run"):
            pytest.skip("xvfb is not installed")
        # GTK may look for a Wayland screen first and give up without one
        cmd = ["xvfb-run", "-a", "env", "GDK_BACKEND=x11"] + cmd
    for _try in range(6):
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        # The virtual screen is sometimes not there yet: then nothing was tested.
        # Any other failure counts at once.
        if "wxEntryStart failed" not in out.stderr:
            break
        time.sleep(1.5)
    assert out.returncode == 0, (out.stdout + out.stderr)[-6000:]
