# Maqamusic

**An Arabic instrument and a complete music studio for blind musicians, inside NVDA.**

Maqamusic turns your computer keyboard into an Arabic instrument with real quarter tones, and speaks through the NVDA screen reader. Version 4.0 adds a full studio: tracks, recording, a mixer, plug-ins and rendering, all of it on the keyboard and all of it spoken. It speaks English and Arabic.

Press **NVDA+Shift+P** to turn the keyboard on, **F1** for the list of commands, and **NVDA+Alt+Shift+D** to open the studio.

**Updating from 3.9.3?** Copy your plug-ins out of the add-on's `vst` folder first, because NVDA deletes that folder with every update. The [changelog](CHANGELOG.md) says what else has changed, including the key that starts the keyboard.

## What it does

- **Plays maqam.** 28 maqamat on three rows of letters, flats on Shift and half-flats on Alt, and compound maqamat built from their ajnas while you play.
- **Knows whose quarter tones they are.** Equal, Egyptian, Levantine, the Cairo Congress of 1932, or Turkish.
- **Keeps the rhythm.** 37 rhythms with ornaments, a drone, a metronome, and styles made for Korg and Yamaha keyboards.
- **Answers quickly.** Its own audio engine keeps about 5 to 10 thousandths of a second of sound in reserve. Windows and the sound card add theirs.
- **Has many sounds.** 32 built-in instruments and a percussion kit, SoundFonts, SFZ and DecentSampler instruments, and sounds and drum kits made for Korg Pa and Yamaha keyboards.
- **Is a studio.** Recording with takes, editing notes by degree and quarter tone, automation, buses and sends, loudness, and rendering to WAV and FLAC.
- **Runs plug-ins safely.** VST2, VST3 and CLAP, 64-bit and 32-bit, each in a process of its own, with quarter tones and with every parameter as text.
- **Reads and writes music.** MIDI, MusicXML, ABC, and `.mqm`, a simple text format for maqam music with [its own guide](doc/en/mqm-guide.html).
- **Teaches.** Six ear-training games, and the theory of the maqam you are playing.

## Installing

1. Download the latest `Maqamusic-<version>.nvda-addon` from the [Releases](../../releases) page.
2. Open it with Enter, and confirm that you want to install it.
3. Restart NVDA when it asks.
4. Press **NVDA+Shift+P**.

It needs NVDA 2026.1 or later and nothing else. The manual opens from NVDA's add-on store, with the action Help for Maqamusic. It begins with a five-minute start and a first song in the studio.

## Building it yourself

The add-on is packed by one script that needs only Python 3:

```bash
python3 build.py
```

This writes `Maqamusic-<version>.nvda-addon` and a source archive into this folder. The script stops with a clear message if a file is missing or versions disagree.

The two audio engine programs are in the repository, ready to pack. If you change anything in `engine/`, build them again first; [engine/README.md](engine/README.md) says how.

To run the tests:

```bash
python3 -m pytest tests
```

Tests that need something you do not have, such as the engine built for Linux or Wine, are skipped.

## What is where

- `globalPlugins/maqamKeyboard/`: the add-on, in Python
  - `__init__.py`: the live keyboard and its commands
  - `studio/`: the studio
  - `soundsets/`: readers for sounds and styles of other keyboards
  - `maqamat.py`, `maqamtheory.py`, `iqaat.py`: maqamat, theory and rhythms
  - `enginelink.py`: the link to the audio engine
  - `engine/`: the engine programs and the violin recordings
  - `native/`, `native32/`, `python32/`: libraries by others
- `engine/`: the source of the audio engine, in C++
- `doc/en/`, `doc/ar/`: the manual and the guide to `.mqm`
- `locale/ar/`: the Arabic translation
- `tests/`, `tools/`: tests, and small tools for building

## Helping

Problems and ideas are welcome under [Issues](../../issues). Please say which NVDA and Windows you use, what you pressed and what you heard. Reports about real microphones, audio interfaces and Bluetooth are especially useful, because I could not test those before the release.

If you send code: the Python part uses only the standard library, because it runs inside NVDA. Every string for the user goes through `_()` with a comment for translators. After changing a key, run `python3 tools/keytables.py --write`, which brings the tables of the manual up to date.

## Author and licence

Made by **Riad Assoum** (<span lang="ar" dir="rtl">رياض أَسُّوم</span>).

Free to use, study, change and share for **non-commercial** purposes. The exact terms are in [LICENSE](LICENSE), and the parts made by others are listed in [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt). NVDA is made by [NV Access](https://www.nvaccess.org/).
