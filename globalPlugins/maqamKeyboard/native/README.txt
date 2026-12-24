Maqamusic native libraries folder
=================================

This build of Maqamusic SHIPS WITH the optional native audio libraries already
installed here. You do not need to download anything — they are ready to use.

What is here and why
--------------------
FluidSynth (LGPL-2.1, free and open source) — makes SoundFont sound rock-solid:
  libfluidsynth-3.dll   the synthesizer
  SDL3.dll, libglib-2.0-0.dll, libgobject-2.0-0.dll, libgthread-2.0-0.dll,
  libintl-8.dll, sndfile.dll   its own dependencies
  When present, Maqamusic routes ordinary SoundFont playback through FluidSynth,
  so play mode, the mixer and MIDI-file playback gain correct sample looping and
  an instant master volume.

BASS (bass.dll, bassmidi.dll, bass_vst.dll) — VST instruments and low-latency
audio. BASS is proprietary and free for NON-COMMERCIAL use; bass_vst.dll is open
source. See the licences below before any commercial distribution.

All files are the 64-bit (x86-64) builds, for NVDA 2026.1+.

Licensing notes
---------------
- FluidSynth is under the GNU LGPL 2.1. It is shipped as separate DLLs you can
  replace with your own build, which is what its licence expects. Sources:
  https://github.com/FluidSynth/fluidsynth
- BASS (bass.dll, bassmidi.dll) is (c) Un4seen Developments, free for
  non-commercial use only. A commercial licence must be obtained from
  https://www.un4seen.com/ for any commercial use or distribution.
- BASS_VST (bass_vst.dll) is open source: https://github.com/Falcosoft/BASS_VST

To update any of these, replace the DLL here with a newer 64-bit build of the
same name.

---
32-BIT PLUG-INS: this folder is the 64-bit set. 32-bit BASS libraries (for
loading 32-bit VST plug-ins) go in the sibling "native32" folder — see its
README.
