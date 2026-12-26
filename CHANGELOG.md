# Changelog

All notable changes to Maqamusic are listed here.

## 4.0

The largest step Maqamusic has taken: an audio engine of its own, a complete studio, plug-ins that cannot take NVDA down with them, and corrected maqamat and rhythms. It needs NVDA 2026.1 or later, as 3.9.3 did.

### Before you update

- **Copy your plug-ins to a safe place.** If you put plug-ins into the add-on's own vst folder, or used "Install VST plug-ins from a folder", copy them somewhere else first. NVDA deletes that folder with every update. It is `%APPDATA%\nvda\addons\maqamKeyboard\globalPlugins\maqamKeyboard\vst`. From now on the folder is `%APPDATA%\nvda\maqamKeyboard\vst`, and updates leave it alone.

### New: an audio engine of its own

- The built-in instruments, SoundFonts, loaded sounds, drums, drone and rhythm are played by Maqamusic's own engine, a small separate program written for it. It keeps about 5 to 10 thousandths of a second of sound in reserve, where 3.9.3 kept 46 to 116. What Windows and your sound card add comes on top.
- If the engine ever stops, the older players in the add-on take over, drone and held notes included, and hand back when it runs again.
- A new setting, Latency: Automatic, Lowest, Balanced or Safest. Automatic starts short, keeps a little more when the sound breaks up, and remembers it for each sound device.
- NVDA+Alt+Shift+R reports how long a key takes to sound on your computer. NVDA+Alt+Shift+T finds the shortest delay that your sound device plays cleanly.
- Your sound device is shared with NVDA, so speech is never cut off.

### New: the studio

Turn the keyboard on and press NVDA+Alt+Shift+D. The manual has a first song to follow, step by step.

- Any number of tracks with notes or recorded sound, folders, buses, sends, a mixer, and ready templates for a takht, a taqsim over a drone, and a song with voice.
- Recording with count-in, metronome, loop, takes, punch and step input. The letters and digits play the maqam of the project (F9).
- Splitting, joining, trimming, fades, crossfades, ripple, and choosing the best parts of several takes. Recordings can be stretched without moving their pitch, and moved in pitch without changing their length, by quarter tones too.
- A list of notes in which you hear each note and move it by degree, semitone, quarter tone or cent, with quantising, humanising and a change to another maqam.
- Changes of maqam, tempo and metre anywhere in a piece, rhythm tracks with fills, a drone that follows the maqam, and a second instrument that doubles the melody.
- Automation, levels, loudness in LUFS, and a warning when something clips.
- Undo for every change, a copy of unsaved work every minute, and recovery after a crash.
- Rendering to WAV or FLAC, whole, by region or one file for each track. Import and export of MIDI, Maqamusic text, MusicXML and ABC with their quarter tones.
- Every command is in the menus with its key. F1 explains where you are, F3 finds a command, and F12 lets every key describe itself.

### New: plug-ins

- VST2, VST3 and CLAP plug-ins, 64-bit and 32-bit, with nothing more to install.
- Each plug-in runs in a process of its own. If it crashes, its name is said, everything else goes on, and it can be loaded again with its settings: Ctrl+Shift+P in the studio, or the plug-in menu, NVDA+Alt+Shift+V, for the live keyboard.
- Parameters in the plug-in's own words and units, with search, favourites and exact values, and your own presets and chains.
- Quarter tones reach plug-ins in several ways, and the right one is chosen by itself. If a plug-in can play them only one note at a time, you are told.

### New: instruments and sounds

- The studio has new instruments for oud, qanun, buzuq, ney, darbuka, riqq and daff, and a violin made from recordings of a real solo violin.
- Load sounds, drum kits and styles made for other keyboards with NVDA+Alt+Shift+K: Korg Pa sets, Korg multisamples, Yamaha voices and styles, and folders of WAV files. Sounds go on the keyboard with exact quarter tones, on a layer or into the studio. A style becomes your rhythm and follows your maqam and tempo; NVDA+Alt+Shift+N goes to its next part and NVDA+Alt+Shift+E plays its ending.
- SFZ instruments are played far more completely, with stereo, alternating samples, key switches and release samples.

### New: whose quarter tones

- You can choose the intonation: equal quarter tones as before, Egyptian, Levantine, the Cairo Congress of 1932 as measured on its recordings, or the Turkish theory of 53 commas. NVDA+Ctrl+Shift+I opens the list, NVDA+Ctrl+Shift+N goes to the next, and NVDA+Ctrl+Shift+C lets you hear the third of Rast in each.

### Changed: please read this

- **The key that turns the keyboard on and off is NVDA+Shift+P, not NVDA+Shift+M.** The old one hid a command of NVDA on laptops.
- **Six maqamat sound different**, because they now follow published sources. Steps are in cents from the tonic:
  - Yakah, on G: 0, 200, 350, 500, 700, 850, 1000.
  - Awj Iraq and Rahat al-Arwah, on B half-flat: 0, 150, 350, 450, 750, 850, 1050. They share one scale and differ in how the melody moves.
  - Awj Ara, on B half-flat: 0, 100, 400, 500, 700, 800, 1100.
  - Hijazkar Kurd, on C: 0, 100, 300, 500, 700, 800, 1000.
  - Bastanigar, on E half-flat: 0, 150, 350, 500, 650, 750, 1050.
- **Twenty-five rhythms were corrected** in the same way: Malfuf, Fallahi, Karachi, Wahda, Wahda wa Nuss, Zaffa, Nawari, Samai Darij, Samai Saraband, Thurayya, Yuruk Semai, Dawr Hindi, Nawakht, Bambi, Aqsaq, Samai Thaqil, Jurjina, Mudawwar Shami, Awis, Murabba, Mukhammas, Aksak Semai, Zarafat, Muhajjar and Shanbar Kabir. Aksak Semai, Zarafat, Muhajjar and Shanbar Kabir also have their real length now, and all 37 rhythms have an ornamented form. The sources are named in the manual.
- **Soft notes are softer.** Loudness follows how hard a note is played, evenly.
- **Alt with a digit chooses maqamat from number 21 on**, so all 28 are on the number row.
- **The tempo goes from 40 to 240 everywhere**, by key, by tapping and in the settings.
- What you choose by key while playing, such as volume, octave or tempo, stays when you turn the keyboard off and on again.
- Under Arabic NVDA the menus, the studio, and the names of maqamat, rhythms and instruments are in Arabic.

### Fixed: the keyboard

- Insert works as the NVDA key while the keyboard is on. It used to stick, and then no note played.
- Alt no longer stays held in Windows after a half-flat, and a note always stops when its key is released.
- Windows shortcuts, media keys and the number pad's divide key work while you play, and keys typed in NVDA's own windows are never taken for notes.
- Holding a command no longer switches it on and off again and again.
- A key you gave to one of the add-on's commands also works while the keyboard is on.
- Stop, Escape and panic stop everything, rhythm, plug-ins and playback included.
- "Faster" no longer slows down a tempo above 180, and rhythm and metronome keep exact time.
- F1 lists every command; about fifty were missing.
- A command that fails says so.

### Fixed: sound

- Held SoundFont notes no longer click, and real SoundFonts use their own envelopes, layers and stereo samples, so that pianos and guitars fade as they should.
- Large chords are turned down smoothly instead of crackling, and a very quick tap is no longer silent.
- The drone is never cut off by fast playing or drums.
- With FluidSynth, quarter tones survive the pitch wheel, a new note never retunes another, and drums are heard again.
- Accordion and Harmonium are exactly in tune.
- The effect presets change the sound. They were announced and never applied.
- The sound is designed to come back when a device disappears.

### Fixed: maqam and rhythm

- Every maqam is announced by its own name; Suzidil and Shadd Araban are no longer called Hijazkar.
- Phrases, taqsim, practice and jam along start on the maqam's real tonic, also when it is half-flat or transposed.
- The descriptions of Sikah, Saba, Athar Kurd and Mahur name their real ajnas and families.

### Fixed: plug-ins

- 32-bit VST2 plug-ins load again on 64-bit NVDA.
- Keys never wait for a plug-in. Before, one key could hold NVDA for up to two seconds.
- Quarter tones are right on plug-ins with the usual bend range of two semitones; they were almost flattened out.
- Names, units and values of controls are read correctly, and stopping all sound really silences a plug-in.

### Fixed: recordings, layers and MIDI keyboards

- Layers keep their instrument, Percussion Kit included, and repeat on the beat.
- Recordings with drums or several instruments can be exported and edited.
- What you play on a MIDI keyboard is recorded, layered and used in practice, and unplugging it leaves no note ringing.
- Closing one dialog no longer turns the keys into notes under the next one.

### Fixed: files

- Quarter tones survive MIDI, MusicXML, ABC and .mqm in both directions, chords included.
- MusicXML has real bars, ties, chords, voices and half-flat signs. ABC understands key signatures, ties, triplets and voices.
- Damaged MIDI files open as far as they can be read.
- Exported sound follows the tempo of the piece; it was always rendered at 120.
- Transposing and retuning leave drums alone.

### Fixed: windows, menus and practice

- The menus can be opened with Alt and their letter, and are translated; they were in English in every language.
- Every field of "Add a note" is read with its own name, and added notes follow one another.
- The layer editor never throws edited text away, and offers to save before it closes.
- Bracket, comma, full stop, plus and minus work in the note editor on an Arabic keyboard layout.
- The scale-degree game named every degree one too low. The games no longer offer two answers that sound the same.
- The web page has the same maqamat, ajnas and rhythms as the add-on.

### Known limits

- Version 4.0 was tested with NVDA on Windows computers without a real sound card. Microphones, audio interfaces, Bluetooth, and unplugging a device while playing were not tested on real equipment before the release.
- A MIDI keyboard cannot yet record directly into the studio. Record on the live keyboard and import the recording.
- There is no ASIO. The short queue of Windows itself is used.
- Some plug-ins play quarter tones only one note at a time.
- Korg and Yamaha do not publish their file formats. Sounds that need the recordings inside the keyboard cannot play here, filters and effects of the original are not carried over, and files of newer models may not open.
- The live effect presets do not reach a SoundFont while FluidSynth plays it.

### For developers

- The engine is C++17, built for 64 and 32 bit; see `engine/README.md`.
- `build.py` packs everything that belongs into the add-on, gives the same file every time, and refuses to build when something is missing. The earlier script left out the native libraries.
- The key tables of the manual are made from the command tables by `tools/keytables.py`, and a test keeps them up to date.
- LICENSE is the licence of the project; every other place now says the same.

## 3.9.3

- **SFZ sample instruments.** Load a free SFZ instrument (oud, qanun, ney and many others ship in this format) and play it straight from the maqam keyboard, with exact quarter tones. Press NVDA+Alt+Shift+Z to choose a file. Velocity layers, key ranges, tuning, looping and panning are all honoured, and the pitch wheel works. DecentSampler (.dspreset) instruments load the same way.

## 3.9.2

- **The SoundFont drone stays steady under fast playing.** The ison is now protected from voice-stealing, so playing quarter-tones (or busy passages) no longer makes the drone flutter or drop out.
- **NVDA+Alt command chords work again.** NVDA+Alt+M, +O, +L, +N and the other NVDA+Alt shortcuts now fire cleanly while the musical keyboard is on; capturing bare Alt for the half-flat accidental no longer swallows them.
- **Seven more maqamat and new rhythmic cycles** — see below.
- **Export the current maqam as a Scala tuning** (.scl / .kbm) to use it in other synths and DAWs.
- **A taqsim outline generator** that sketches an improvisation path through the current maqam's resting notes and range.

## 3.9.1

- **Held notes and the drone stay in tune.** A new note is now placed on a free voice, so it can never re-tune a note that is still sounding — the drone (and any sustained note) no longer drifts in pitch while you play.
- **Half-flat after a flat is reliable.** If a Shift (flat) key release is missed while you then hold Alt (half-flat), the accidental now follows whichever you pressed most recently, so a half-flat no longer occasionally sounds as a flat.
- **All instruments in a multi-instrument plug-in are listed** under Instrument presets, so you can reach every sound a plug-in contains.

## 3.9

A round of fixes to VST instruments and the playing keys, from real use.

- **Correct microtones on VST instruments.** Each note now plays on its own voice, so a quarter tone (like Rast's half-flat third) is held independently of the other notes and no longer collapses to the plain pitch.
- **Much lower latency.** The audio buffers are now set small, so VST notes sound promptly instead of lagging.
- **Reverb that actually works.** A real reverb is applied to the instrument's output (through BASS), so it works even when the plug-in has no reverb of its own. Find it under Native audio, "Reverb and mix", along with volume and pan.
- **The pitch wheel reaches VST instruments** now too, combined correctly with each note's own tuning, and the bend amount in semitones is announced again when you start a bend.
- **Playing keys no longer leak to Windows.** The arrow keys and the bare Alt (half-flat) key are fully captured while the keyboard is on, so they no longer move items on the desktop or open the menu bar of the focused window.

## 3.8

The 32-bit pieces are now bundled, so 32-bit VST instruments work out of the box on both 32-bit and 64-bit NVDA — nothing to download or install.

- **32-bit BASS libraries bundled** in the `native32` folder (bass, bassmidi, bass_vst), all verified 32-bit with matching symbols.
- **32-bit embeddable Python 3.13 bundled** in the `python32` folder, so on 64-bit NVDA the 32-bit helper runs without any Python installation. On 32-bit NVDA it isn't needed.
- Load a 32-bit instrument (like an oud plug-in) and it plays straight from the maqam keyboard, with exact quarter tones, the same as a 64-bit one.

## 3.7

32-bit VST plug-ins can now work on 64-bit NVDA too, with nothing for the user to install beyond dropping in a small free download.

- **Bundled 32-bit Python option.** Place the official 32-bit "Windows embeddable package" from python.org into the add-on's `python32` folder, and Maqamusic uses it to run the 32-bit helper — so 32-bit plug-ins load on 64-bit NVDA 2026.1+ without installing Python anywhere. On 32-bit NVDA (2025.x) this isn't needed at all; NVDA's own Python already serves. See the readme in the python32 folder for the one download to drop in.
- The interpreter is discovered automatically whether you unzip it directly into python32 or into a subfolder there.
- Python's licence (PSF, permissive) is noted in THIRD_PARTY_LICENSES.txt.

## 3.6

32-bit VST plug-ins now work — the large world of older oriental-instrument plug-ins that only ship as 32-bit.

- **32-bit plug-ins load through a 32-bit helper.** A 64-bit program cannot load a 32-bit plug-in, so Maqamusic detects each plug-in's architecture and runs 32-bit ones in a separate 32-bit helper process. Everything — playing, presets, controls, effects — works the same way, whichever architecture the plug-in is.
- **No separate Python needed on 32-bit NVDA.** On NVDA 2025.x (which is 32-bit), NVDA's own bundled Python is already 32-bit, so once the 32-bit BASS libraries are in place, 32-bit plug-ins simply work — nothing else to install. On 64-bit NVDA 2026.1+, you can either run Maqamusic on 32-bit NVDA for those plug-ins, or point Maqamusic at a 32-bit python.exe.
- **Automatic routing.** Load any plug-in and Maqamusic works out its architecture and sends it to the right helper, telling you plainly if it can't (for example a 64-bit plug-in on 32-bit NVDA).
- The 32-bit BASS libraries live in a `native32` folder and install the same easy way as the 64-bit ones, from the setup menu.
- All new text is available in Arabic as well as English.

## 3.5

The native audio side is now a first-class part of Maqamusic: real VST instruments and effects work end to end, and MIDI playback through FluidSynth is properly balanced.

- **VST instruments really play now.** The VST engine was rewritten against the real BASS_VST interface. Load an instrument and play it straight from the maqam keyboard — with exact quarter tones, because each note carries its own micro-tuning. Presets, per-plugin controls (as readable text, never a mouse-only window), volume and pan are all exposed.
- **Open a single plug-in file.** Alongside scanning a whole folder, you can now browse to and open exactly one `.dll` or `.vst3`. Maqamusic works out whether it is an instrument or an effect and does the right thing with it.
- **An effects chain, like a DAW.** Add VST effects in front of the sound — EQ, reverb, compressor, whatever you have — then edit, bypass or remove each one from a simple list. Every control is readable text.
- **Balanced MIDI through FluidSynth.** Previously every instrument in a MIDI file came out at the same level. Now each General MIDI instrument is balanced the way a mixing engineer would — a flute sits above a trumpet in level, velocity still shapes every note — using the same table the built-in engine uses, so both engines sound consistent.
- **The libraries travel with the add-on.** FluidSynth and BASS ship inside Maqamusic, so nothing needs downloading. See the licence notes below and in THIRD_PARTY_LICENSES.txt.
- **Licence updated.** Because the bundled BASS libraries are free for non-commercial use, the packaged add-on as a whole is offered on those terms; the author's own code remains his to license otherwise. Full details in LICENSE.
- Everything new is available in Arabic as well as English.

## 3.4

This release turns the optional native libraries from a side feature into something that quietly improves everything, and makes installing them and finding VST instruments genuinely easy.

- **FluidSynth now powers ordinary SoundFont playback.** When FluidSynth is installed, Maqamusic uses it as the engine behind the normal SoundFont path — play mode, the mixer and MIDI-file playback all gain FluidSynth's correct sample looping (goodbye loop-point click) and its instant, synth-applied master volume. Nothing changes in how you play; it simply sounds better and more stable. You can turn this off in settings to force the built-in engine.
- **One-step setup for the native libraries.** A new “Set up the native libraries” menu shows what is installed, opens the correct download pages, and — once you have downloaded the files — puts the DLLs in place for you, straight from your Downloads folder or a folder you choose. FluidSynth and BASS both install this way.
- **Browse free VST instruments.** A new “Browse free VST instruments to download” menu lists good, free instruments (Decent Sampler, Sforzando/SFZ, Spitfire LABS, Vital, Surge XT and more) with a plain description of each, and opens the download page you pick.
- **A tidy VST folder.** Downloaded plug-ins can be installed into Maqamusic's own `vst` folder, which the scanner now opens by default, so loading an instrument is usually one click.
- **Why the libraries are not bundled.** Maqamusic is GPL; BASS is proprietary and cannot be redistributed inside it, and FluidSynth's LGPL terms are met precisely by loading a DLL you can replace yourself. So Maqamusic makes installing them effortless instead of shipping them — and a distributor with the right to redistribute can simply drop the DLLs into the `native` folder.

## 3.3

Maqamusic is now a 64-bit add-on for NVDA 2026.1 and later, and can use real external audio libraries.

- **64-bit NVDA 2026.1 or later is now required.** Dropping the 32-bit case is what makes everything below possible: modern audio libraries can be used directly, without maintaining a second path for everything.
- **FluidSynth support.** If you install the free, open-source FluidSynth library, Maqamusic will use it for SoundFont playback. FluidSynth has been the reference SoundFont synthesizer for twenty years, and it brings correct, well-tested sample looping, a master volume that reliably affects everything, and enough speed that polyphony stops being a concern.
- **Quarter tones through FluidSynth are exact.** Each note is placed by pitch bend computed in cents; across the whole bend range the worst error is about one hundredth of a cent, which is far below anything audible.
- **A guide to free SoundFonts**, including Arabic and Turkish instrument sets with oud, qanun, ney and saz - so the add-on can sound like real instruments rather than synthesised approximations. Maqamusic downloads and bundles nothing; it tells you where to look and what each licence allows.
- **Everything remains optional.** Without FluidSynth or the BASS libraries, Maqamusic works exactly as before with its own built-in engine.

## 3.2

The studio release: a real effects rack, and optional support for VST plug-ins.

- **A proper effects rack.** Maqamusic now has real studio effects, written as honest signal processing rather than labels on a volume knob: a parametric equaliser (low shelf, two sweepable bells, high shelf, plus high-pass and low-pass), a compressor with attack, release and a soft knee, a true brickwall limiter, a noise gate, a delay whose repeats darken as they fade, chorus, flanger, phaser, saturation (warm, hard, wave-folding or bit-crushed), tremolo, auto-pan and a stereo widener.
- **The equaliser is finally applied.** The mixer has always been able to store an EQ curve, but until now nothing ever filtered a single sample with it — the setting was remembered and then ignored. It now shapes the sound for real, on playback and on export.
- **Ten ready-made effect presets**, named for what they do rather than for the knobs they move: Warm oud, Breathy ney, Big qanun, Takht ensemble, Tight percussion, Old radio, Cassette, Cavern, Psychedelic and Master polish. Press NVDA+Alt+Shift+F, or use Studio, Effects and plug-ins.
- **The effect chain can be read out.** Rather than reciting numbers, Maqamusic describes the sound: "Equaliser: bass up 3, treble down 2; Compressor: 3 to 1 over minus 18 dB; Delay: 180 milliseconds."
- **Optional VST plug-in support.** If you install the free BASS libraries, Maqamusic can load VST instruments and effects. Press NVDA+Alt+Shift+V for setup instructions and to scan your plug-in folder. This is entirely optional — nothing else changes if you don't.
- **Plug-in controls are readable.** A VST's own window is drawn graphics and is usually invisible to a screen reader. Maqamusic lists the plug-in's controls as ordinary text with their values, so you can read them and type new ones — the parts of a plug-in that are normally unreachable become completely usable.
- **Plug-ins cannot crash NVDA.** Native code runs in a separate process, so a badly behaved plug-in takes down only that helper — never the screen reader. If it crashes or hangs, Maqamusic notices, says so, and carries on with its own engine. This also means 32-bit plug-ins work under 64-bit NVDA.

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

---

*The versions below are older than this public repository. Their notes are kept as the manual had them.*

## 3.0 Public Beta 5

Beta 5 fixes the practice games and adds a maqam-comparison tool, a credits section and a licence.

- **The ear-training games now work correctly.** Two bugs were fixed: the interval game could offer a question whose right answer wasn't among the choices, and the call-and-response game mis-scored a played tonic against the octave. Both are resolved, and the games were stress-tested across every mode.
- **Compare two maqamat.** A new theory command (in the Learn menu) compares the current maqam with another you pick and tells you, tone by tone, which scale degrees they share, where they differ and by how much, and whether they share a lower or upper jins — a precise way to hear what turns one maqam into another. It states only facts about the notes.
- **Credits and licence.** The readme now credits the sources of the music theory, and the add-on includes a LICENSE file (GNU GPL v2, the NVDA add-on convention).
- **Lower latency for live playing on the SoundFont engine.** The SoundFont engine now responds noticeably faster when you play the keyboard — the delay before a note sounds is about half what it was — while keeping enough buffered audio that held notes stay smooth and heavy multi-track MIDI files (which get a deeper buffer automatically) play without breaking up.
- **Optional WASAPI output.** On newer versions of NVDA the SoundFont engine can output through WASAPI (NVDA's modern sound system), which can lower latency further and follows NVDA's chosen output device. Turn it on in the Maqamusic settings; it falls back to the classic output automatically if WASAPI isn't available.
- **Smoother file playback.** The MIDI, MusicXML and ABC players now schedule their notes more precisely — waiting exactly until the next note instead of waking in fixed steps, and starting the notes of a chord together in one batch. This tightens timing and leaves more room for the sound engine, so files play with less lag and glitching on both the built-in and SoundFont engines. (MusicXML and ABC files already open and play directly, just like MIDI.) All the tracks of a file stay tightly in sync: notes that share a moment start together with no channel lagging behind, and the SoundFont engine now warms up each instrument the instant before playback so the opening chord is perfectly aligned even with a large soundfont.
- **Better percussion and instruments for real Arabic MIDI files.** After studying a large collection of Arabic MIDI files, several percussion sounds that those files use — but that fell back to a generic click before — now have proper drum timbres on both engines, so the rhythm tracks sound right. Files that use a koto or shamisen as a stand-in for the qanun now play through the add-on's qanun. And the MIDI reader now honours a file's declared pitch-bend range, so wide expressive slides land on the correct pitch instead of being under-bent.
- **Track volume, expression and stereo are now respected.** The MIDI reader now reads each track's volume (CC7), expression (CC11) and pan (CC10), so a file plays with the balance and left-to-right image its author intended, instead of every track at full volume and dead centre. The hi-hat now chokes correctly on the SoundFont engine too — a closed hi-hat cuts off the ringing open hi-hat, as on a real kit (the same applies to triangle, cuica, whistle, guiro and surdo pairs).
- **Correct volume mix and true stereo for MIDI files.** Two things that made every track sound the same are fixed. First, the built-in engine now plays each note at the loudness its velocity (and the file's volume and expression settings) call for, so a quiet accompaniment sits under a loud lead instead of everything blaring at once — matching how a normal media player balances a file. Second, each track now plays in the part of the stereo image it was authored for, kept per track so two tracks sharing an instrument but panned to opposite sides both keep their place. The built-in engine also gained a true-stereo option that widens its sound across both channels (on by default, toggleable in settings).
- **More SoundFont-engine MIDI features (closer to a full GM/GS player).** The engine now honours the sustain (damper) and soft pedals, all-notes-off and all-sound-off messages, track volume, expression and pan, the universal master-volume message, and a soundfont's own low-pass filter (which gives instruments their warm, rounded tone instead of a raw buzz), and it chokes the hi-hat correctly — on top of the pitch-bend range, velocity layers, reverb and per-note instruments it already had. It now covers the full set of features a standard media player's MIDI synth provides, and then some.

## 3.0 Public Beta 4

Beta 4 widens what the add-on can open, adds interactive practice and a jam-along mode, fills in the menus so nothing needs a memorised shortcut, and clears out odds and ends.

- **A classic menu bar.** The menu (NVDA+Alt+M) is now a standard Windows menu bar: Left and Right move between the top menus, Up and Down through a menu's items, Right opens a submenu and Left closes it, Enter runs an item and Escape closes — the navigation you already know.
- **Ornamented rhythms.** Every iqa' can now be played in an ornamented form that fills the spaces between the main dum and tak strokes with soft finger taps, the way a real percussionist decorates the cycle. It is toggleable in the Maqamusic settings, from the menu, or with its own command, and is off by default. The built-in engine now plays the rhythm with the same real drum sounds as the rest of the add-on — a proper deep dum and a crisp tak — rather than a plain beep.
- **Interactive practice and ear training.** A new set of spoken, keyboard-driven games (NVDA+Alt+B, or the Theory menu) trains the maqam ear: recognise the maqam, name intervals (including the neutral three-quarter-tone ones), name the scale degree, recognise the jins, hear which note is the quarter tone, and call-and-response where you play a phrase back and Maqamusic tells you how close you were. It keeps score, tracks your streak, and gets harder as you improve.
- **Jam along.** NVDA+Shift+U loops the selected rhythm as percussion with a drone in the current maqam, so you can improvise over a real groove. Press again to stop.
- **Open, play and convert any of three formats.** NVDA+Alt+O now opens not just MIDI but also MusicXML (including compressed `.mxl`) and ABC notation files — and any of the three can be exported to any of the others, or to MIDI, so the add-on doubles as a small format converter. NVDA+Alt+G opens the window that fits the file: the MIDI tools for a MIDI file, the note editor for MusicXML or ABC.
- **Everything is in the menu.** The menu bar (NVDA+Alt+M) now reaches every feature — maqam, jins, rhythm and instrument selection; octave, transpose, tempo and volume; recording, presets, layers, mixer, arrangement, the note editor, the theory guide and every transform — so if you would rather not memorise shortcuts, you can do everything from there, and each item shows its shortcut beside it.
- **More ways to reshape a recording.** New studio commands (in the Studio menu) invert the melody, add a harmony a third above, add an echo, and change the tempo to a number of beats per minute you type.
- **Tidier.** The F1 command reference no longer lists each shortcut twice, and some unused code was removed.
- **Real drum sounds, and no more overload from the beat.** When you use a full General MIDI soundfont (one with a drum kit on bank 128, such as FluidR3), each percussion sound now plays its own real sample — the kick, snare, hi-hat, tambourine and cymbals are all distinct — instead of every drum sounding the same. And percussion now has its own voice budget, so a busy drum track can never crowd out the melodic instruments: a sustained piano or guitar keeps playing cleanly underneath a dense beat instead of breaking up. The built-in engine now plays MIDI percussion too — as proper short drum hits (a thump for kicks, noise for snares and hi-hats, a wash for cymbals) instead of leaving a continuous tone ringing. The SoundFont engine was also tuned for steadier playback on a wider range of computers (a faster mixing path for held notes and a more conservative voice limit), though on slower machines the lighter built-in engine still plays the most smoothly.

## 3.0 Public Beta 3

Beta 3 makes the version 3.0 studio deeper and more robust: a real maqam theory guide, dedicated tool windows with their own simple keys, a much richer MIDI toolbox, and stronger, safer analysis under the hood.

- **Tools in their own windows — simpler keys.** The heavier tools now open in their own window, where they use plain single keys (no modifier chords) because the window owns the keyboard while it is open; Escape always closes it. This keeps everyday shortcuts uncrowded.
  - NVDA+Alt+N opens the **note editor window**: Up and Down move between notes (each plays and is read), Right and Left change pitch, the bracket keys tune quarter tones, plus and minus change loudness, full stop and comma change length, I inserts, D duplicates, Delete deletes, Z and Y undo and redo, and H reads the keys.
  - NVDA+Alt+G opens the **MIDI tools window**: Space plays or stops, Right and Left step through the files in the folder, L loops, and single keys run transforms (T transpose, R retune, Q quantize, S swing, U humanize, O drone, V reverse), while M merges tracks, C splits by channel, and the number keys isolate a track.
- **A maqam theory guide.** Ask about the maqam you have selected: NVDA+Alt+K describes it (its family and its lower and upper ajnas), NVDA+Alt+H gives its traditional character and mood (Rast: pride and soundness; Bayati: vitality and joy; Saba: sadness; Hijaz: the distant desert), NVDA+Alt+V names each interval of its scale, NVDA+Alt+F lists the maqams in its family, NVDA+Alt+W suggests maqams you can modulate to (favouring its own family and shared ajnas), and NVDA+Alt+Y plays a characteristic phrase (sayr) that follows the maqam's documented melodic direction — ascending maqams rise to the ghammaz and octave, while Saba and the Sikah family unwind from above. The ajnas, families and moods follow established references (maqamworld, Abu Shumays's *Inside Arabic Music*, and the standard quarter-tone descriptions).
- **A richer MIDI toolbox.** A loaded MIDI file can now be examined and reshaped track by track: describe every track (instrument, range, note count), isolate or mute a track, change a track's instrument, merge all tracks into one, or split a track into one part per channel. NVDA+Alt+Q describes the whole piece — its pitch range, length, how many notes play at once, and how many use quarter tones.
- **More ways to shape a recording.** Beyond quantize, swing and humanize: NVDA+Shift+J makes it smooth and connected (legato), NVDA+Shift+C makes it short and detached (staccato), NVDA+Shift+V reverses it (retrograde), and from the Studio menu you can add a crescendo or diminuendo, or even out the loud and soft notes.
- **Stronger, safer under the hood.** The maqam analysis is more accurate — it now weighs which notes behave like the tonic (maqam melodies begin and end on it) and the colour of the third degree, and the report describes the maqam's structure. Every MIDI file is checked and repaired on opening (out-of-range notes are corrected, empty notes dropped, a sensible tempo ensured), so unusual files can't misbehave.
- **True multi-instrument polyphony, with exact instruments.** When a multi-instrument piece plays, each note sounds with its own original General MIDI instrument — a trumpet part stays a trumpet, never an approximation — and overlapping parts no longer interfere. By default MIDI files now play through the SoundFont engine (which holds all 128 GM instruments and selects the precise one, with velocity layers, per note), so a file plays the way a normal MIDI player would, with its instruments and its exact rhythm untouched — while your selected engine (built-in or otherwise) still drives the keyboard itself. This can be turned off in Settings if you prefer MIDI files to use your selected engine. Playback was also made smoother: a deeper audio buffer absorbs momentary load so dense files play cleanly without glitching, and the SoundFont voice handling never cuts off a note that is still sounding.
- **Multi-channel MIDI files are read correctly.** Many MIDI files (especially single-track "type 0" files) pack a whole ensemble — each instrument on its own channel, drums on channel 10 — into one track. These are now split into a separate part per channel, each keeping the exact instrument the file assigns it and the drum channel sounding as real percussion. Previously the whole file collapsed onto a single instrument with the drums voiced as melodic notes, which both sounded wrong and, because the drum notes piled up as sustained voices, caused the playback to lag after a few seconds. With each part on its own voice and the drums playing as short hits, a busy Arabic arrangement now plays with its real instruments, its real rhythm, and without the build-up that caused the lag.
- **Layers lock together.** When you overdub a new layer over your earlier ones, the recording clock is aligned to the exact instant the earlier layers begin sounding, so the layers line up with no drift between them.
- **Effects replace instead of stacking, and never overlap.** Adding a drone now replaces any existing drone rather than piling a second and third on top, and the drone key in the MIDI tools window toggles it on and off. Re-applying any effect (or pressing play again) now stops the previous playback first, so two performances can no longer sound over each other.

## 3.0 Public Beta 2

Beta 2 builds on the studio with practice and editing tools drawn from what makes mainstream music software work for blind musicians, plus fixes from Beta 1 feedback.

- **A spoken note editor.** Move through the notes of your recording — or any loaded MIDI file — one at a time and reshape each. Each note plays and is read aloud (its name, length and beat) as you land on it.
  - Move with NVDA+Ctrl+Alt+N / B (next / previous), jump to the first or last note with NVDA+Ctrl+Alt+Home / End, and ask where you are with NVDA+Shift+Q.
  - Change pitch a semitone with NVDA+Ctrl+Alt+I / K; tune to maqam quarter tones with NVDA+Ctrl+Alt+V (quarter-flat) / Y (quarter-sharp), or back to natural with NVDA+Ctrl+Alt+C.
  - Make a note longer or shorter (NVDA+Ctrl+Alt+L / O), louder or quieter (NVDA+Ctrl+Alt+U / J), nudge it earlier or later (NVDA+Ctrl+Alt+R / T, by the grid you choose with NVDA+Shift+G), delete it (NVDA+Ctrl+Alt+X) or insert one (NVDA+Ctrl+Alt+Insert).
  - Every edit can be undone with NVDA+Ctrl+Alt+Z and redone with NVDA+Shift+Z. Edits are kept, so you can play or export the result.
- **Tap tempo.** Tap NVDA+Shift+T a few times in rhythm and the tempo is set to your tapping — the quickest way to dial in a speed without typing a number.
- **Looping.** NVDA+Alt+J turns looping on or off, so a loaded MIDI file or a played piece repeats continuously — ideal for practising along with a phrase.
- **More ways to shape a recording (or a loaded MIDI file).**
  - NVDA+Ctrl+Alt+Q quantizes — snaps your notes to the beat for a tight, even feel.
  - NVDA+Ctrl+Alt+W adds a swing feel; NVDA+Ctrl+Alt+H humanizes (subtle, natural variation in timing and loudness).
  - NVDA+Ctrl+Alt+D lays a held drone (ison) on the tonic under the whole piece, the way a tanbura underpins maqam music.
  - Like transpose and retune, these work on a loaded MIDI file too, and the edits build up.
- **Stereo panning is now heard.** The mixer's pan control places each layer across the stereo image for real, not just on paper: when you play the mix, each instrument sits where you panned it. The whole sound engine — built-in and SoundFont — now carries per-voice stereo position.
- **Fixes carried in from Beta 1 feedback.** Stopping now stops a playing MIDI file or layer stack (not just the live keyboard); the Open and Save file browsers no longer swallow your keystrokes; multi-instrument MIDI files no longer glitch during playback; each recorded layer keeps its own instrument; and an opened MIDI file stays loaded for editing while only its sound plays.

## 3.0 Public Beta 1

This is the largest release so far: it opens up the “studio” layer that has been quietly built up over many versions, turning Maqamusic from a maqam instrument into a small but real production tool — while keeping everything that made the instrument itself work. Because it is a public beta, the studio features are switched on for everyone to try, but they are new and will keep improving.

- **Layering (multi-track overdub).**
  - Build a piece one part at a time. NVDA+Alt+L records a layer after a four-beat count-in; press it again to keep the layer. Each further layer plays the previous ones back so you can play along in time.
  - NVDA+Alt+P plays all layers together; NVDA+Alt+Z removes the last layer; NVDA+Alt+C clears them all; NVDA+Alt+Shift+L exports the whole stack as a multi-track MIDI file.
  - The tempo locks once the first layer is recorded, so all parts stay in sync, and a count-in keeps your entries in time.
  - Each layer keeps the instrument you had chosen when you recorded it, so a piece can mix voices — an oud on one layer, a ney on the next, a drum on a third — and they all play back, and export, with their own sounds.
- **MIDI files — a player you can edit with.**
  - Open any standard MIDI file with NVDA+Alt+O. Multi-instrument files play multi-timbrally — each track with its own General MIDI voice, drums on channel 10 as percussion. (You can choose in Settings whether a file starts playing the moment it opens, or waits for you to press play.)
  - The file has its own little player: NVDA+Alt+Space plays or stops it, and NVDA+Alt+, / NVDA+Alt+. step to the previous or next MIDI file in the same folder. NVDA+Alt+I describes the file and NVDA+Alt+S stops playback.
  - The open file stays loaded in the main keyboard, so you can *edit and examine it* while only the sound plays in the background — analyse its maqam, transpose it, retune it. Transpose and retune now change the loaded file for real, so edits build on each other, and you can re-export the result to MIDI, MusicXML or ABC. NVDA+Alt+U switches back to your own recording. So any MIDI file in the world can be analysed and reshaped, not just what you played.
  - Export your own recording as a standard MIDI file with NVDA+Alt+E. Quarter tones are preserved as pitch-bend, so maqam intonation survives the round trip.
- **Mixer, automation and arrangement (build a full piece).**
  - After recording layers, mix them: select a layer with NVDA+Ctrl+Alt+Down / Up, then set its volume with NVDA+Ctrl+Alt+PageUp / PageDown and its pan with NVDA+Ctrl+Alt+Left / Right.
  - Mute a layer with NVDA+Ctrl+Alt+M, solo one with NVDA+Ctrl+Alt+S, reset with NVDA+Ctrl+Alt+Backspace, and play the balanced mix with NVDA+Ctrl+Alt+P. Every step is spoken.
  - Fade a layer in or out over time with NVDA+Ctrl+Alt+F / G (clear with NVDA+Ctrl+Alt+Delete); the fade is applied whenever the mix plays.
  - Turn a short idea into a full take: NVDA+Ctrl+Alt+A plays your layers repeated into a longer piece, NVDA+Ctrl+Alt+= / - set how many repeats, and NVDA+Ctrl+Alt+E exports the repeated piece as MIDI.
  - This brings the mixing console, automation and arrangement models to life through the note path: faders, mutes, solos, fades and stereo pan are all heard. (EQ is tracked in the model but its shaping isn't applied through this path yet.)
- **Sheet-music export.**
  - Export your recording as a **MusicXML** score with NVDA+Alt+X, ready to open in MuseScore, Finale, Sibelius and other notation software.
  - Export as **ABC notation** with NVDA+Alt+A, a compact text format for traditional tunes.
  - Microtones (half-flats and the rest) are written using each format’s own microtonal accidentals.
- **Maqam analysis.**
  - NVDA+Alt+D analyses your recording and names the maqam it most resembles, with its tonic, a confidence estimate, and the next most likely candidates.
  - It compares how long you dwell on each pitch against every known maqam’s scale. It is an honest best guess from the notes alone — it does not yet account for melodic direction or phrasing — so it is offered as a study aid, not a verdict.
- **Transforms.**
  - NVDA+Alt+T transposes the whole recording by a number of semitones you type, and plays the result.
  - NVDA+Alt+R retunes the recording onto the current maqam, snapping every note to the nearest correct degree — quarter tones included — to pull a loosely played or equal-tempered line into proper intonation.
- **Menus.** The keyboard’s menu (NVDA+Alt+M) gains a **Layers** submenu and a **Studio** submenu gathering the new analysis and transform commands, and the File menu now offers the MIDI, MusicXML and ABC exports directly.
- **Everything from before, intact.**
  - All twenty-one maqamat with exact quarter tones, live compound-maqam building by swapping the lower and upper jins, thirty-two instruments, three sound engines (built-in, SoundFont and WebAudio), flat and half-flat accidentals, the spring-loaded pitch wheel, drone, metronome, and the thirty-plus rhythmic cycles with the rhythm picker (NVDA+Shift+Y) and beat reader (NVDA+Shift+B).
  - The keyboard-capture system that makes every shortcut work — overriding conflicting NVDA or third-party shortcuts while the keyboard is on, with both left and right Control, Shift and Alt, and with Insert, the numpad zero, or CapsLock as the NVDA key — is unchanged and underpins the new NVDA+Alt commands too.
- **Under the hood.** The 3.0 studio is built on a set of tested, engine-independent models — a score with full quarter-tone support, MIDI and notation readers and writers, a maqam analyser, musical transforms, a mixing console, parameter automation, and a clip/section arrangement model — so the features above rest on solid foundations and there is room to grow.
- **Fixes in this beta.**
  - Stopping now stops everything: pressing the stop key, panic, leaving play mode, or turning the add-on off all silence a playing MIDI file or layer stack, not just the live keyboard.
  - The Open and Save file browsers no longer swallow your keystrokes — you can type a filename and use the dialog normally while the keyboard is on.
  - Multi-instrument MIDI files no longer glitch during playback (the sound engine was rebuilding its instrument data on every note; it now remembers each instrument, which also makes playback lighter).

## 2.9.1

- Fixed the NVDA key when it is the numpad zero (with NumLock off). The shortcuts now work the same whether your NVDA key is Insert, the numpad zero, or CapsLock — and whichever Control, Shift or Alt you use, left or right. Typing the digit zero on the numpad (with NumLock on) is still just a zero, not the NVDA key.
- Fixed choosing from a list. In the maqam, instrument and rhythm choosers, pressing Enter or Choose now actually switches to the highlighted item. (The choice was being read before the list had returned it.)
- More groundwork for the future version 3.0 — the “studio” layer for serious producers (still not switched on): a mixing console model (per-track volume, pan, mute, solo, a three-band EQ and sends to shared reverb/delay busses), parameter automation (volume, pan and more drawn as curves that rise and fall over time, with linear, hold and smooth shapes), and a song arrangement model (reusable clips placed as regions on a timeline, grouped into sections like verse and chorus, with one-tap “repeat the chorus”). These join the score, notation, MIDI, analysis and transform tools already being prepared for 3.0.

## 2.9.0

- The add-on is now called **Maqamusic** (Arabic: مقاميوزك). The readme also gains a short guide to Arabic music — quarter tones, maqam, jins and the rhythmic cycles — for players coming from a Western background.
- Many more rhythms. The add-on now includes over thirty Arabic iqa‘at across their many time signatures — from the 2/4 Malfuf and Ayyub, through the 4/4 family (Maqsum, Baladi, Saidi, Wahda and more), the odd metres (5/8 Thurayya, 7/8 Dawr Hindi, 9/8 Aqsaq and Karsilama), the 10/8 Samai Thaqil and Jurjina, and on to the long Muwashah cycles (11/8 ‘Awis, 13/4 Murabba‘, 16/4 Mukhammas).
- New: choose a rhythm from a searchable list with NVDA+Shift+Y, just like the maqam and instrument lists — type the first letters to jump to a rhythm.
- New: NVDA+Shift+B reads out the beats of the current rhythm — every dum, tak and rest in turn — so you can learn a pattern by ear. The strokes are spoken in Arabic (dum, tak, es) when NVDA is set to Arabic.
- Corrected and refined the rhythm skeletons to match the standard references. In particular Samai Thaqil (10/8) is now dum, rest, rest, tak, rest, dum, rest, tak, rest, rest (the 3+2+2+3 grouping), and the 4/4 folk rhythms now place their strokes on the correct subdivisions. Each rhythm also plays at the right speed for its time signature.

## 2.8.5

- Fixed the right-hand modifier keys. The shortcuts now work with the right Control, right Shift and right Alt exactly as they do with the left ones. The cause was an internal check that, when tidying up held keys, asked Windows about the right-hand keys in a way it answers unreliably — so they were being dropped. It now asks in the reliable way, and a key held on either side is recognised the same. The bare accidental keys (Shift and Alt while playing) are unchanged, and nothing about the working shortcuts from the previous version was altered.

## 2.8.4

- Fixed the add-on's shortcuts so they work reliably and take priority. While the keyboard is on, the add-on now captures its command chords itself — matched by the physical key position, so they work on any keyboard layout — and runs them before NVDA does. This means NVDA-key shortcuts using Shift or Alt (the menu, the scale and jins announcements, the instrument and maqam lists, and the rest) now work the same as the Control ones did, whichever Shift or Alt key you use.
- While the keyboard is on, conflicting shortcuts from NVDA or other add-ons no longer fire — the add-on's own shortcuts win, and stray NVDA-key chords are held back — so the experience is the same whatever else you have installed. Turning the keyboard off restores everything immediately.
- The bare accidental keys are unaffected: Shift plays a note a half-step lower and Alt a quarter-step lower, exactly as before.

## 2.8.3

- Rebuilt how the add-on reads modifier keys, to fix shortcuts that were not working. The cause was that it relied on Windows' live key state inside the key hook, which is unreliable for keys NVDA holds — and it told left and right Shift (and left and right Alt) apart inconsistently. Now it tracks each modifier key itself, left and right variants separately, so NVDA-key shortcuts work the same whichever Shift or Alt you use, and the Alt commands (the menu and the instrument bank keys) work again.
- In the reference (help) window, the arrow keys no longer change the pitch bend range — they move through the window normally. The add-on now also steps aside for any dialog that has focus, as a safeguard.
- The key handling is fully fail-safe: any internal error hands the key straight to NVDA, so the add-on can never stop NVDA from speaking the keys you press.

## 2.8.2

- Reworked the Sikah family. Sikah is now the head of a family: its lower trichord (E-half-flat, F, G) stays fixed, and changing the upper jins on the third degree turns it into **Sikah** (Rast above), **Huzam** (Hijaz above), **Iraq** (Bayati above) or **Bastanigar** (Saba above). Use the upper-jins controls (Ctrl with the arrows) while Sikah is selected. Because of this, Huzam and Iraq are no longer separate entries in the maqam list — they live inside Sikah now — which keeps the list at twenty-one maqamat. **Bayati Husseini** remains in the list.

## 2.8.1

- Fixed the keyboard handling thoroughly. After version 2.8 the musical keys had gone silent; then certain shortcuts (NVDA together with Shift and a key, and some Alt combinations) were heard as notes instead of running their command. The add-on now recognises the NVDA key reliably — whether it is Insert, the numpad Insert, or CapsLock — so all those shortcuts work again, and the plain note keys still sound.
- The pitch wheel now bends only when an arrow is pressed on its own. If you hold an arrow as part of a shortcut or a selection (with Shift, Alt, Ctrl or the NVDA key), it no longer bends.
- In the reference window and the instrument and maqam lists, the arrow keys now move through the window as usual instead of bending the pitch.
- Made the key handling fail-safe: if anything ever goes wrong inside it, the keystroke is handed straight to NVDA. A problem in the add-on can no longer stop NVDA from speaking the keys you press.
- New: add-on messages now interrupt speech by default, so the latest one is heard at once rather than waiting behind older speech. This can be turned off in NVDA Settings, under the Maqam Keyboard category.
- Corrected several maqams. **Bayati Shuri** and Qarjighar (Karjighar) are the same maqam — a Bayati lower jins with a Hijaz jins above — so there is now one, not two. **Nairuz** is built from Rast plus Bayati (not Rast plus Kurd). Added the **Iraq** maqam: the Sikah lower trichord (E-half-flat, F, G) continuing A-half-flat, B-flat, C, D — close to Huzam but with a Bayati colour above instead of Hijaz. Added **Bayati Husseini**: a Bayati jins on the tonic joined at the fifth to a second Bayati jins, giving the characteristic Husseini sound.
- More groundwork for the future version 3.0 (still not switched on): a new set of musical tools that can retune a whole performance onto a chosen maqam — adding the right quarter tones automatically — and transpose within a mode, quantise, humanise, add a drone, and build simple harmonies. These join the maqam-detection and full MIDI-player work already under way, all being readied for public testing when 3.0 arrives.

## 2.8.0

- New: a **pitch wheel**, like the one on an oriental keyboard. While playing, hold the Right or Left arrow to bend the sounding notes up or down; let go and the pitch springs smoothly back to centre. A quick tap of either arrow instead gives a short vibrato, for ornamentation. The Up and Down arrows widen or narrow how far a full bend reaches, and the range and step are also in the settings. It works in both the built-in and SoundFont engines.
- Fixed an input problem where, with certain NVDA setups, holding the NVDA key together with Shift and another key could be heard as a note instead of running the command. The add-on now recognises the NVDA key whether it is Insert or CapsLock, so those shortcuts work again.
- Continued building toward version 3.0 (still not switched on): the MIDI side grew into a full General-MIDI player that can sound every track of a file with its own instrument and route the drum channel to percussion, and there is new, experimental groundwork that analyses a piece and estimates its maqam — or the sequence of maqams if it modulates — from the notes. Sheet-music import and export (MusicXML and ABC) and the note editor continue to mature. All of this is being made correct and tested now so that version 3.0 can be opened for public testing when it is ready.

## 2.7.0

- New: a searchable **maqam list**. Press NVDA+Shift+O to open a list of all the maqams, type a number or the first letters of a name to jump, and press Enter to switch to it — the same quick picker the instrument list uses. Each maqam is shown with a short note on its character.
- New: three **presets**. Save your current setup — the maqam, the ajnas you have selected, the instrument, and the tempo — into a slot, and bring it all back later in one keypress. Useful when you return to the same setups often (for example, in teaching). Saving and recalling are available as commands you can assign keys to in NVDA's Input Gestures dialog.
- Continued groundwork for the future version 3.0 (a full accessible music producer with MIDI editing, multi-track layering, and sheet-music import and export). That machinery is being built and tested inside the add-on but is not switched on yet; this release stays focused on the live keyboard.

## 2.6.0

- The SoundFont engine is dramatically improved. Instruments that used to play on one side, or too quietly, or with the wrong tuning, now play correctly in full stereo at a healthy level. Sustained instruments hold properly via their loops, and — importantly — releasing a key now fades the note smoothly instead of cutting it off abruptly when sustain is on. The engine also has its own reverb. It is still experimental, but it is far more capable.
- New: a studio **echo** for the built-in engine — rhythmic stereo repeats that bounce left to right. Toggle it with NVDA+Ctrl+Shift+O, and set its amount and timing in the settings. Reverb and echo are mutually exclusive: turning one on turns the other off, so only one space effect runs at a time (this also keeps the sound smooth under load).
- Fixed: playing notes over a running rhythm no longer glitches, including with reverb or echo on. The reverb was made much more efficient and the audio mixer reworked so the rhythm, metronome, and your notes no longer interfere.
- Fixed: an input problem where, after a while, the musical keys could stop responding (or the wrong accidental sounded). Modifier keys are now read live from the system, which is immune to the stuck-key situation that caused it.
- Fixed: closing the add-on now cleans up more thoroughly — releasing its keyboard hook, its gesture bindings, and the system timer it raises — which avoids occasional sluggish typing afterwards and keeps shortcuts behaving after NVDA reloads add-ons.
- With the SoundFont engine, the drone, metronome, and rhythm now play through the SoundFont too, instead of the built-in sounds.
- New: an option to interrupt speech when switching instruments (on by default), so rapidly cycling through instruments feels snappy.
- New: a **panic** command, NVDA+Ctrl+Shift+X, stops all sound at once and clears any stuck notes.
- New (foundation): pressing NVDA+Alt+M opens a menu bar from which features can be reached. This is the first step toward a much larger version 3.0 that will add full MIDI file playback, recording, and editing, and sheet-music import and export.

## 2.5.0

- New: press NVDA+Shift+L to open an instrument list you can browse with the arrows, with first-character typing — type a number or letter to jump straight to it. With the SoundFont engine the list holds all 128 instruments.
- The MIDI keyboard is now full-featured: notes snap to the current maqam (including quarter tones; switchable in settings), and the sustain pedal, pitch-bend wheel, and program-change all work.
- NVDA+Alt+Down/Up jumps the instrument by ten, and NVDA+Shift+Down/Up by one, in both the built-in and SoundFont engines.

## 2.4.0

- New: a **SoundFont engine** that plays real recorded instrument samples for a more realistic sound, with no installation needed — the add-on includes a General MIDI SoundFont and plays it itself. It offers all 128 General MIDI instruments, full quarter-tone support, and you can load your own .sf2 files. Switch to it with NVDA+Shift+E or in the settings.
- New (experimental): you can play the keyboard from a **hardware MIDI keyboard**. Connect or disconnect with NVDA+Shift+K.
- The engine switch (NVDA+Shift+E) now cycles through all three engines: built-in, SoundFont, and WebAudio.

## 2.3.0

- The reverb is now in stereo and much more realistic. The left and right sides of the echo are different from each other, which gives a wide, spacious, almost-surrounding sound instead of a flat, doubled echo — close to the WebAudio version. The whole instrument output is now stereo.
- Warmer, more natural tone. The harmonics of each instrument are no longer all aligned at the same instant (which sounds buzzy and electronic); they are now spread out the way a real instrument's are, which keeps the same character but a rounder, less synthetic sound.
- Fast plucked runs are a little lighter still: notes that have faded to silence are now retired promptly instead of lingering.

## 2.2.0

- Fixed the lag on plucked and string instruments when gliding quickly across the keys. The sound engine now does much less work per note, and limits how many plucked notes ring at once (dropping the quietest, which is inaudible), so fast runs and glides stay smooth. Sustained instruments were already fast and are unchanged.
- More realistic sound. Bowed and wind instruments now have a gentle vibrato, and the note envelopes were refined, bringing the built-in engine closer to the WebAudio version while keeping it light.
- If you choose the enhanced WebAudio engine and the required Microsoft WebView2 runtime is not on your computer, the add-on now explains this clearly and offers to open the free download page, instead of just saying it could not start. The built-in engine still needs none of this and is recommended.
- Tidy-up: the documentation is now only inside the add-on's documentation folders (the duplicate copy in the add-on root was removed).

## 2.1.0

- New: an optional **enhanced WebAudio engine**. Switch to it in the settings or with NVDA+Shift+E. It opens the full WebAudio simulator inside a browser view embedded in NVDA (no separate browser window). It is experimental and **used at your own risk**: it needs a browser engine (WebView2) on the system, and if that is missing it will not open and will tell you to use the built-in engine. See the "Sound engines" section above.
- Both engines now use the same keyboard shortcuts — the same keys and mnemonics throughout. The enhanced engine uses the Ctrl family for the feature commands (e.g. Ctrl+D) because NVDA's own NVDA+… chords cannot reach a page; the built-in engine keeps its NVDA+Ctrl+… form. Notes, accidentals and the number row are identical in both.
- The enhanced engine gained the features the built-in one has — describe the maqam, play a phrase (sayr), random maqam, octave shift, play the scale, reverb, the announce commands, and an F1 command reference.
- The maqam corrections from the recent versions are now in the WebAudio engine too, so both engines agree. Two more scales, Mahur and Saba Zamzam, were tidied into correct fixed scales in both engines.

## 2.0.0

- Much lower latency, without glitches. The audio engine now runs at full quality (44.1 kHz). The delay between pressing a key and hearing it is greatly reduced, and the cause of the stuttering or glitching has been fixed: the audio thread now runs at high priority with a fine system timer, so it always refills the sound buffers in time.
- Fixed the clicking on the wind and bowed instruments that appeared in the previous version. Their brightness now changes smoothly instead of jumping, and sustained tones keep a steady tone colour, so they sound clean again.
- The accordion now has real free-reed mechanics: two reeds tuned slightly apart that beat together for the classic musette shimmer, plus a gentle bellows swell. The harmonium gained a touch of the same reed character.
- New: reverb. An optional sense of space (room reverberation) that you can turn on with NVDA+Ctrl+Shift+V or in the settings, where you can also set how much.
- The left and right bracket keys are once more used only for playing the top octave. Browsing saved recordings has moved to F8 and F9 (or NVDA+Ctrl+Comma and NVDA+Ctrl+Period).
- The numeric settings (tempo, volumes, transpose, octave, concert pitch, reverb amount) are now number boxes that NVDA reads with their name and value, instead of sliders that were announced as a bare number.
- New: describe the current maqam — its family and character — with NVDA+Shift+I.
- New: play a characteristic phrase (sayr) that traces the typical melodic path of the maqam with NVDA+Ctrl+Shift+P.
- New: jump to a random maqam for practice and discovery with NVDA+Ctrl+Shift+G.
- New: adjustable concert pitch (A4 from 415 to 466 Hz, default 440) in the settings, so you can match other instruments or recordings.

## 1.9.0

- The recording commands now work reliably. The save, browse, load, delete, record, play and clear actions are available as plain keys while playing — [ and ] step through saved recordings, and F2 to F7 handle record, play, save, load, delete and clear — so they no longer clash with NVDA's own shortcuts. The NVDA+Ctrl combinations still work too.
- Fixed the F1 reference window so it can always be closed: it now uses a list you move through with the arrow keys, Tab reaches the Copy and Close buttons, and Escape (or Close) always shuts it.
- Corrected Maqam Saba: it no longer has a Hijaz upper jins. It is now D, E half-flat, F, G flat, A, B flat, C (with D flat available in the upper octave).
- Maqam Shawq Afza is now distinct from Suznak: it is Jins Ajam plus Jins Hijaz on the fifth (a natural major third), whereas Suznak keeps the neutral third of Jins Rast.
- Fixed the sliders in NVDA's Settings panel so each one announces its name (tempo, master volume, transpose, octave, drone volume, rhythm volume) instead of just reading a number.

## 1.8.0

- Corrected several maqam scales to match the standard references: Huzam is now E half-flat, F, G, A flat, B, C, D; Saba's upper tetrachord is fixed (with the D flat in its upper octave); and Bayati Shuri / Qarjighar is now Jins Bayati plus Jins Hijaz. Sikah, Awj Ara and others now correctly sit on their quarter-tone tonic.
- Note names are now spoken in Arabic solfège (دو, ري, مي, فا, صول, لا, سي) when NVDA runs in Arabic, using the conventional flat (bemol) spellings.
- Fixed the hold pedal: it now actually keeps notes ringing after you release the key, and releases them when you turn the pedal off.
- The instruments are now clearly distinct from one another. Each has its own brightness that fades over time (so an oud darkens quickly while a qanun stays bright), giving the plucked strings their own character.
- Shift plus a number key now selects the second set of ten maqamat (so all twenty are reachable from the number row).
- F1 now opens a proper reference window: move through the commands line by line with the arrow keys, copy the whole list with the Copy button, and close with Escape or the Close button. The list is generated from the live commands, so it always stays complete and up to date.
- Improved the Arabic translation of musical terms (for example a correct word for the metronome), with the English term shown alongside where a literal Arabic rendering would be ambiguous (transpose, sustain, octave).

## 1.7.0

- Recordings can now be saved to disk and reloaded in later sessions. Save the current recording (NVDA+Ctrl+W), step through saved recordings (NVDA+Ctrl+. and NVDA+Ctrl+,, each announced with its note count and maqam), load one (NVDA+Ctrl+L), and delete one (NVDA+Ctrl+Delete).
- The NVDA settings panel gained many more options: default octave shift, separate drone and rhythm volumes, announcing "flat" and "half-flat" on accidental notes, interrupting speech on each note, speaking degree names while the scale plays, starting the drone automatically, and whether the maqam and instrument lists wrap around.
- All new commands and settings are translated to Arabic.

## 1.6.0

- Transpose is now done with the bare - and = keys while playing, and reset is the bare Backspace key — simpler and quicker than the old combinations.
- New: play the whole scale ascending and descending to hear the maqam (NVDA+Ctrl+P).
- New: play the tonic as a pitch reference (NVDA+Ctrl+K).
- New: shift the entire keyboard up or down an octave (NVDA+Ctrl+Up/Down), so you can reach low and high registers without transposing.
- New: master volume up and down while playing (NVDA+Ctrl+PageUp/PageDown).
- New: record your playing and play it back (NVDA+Ctrl+E to record, NVDA+Ctrl+Y to play, NVDA+Ctrl+Shift+E to clear) — useful for practising and capturing ideas.
- Completed the Arabic translation, including the settings panel and all new commands.

## 1.5.0

- Fixed wind and breath instruments (ney, kawala, flute, and similar) so they fade in with a soft, breathy onset and a gentle breath shimmer while held, instead of starting abruptly like a plucked string.
- Fixed a key-interception bug: combinations using the NVDA key, such as NVDA+Shift+R, are no longer heard as notes. The musical keyboard now only ever claims bare Shift or bare Alt (for flat and half-flat), so all NVDA commands reach their proper functions.
- The drone (NVDA+Ctrl+D) is now one continuous, steady ison that plays at all times until turned off, rather than being re-struck. It also retunes when you change maqam.

## 1.4.0

- Continuous instruments (ney, flute, strings, organ, and the like) now hold a single, smoothly looping tone while a key is held, instead of re-triggering the note. Releasing the key, or moving to another note, stops it.
- Fixed audio lag during fast playing and dense chords. The synthesis engine now uses cached wavetables, so each timbre's waveform is computed once and reused, which keeps playback smooth at full sound quality.
- Held continuous tones are released automatically when you change instrument or maqam, so notes never get stuck ringing.
- Operating-system key auto-repeat no longer machine-guns plucked notes.

## 1.3.0

- Fixed the bug where no sound came out at all on 64-bit NVDA. The Windows audio calls now declare their argument types, so pointers are no longer truncated. This was the cause of complete silence.
- The audio engine now verifies it is really producing sound on startup and falls back automatically to a simpler player if the real-time mixer cannot stream, so there is always audio.
- Added a sound-test command (NVDA+Ctrl+T) that plays a test note and says which audio engine is active.
- Corrected the developer's name in Arabic.

## 1.2.0

- Add-on commands now work only while play mode is on, so they never conflict with NVDA's own shortcuts or those of other add-ons.
- F1 while playing speaks a full keyboard and command summary.
- Fixed the sustain behaviour: every instrument now decays naturally with true overlapping polyphony, so notes no longer cut each other off.
- Full Arabic translation of the interface, and a bilingual readme (English and Arabic) served according to your NVDA language.
- Added a dedicated Maqam Keyboard category in NVDA's Settings dialog, with configurable defaults for maqam, instrument, rhythm, tempo, volume, transpose, and speech.
- Set the developer name to Riad Assoum.

## 1.1.0

- Added a stop command and a stop-and-exit command, and made Space and Escape stop sound while playing.
- Note speech is now off by default for quiet playing; turn it on while learning.
- Brought over more features from the web version: drone (ison), metronome, no-sustain (short-note) mode, and a hold pedal.
- Expanded to 32 instruments and added many more commands, including announce jins, announce instrument, announce rhythm, jump to first maqam, reset everything, and a spoken help summary.

## 1.0.0

- First release. A native NVDA add-on that turns the keyboard into a quarter-tone maqam instrument speaking through NVDA: 21 maqamat with exact quarter tones, the jins system for building compound maqamat live, 20 instruments, flat and half-flat accidentals, transpose, and dum-tak rhythm patterns. Audio synthesized internally with no external dependencies.
