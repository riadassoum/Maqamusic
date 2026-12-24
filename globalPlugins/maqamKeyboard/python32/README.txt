Maqamusic bundled 32-bit Python
===============================

This folder now CONTAINS a 32-bit embeddable Python (from python.org). Maqamusic
uses it to run the small 32-bit helper process that loads 32-bit VST plug-ins on
64-bit NVDA (2026.1+) — so those plug-ins work with NOTHING for the user to
install. On 32-bit NVDA (2025.x) this isn't used; NVDA's own Python serves.

Contents are the official "Windows embeddable package (32-bit)": python.exe,
pythonw.exe, pythonXX.dll, pythonXX.zip (the standard library), _ctypes.pyd and
the other .pyd/.dll support files. The helper only uses the standard library.

To update, replace with a newer 32-bit embeddable package from python.org.
Python is under the PSF licence; see THIRD_PARTY_LICENSES.txt.
