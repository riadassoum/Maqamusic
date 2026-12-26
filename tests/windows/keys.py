# -*- coding: utf-8 -*-
"""Real key presses through SendInput, so NVDA's own keyboard hook sees them."""

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

VK = {"insert": 0x2D, "shift": 0xA0, "control": 0xA2, "alt": 0xA4, "escape": 0x1B,
      "capslock": 0x14, "numpadinsert": 0x2D,
      "enter": 0x0D, "tab": 0x09, "space": 0x20, "left": 0x25, "up": 0x26,
      "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23, "delete": 0x2E,
      "f1": 0x70, "f2": 0x71, "f10": 0x79, "comma": 0xBC, "period": 0xBE,
      "pageup": 0x21, "pagedown": 0x22, "ctrl": 0xA2, "[": 0xDB, "]": 0xDD, ",": 0xBC,
      ".": 0xBE, ";": 0xBA, "'": 0xDE, "-": 0xBD, "=": 0xBB}
VK.update({"f%d" % n: 0x6F + n for n in range(1, 13)})
EXTENDED = {0x21, 0x22, 0x2D, 0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x2E}


class _KEY(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _UNION(ctypes.Union):
    _fields_ = [("ki", _KEY), ("pad", ctypes.c_ubyte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


def _vk(name):
    name = name.lower()
    return VK[name] if name in VK else ord(name.upper())


def send(name, down):
    vk = _vk(name)
    flags = (1 if vk in EXTENDED and name != "numpadinsert" else 0) | (0 if down else 2)
    i = _INPUT(1, _UNION(ki=_KEY(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)))
    if user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i)) != 1:
        raise ctypes.WinError(ctypes.get_last_error())


def scan(code, down):
    """One physical key by its position, down or up."""
    i = _INPUT(1, _UNION(ki=_KEY(0, code, 8 if down else 10, 0, 0)))
    user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i))


def press_scan(*codes, hold=0.05):
    """The same by physical position, so that the layout in use decides what
    the key means, as on a real keyboard."""
    for flags, order in ((8, codes), (10, reversed(codes))):
        for c in order:
            i = _INPUT(1, _UNION(ki=_KEY(0, c, flags, 0, 0)))
            user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i))
            time.sleep(0.02)
        time.sleep(hold if flags == 8 else 0)


class _THREAD(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD)] + [
        (n, wintypes.HWND) for n in ("active", "focus", "capture", "menu", "move", "caret")
    ] + [("rect", wintypes.RECT)]


def fill_focused(text):
    """Put a text into the edit field that has the focus, in any program."""
    info = _THREAD(cbSize=ctypes.sizeof(_THREAD))
    user32.GetGUIThreadInfo(0, ctypes.byref(info))
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(info.focus, name, 64)
    assert name.value == "Edit", "the focus is in a %r" % name.value
    user32.SendMessageW(info.focus, 0x0C, None, ctypes.c_wchar_p(text))


_nvda_released = [0.0]


def press(chord, hold=0.05):
    """press("insert+shift+p") - modifiers down, key down, key up, modifiers up."""
    parts = chord.split("+")
    nvda = parts[0].lower() in ("insert", "numpadinsert", "capslock")
    if nvda:
        # twice within half a second means "send the key itself" to NVDA
        time.sleep(max(0.0, _nvda_released[0] + 0.7 - time.monotonic()))
    for p in parts:
        send(p, True)
        time.sleep(0.02)
    time.sleep(hold)
    for p in reversed(parts):
        send(p, False)
        time.sleep(0.02)
    if nvda:
        _nvda_released[0] = time.monotonic()
