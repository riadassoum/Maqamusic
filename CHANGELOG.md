# Changelog

All notable changes to Maqamusic are listed here.

## 3.0

A large release. Highlights:

### Sound and engines
- Three switchable sound engines: the built-in pure-Python synth, a **SoundFont** engine that plays any `.sf2`, and an **enhanced WebAudio** engine in an embedded browser view.
- A **bundled General-MIDI SoundFont**, synthesised in pure Python.
- **Per-instrument volume balance**: instruments sound at their proper relative levels in both the built-in and SoundFont engines when playing or rendering MIDI.
- Sustained instruments in the bundled SoundFont use whole-cycle loop points for smoother held notes.
- Steadier sound under CPU load; brighter instruments and better velocity response.

### Percussion
- A **Percussion Kit** instrument: the keys become drums and hand percussion, each key its own sound, with Shift and Alt reaching further banks so all sixty-odd drums are playable.
- Realistic, ornamented backing rhythms voiced from the palette heard on Arabic recordings.

### MIDI and the `.mqm` text format
- Much improved MIDI playback, plus a **MIDI tools** window (transpose, retune to a maqam, quantise, swing, humanise, drone, reverse, isolate a track, split by channel, export).
- A **layer editor** for MIDI and for the human-readable **`.mqm`** format: play any layer or note alone, edit notes as text or add them from dialogs with lists, and export back to MIDI losslessly (with the same instruments in place).
- The **`.mqm` format**: music as plain, hand-editable text, including quarter tones — with a full HTML guide in English and Arabic.
- Audio ↔ MIDI conversion.

### Games and learning
- Practice games for interval, maqam and rhythm recognition, and **call-and-response** (answer on the number row so the letter keys don't clash with the Score and Repeat keys).
- Sustained instruments (ney, strings) now sing their phrases instead of sounding plucked.

### Under the hood
- Twenty maqamat and thirty-three iqa'at, quarter-tone accurate.
- English and Arabic throughout, screen-reader-first.

*(Earlier version history predates this public repository.)*
