# The audio engine

`maqamengine.exe` (64-bit) and `maqamengine32.exe` (32-bit) are the programs that make Maqamusic's sound. The add-on starts the first one and talks to it through its pipes and a piece of shared memory. The second one runs 32-bit plug-ins. Neither is loaded into NVDA, so a crash in here cannot stop the screen reader.

How it is put together, and every message it understands, is in [ARCHITECTURE.md](ARCHITECTURE.md).

## What you need

- CMake 3.20 or later, and Ninja (or Make)
- MinGW-w64 for the two Windows programs: on Debian and Ubuntu, `g++-mingw-w64-x86-64` and `g++-mingw-w64-i686`
- A C++17 compiler for Linux, if you want to run the tests there

Nothing is downloaded while building. The headers by others are in `third_party/`, each with its licence.

## Building the Windows programs

```bash
engine/build.sh
```

This builds both and puts them into `globalPlugins/maqamKeyboard/engine/`, where `build.py` packs them. `engine/build.sh --committed` builds what git has committed and ignores what you are editing. `--no-host` leaves the plug-in host out, for a quicker build while you work on something else.

Each program carries a mark of the sources it was made from. `build.py` refuses to pack programs that are older than the sources, so build again after every change in here.

## Building and testing on Linux

```bash
cmake -S engine -B engine/build-native -G Ninja
cmake --build engine/build-native
engine/build-native/mqtests
python3 -m pytest tests/test_engine_protocol.py tests/test_studio_real.py
```

The Python tests find the engine in `engine/build-native`, or where the variable `MAQAM_ENGINE` points. They use a sound device that makes no sound. `-DMQ_SANITIZE=address` or `thread` builds with a sanitizer.

## Folders

- `src/core`: tracks, time, recording, rendering
- `src/dsp`: the built-in instruments and effects, and the sounds of the live keyboard
- `src/host`: VST2, VST3 and CLAP, and the process each plug-in runs in
- `src/io`: sound devices and sound files
- `src/rpc`: the program itself and its messages
- `tests`: the C++ tests, and small plug-ins made for them

## One rule

The audio thread takes no locks, allocates no memory and touches no files. Everything else can be late; the sound cannot.
