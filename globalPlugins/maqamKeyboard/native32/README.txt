Maqamusic 32-bit native libraries folder
========================================

This folder now CONTAINS the 32-bit BASS libraries, used to load 32-bit VST
plug-ins:
  bass.dll, bassmidi.dll, bass_vst.dll   (all 32-bit / x86 builds)

Most older VST2 instruments (including many oriental-instrument plug-ins) are
32-bit and cannot be loaded by a 64-bit process, so Maqamusic loads them with a
32-bit helper that reads these DLLs.

How the 32-bit helper gets a 32-bit Python:
 * On 32-bit NVDA (2025.x), NVDA's own bundled Python is 32-bit — used directly.
 * On 64-bit NVDA (2026.1+), Maqamusic uses the 32-bit embeddable Python bundled
   in the sibling "python32" folder. Nothing to install.

To update a library, replace the DLL here with a newer 32-bit build of the same
name. BASS is free for non-commercial use; see THIRD_PARTY_LICENSES.txt.
