# Changelog

All notable changes to Maqamusic are listed here.

## 3.1

A correctness release: the Arabic interface, the hardware MIDI keyboard, and several points of maqam and rhythm theory.

### Localization
- **The Arabic interface now actually appears in Arabic.** The translation was complete, but no module ever called `addonHandler.initTranslation()`, so `_()` fell through to NVDA's own catalogue and every string silently stayed English regardless of NVDA's language. All three modules that use `_()` now initialise translations correctly. (`editorwindow.py` was additionally binding `_` to a null `gettext.gettext`, which could never translate anything.)
- **Added a translated manifest** (`locale/ar/manifest.ini`) so the add-on's name and description appear in Arabic in NVDA's add-on list.

### Hardware MIDI keyboard
- **Fixed the MIDI callback signature.** `dwParam1` was declared as a pointer (`c_void_p`) rather than the pointer-sized *integer* it is, so incoming messages could arrive as `None` and be silently discarded.
- **Fixed how the callback is handed to Windows** (it was cast through `c_void_p` instead of being passed as its declared `WINFUNCTYPE`), and the callback object is now kept alive for the lifetime of the connection.
- **Added a device picker.** The add-on always opened device 0, which on most machines is a virtual/software port rather than the user's keyboard — so the connection "succeeded" while no key made a sound. You are now asked which device to use, and a failed open reports the real reason from Windows.
- **Key velocity is now honoured**, so a touch-sensitive keyboard is actually touch-sensitive.

### Maqam theory
- **Added maqam Nayruz** — a Rast lower jins with a **Bayati** jins above the fifth (not Nahawand). Twenty-one maqamat in total.
- **Fixed Husseini.** Bayati-above-Bayati joined at the *fourth*, producing a scale with a badly flat 650-cent "fifth". They now join at the fifth, matching the standalone Bayati Husseini exactly.
- **Fixed Mahur** — its two ajnas were swapped (it is Rast below, Ajam above).
- **Fixed Saba** — its upper jins was listed as Hijaz, giving it a major seventh instead of its flat one. It is Kurd.
- **Fixed Saba Zamzam** — it referenced a jins key that did not exist, so it could never be built from the ajnas at all.
- Every compound maqam signature now reproduces exactly the maqam it names.

### Rhythm
- **Ten iqa'at were playing at double speed**, running through only half their cycle before repeating — Samai Thaqil, a ten-beat cycle, was coming out in five. Affected: Samai Thaqil, Jurjina, Aqsaq, Karsilama, Yuruk Semai, Dawr Hindi, Katakufti, Awis, Samai Saraband and Thurayya. The pulse resolution is now derived generally, and all thirty-three iqa'at play their full, correct cycle.

### Other
- **The Percussion Kit can now be saved as the default instrument** — the settings spec capped the instrument index below it, so it was silently unsavable.
- A stale or out-of-range saved maqam/instrument/rhythm index can no longer prevent the add-on from starting.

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
- Twenty-one maqamat and thirty-three iqa'at, quarter-tone accurate.
- English and Arabic throughout, screen-reader-first.

*(Earlier version history predates this public repository.)*
