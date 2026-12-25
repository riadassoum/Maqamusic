# -*- coding: utf-8 -*-
"""
menubar.py — accessible menu bar foundation (FOUNDATION for version 3.0).

The long-term plan is that pressing Alt inside the Maqam Keyboard opens a real
menu bar — File, Edit, Play, Instrument, Effects, MIDI, Sheet Music, Help — from
which every feature (present and future) is reachable by keyboard. This module
provides the data model for that menu structure and a simple wx menu builder, so
later versions can attach commands without re-architecting.

Design goals:
  * Pure structure + a builder; no hard dependency on the rest of the add-on.
  * Each menu item carries a label and a callable; the plugin supplies the
    callables, so the menu doesn't need to know how anything works.
  * Degrades safely: if wx isn't available (e.g. on a non-GUI sandbox), the
    structure is still usable and testable.

This is intentionally minimal for now — it defines the skeleton and a few real
entries wired to existing features — and leaves room for the File/MIDI/Sheet
menus to fill in as 3.0 approaches.
"""

# Translations: bind _() to this add-on's own catalogue; identity outside NVDA.
# Translators: in every menu label below, & marks the letter that activates the
# item. Keep one & per label and avoid repeating a letter within one menu.
try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s


class MenuItem(object):
    """One entry in a menu. Either a command (has a callback) or a submenu (has
    children), optionally a separator."""
    __slots__ = ("label", "callback", "children", "separator", "shortcut_hint")

    def __init__(self, label="", callback=None, children=None,
                 separator=False, shortcut_hint=""):
        self.label = label
        self.callback = callback
        self.children = children or []
        self.separator = separator
        self.shortcut_hint = shortcut_hint

    def is_submenu(self):
        return bool(self.children)

    def full_label(self):
        """The label with its keyboard shortcut beside it.

        The shortcut is in brackets on purpose. wx turns text after a tab into a
        working accelerator, and it ignores the word NVDA: "NVDA+Alt+S" became a
        live Alt+S that stopped playback instead of opening the Sound menu. wx
        cannot read a key name that ends in a bracket, so it stays plain text."""
        if not self.shortcut_hint:
            return self.label
        return u"%s\t(%s)" % (self.label, self.shortcut_hint)


def build_menu_model(plugin, v3_enabled=False):
    """Return the list of top-level menus for the given plugin. Each entry that
    maps to an existing feature is wired to the plugin's method; entries for
    not-yet-built 3.0 features are present but point to a 'coming soon' notice so
    the structure is complete and discoverable from day one.

    Keeping the whole menu tree in one place makes it easy to see the product's
    shape and to grow it deliberately toward 3.0. When v3_enabled is False (the
    default for now), the MIDI-file and layering entries are shown as coming
    soon rather than wired up, since that machinery stays dormant until 3.0.
    """
    def soon(_evt=None):
        try:
            import ui
            # Translators: spoken for a menu item whose feature is missing from
            # this copy of the add-on.
            ui.message(_("This feature isn't available in this copy of the add-on."))
        except Exception:
            pass

    def call(method_name):
        """Wrap a plugin method so the menu can invoke it with no gesture."""
        def _run(_evt=None):
            fn = getattr(plugin, method_name, None)
            if fn is None:
                return soon()
            # scripts take the gesture that ran them, and there is none here. An
            # error is left to the menu window, which says that it did not work;
            # calling fn again after a TypeError ran half the command twice.
            fn(None)
        return _run

    def v3call(method_name):
        """Like call(), but only wires up when 3.0 features are enabled; until
        then the entry says 'coming soon'."""
        return call(method_name) if v3_enabled else soon

    # =====================================================================
    # The menu is organised into a small number of clearly-named top menus,
    # each grouping its features into submenus. This makes the full depth of the
    # project visible at a glance — a performance instrument, a maqam workshop, a
    # multitrack studio, a notation/MIDI hub, and a learning suite — while keeping
    # any single list short enough to scan. Submenus open with Right arrow and
    # close with Left, the standard Windows menu-bar behaviour.
    # =====================================================================

    # ---------- PERFORMANCE: everything about playing live ----------
    performance_menu = MenuItem(label=_("&Performance"), children=[
        MenuItem(label=_("Turn the maqam &keyboard on or off"), callback=call("script_togglePlayMode"),
                 shortcut_hint="NVDA+Shift+P"),
        MenuItem(separator=True),
        MenuItem(label=_("&Demonstrate"), children=[
            MenuItem(label=_("Play the &scale up and down"), callback=call("script_playScale")),
            MenuItem(label=_("Play a characteristic &phrase (sayr)"), callback=call("script_playSayr")),
            MenuItem(label=_("Play the &tonic"), callback=call("script_playTonic")),
        ]),
        MenuItem(label=_("&Accompaniment"), children=[
            MenuItem(label=_("&Drone (ison) on or off"), callback=call("script_toggleDrone"),
                     shortcut_hint="NVDA+Ctrl+D"),
            MenuItem(label=_("&Metronome on or off"), callback=call("script_toggleMetro"),
                     shortcut_hint="NVDA+Ctrl+M"),
            MenuItem(label=_("&Rhythm (iqa') on or off"), callback=call("script_toggleRhythm"),
                     shortcut_hint="NVDA+Shift+R"),
            MenuItem(label=_("&Tap tempo (tap in rhythm)"), callback=call("script_tapTempo"),
                     shortcut_hint="NVDA+Shift+T"),
            MenuItem(separator=True),
            MenuItem(label=_("&Next part of the style"), callback=call("script_nextStylePart"),
                     shortcut_hint="NVDA+Alt+Shift+N"),
            MenuItem(label=_("Style &ending"), callback=call("script_endStyle"),
                     shortcut_hint="NVDA+Alt+Shift+E"),
            MenuItem(separator=True),
            MenuItem(label=_("&Jam along — loop rhythm and drone to improvise over"), callback=v3call("script_toggleJamAlong"),
                     shortcut_hint="NVDA+Shift+U"),
        ]),
        MenuItem(label=_("&Octave and transpose"), children=[
            MenuItem(label=_("Octave &up"), callback=call("script_octaveUp")),
            MenuItem(label=_("Octave &down"), callback=call("script_octaveDown")),
            MenuItem(separator=True),
            MenuItem(label=_("Transpose up a &semitone"), callback=call("script_transposeUp")),
            MenuItem(label=_("Transpose d&own a semitone"), callback=call("script_transposeDown")),
            MenuItem(label=_("&Reset transpose to zero"), callback=call("script_resetTranspose")),
        ]),
        MenuItem(label=_("&Tempo and volume"), children=[
            MenuItem(label=_("&Faster tempo"), callback=call("script_tempoUp")),
            MenuItem(label=_("S&lower tempo"), callback=call("script_tempoDown")),
            MenuItem(separator=True),
            MenuItem(label=_("&Volume up"), callback=call("script_volumeUp")),
            MenuItem(label=_("Volume do&wn"), callback=call("script_volumeDown")),
        ]),
        MenuItem(separator=True),
        MenuItem(label=_("Stop all sound (&panic)"), callback=call("script_panic"),
                 shortcut_hint="NVDA+Ctrl+Shift+X"),
        MenuItem(label=_("Reset &everything to defaults"), callback=call("script_resetAll")),
    ])

    # ---------- MAQAM & RHYTHM: choose and build the mode ----------
    maqam_menu = MenuItem(label=_("&Maqam and rhythm"), children=[
        MenuItem(label=_("&Choose maqam"), children=[
            MenuItem(label=_("Choose from the &list..."), callback=call("script_chooseMaqam")),
            MenuItem(label=_("&Next maqam"), callback=call("script_nextMaqam")),
            MenuItem(label=_("&Previous maqam"), callback=call("script_prevMaqam")),
            MenuItem(label=_("First maqam (&Rast)"), callback=call("script_firstMaqam")),
            MenuItem(label=_("R&andom maqam"), callback=call("script_randomMaqam")),
            MenuItem(separator=True),
            MenuItem(label=_("Maqam &info"), callback=call("script_maqamInfo")),
            MenuItem(label=_("Announce the &scale"), callback=call("script_announceScale")),
        ]),
        MenuItem(label=_("Build a compound maqam (&ajnas)"), children=[
            MenuItem(label=_("Cycle the &lower jins forward"), callback=call("script_nextLowerJins")),
            MenuItem(label=_("Cycle the lower jins &backward"), callback=call("script_prevLowerJins")),
            MenuItem(label=_("Cycle the &upper jins forward"), callback=call("script_nextUpperJins")),
            MenuItem(label=_("Cycle the upper &jins backward"), callback=call("script_prevUpperJins")),
            MenuItem(separator=True),
            MenuItem(label=_("Announce the current j&ins"), callback=call("script_announceJins")),
            MenuItem(label=_("&Reset the jins to the maqam default"), callback=call("script_resetJins")),
        ]),
        # Translators: a submenu: whose quarter tones the keyboard plays
        MenuItem(label=_("&Intonation (whose quarter tones)"), children=[
            MenuItem(label=_("&Choose and hear the intonations..."),
                     callback=call("script_chooseIntonation"),
                     shortcut_hint="NVDA+Ctrl+Shift+I"),
            MenuItem(label=_("&Next intonation"), callback=call("script_nextIntonation"),
                     shortcut_hint="NVDA+Ctrl+Shift+N"),
            MenuItem(label=_("Compare the &third of Rast in each"),
                     callback=call("script_compareIntonations"),
                     shortcut_hint="NVDA+Ctrl+Shift+C"),
        ]),
        MenuItem(label=_("Choose &rhythm (iqa')"), children=[
            MenuItem(label=_("Choose from the &list..."), callback=call("script_chooseRhythm")),
            MenuItem(label=_("&Next rhythm"), callback=call("script_nextRhythm")),
            MenuItem(label=_("&Announce the current rhythm"), callback=call("script_announceRhythm")),
            MenuItem(label=_("Read out the rhythm's &beats"), callback=call("script_readRhythmBeats")),
            MenuItem(separator=True),
            MenuItem(label=_("&Ornament the rhythm on or off (soft fill strokes)"), callback=call("script_toggleRhythmOrnaments")),
        ]),
    ])

    # ---------- SOUND: instruments, engine and effects ----------
    sound_menu = MenuItem(label=_("&Sound"), children=[
        MenuItem(label=_("&Instrument"), children=[
            MenuItem(label=_("Choose &instrument..."), callback=call("script_chooseInstrument"),
                     shortcut_hint="NVDA+Shift+L"),
            MenuItem(label=_("&Next instrument"), callback=call("script_nextInstrument")),
            MenuItem(label=_("&Previous instrument"), callback=call("script_prevInstrument")),
            MenuItem(label=_("Next instrument &bank (jump 10 forward)"), callback=call("script_nextInstrumentBank")),
            MenuItem(label=_("Previous instrument ban&k (jump 10 back)"), callback=call("script_prevInstrumentBank")),
            MenuItem(label=_("&Announce the current instrument"), callback=call("script_announceInstrument")),
        ]),
        # Translators: opens the window for sounds from Korg, Yamaha and other keyboards
        MenuItem(label=_("&Load sounds from other keyboards..."),
                 callback=call("script_loadSounds"), shortcut_hint="NVDA+Alt+Shift+K"),
        MenuItem(label=_("Sound &engine"), children=[
            MenuItem(label=_("&Switch sound engine (built-in, SoundFont, WebAudio)"), callback=call("script_switchEngine"),
                     shortcut_hint="NVDA+Shift+E"),
            MenuItem(label=_("Play &MIDI files through the SoundFont engine on or off"),
                     callback=v3call("script_toggleSoundfontForMidi")),
            MenuItem(label=_("&Test the sound (which engine is active)"), callback=call("script_testSound")),
            MenuItem(label=_("&Report the latency"), callback=call("script_reportLatency"),
                     shortcut_hint="NVDA+Alt+Shift+R"),
            MenuItem(label=_("Test my sound &device for the shortest latency"),
                     callback=call("script_testSoundDevice"), shortcut_hint="NVDA+Alt+Shift+T"),
        ]),
        MenuItem(label=_("Effects and &feel"), children=[
            MenuItem(label=_("&Reverb on or off"), callback=call("script_toggleReverb"),
                     shortcut_hint="NVDA+Ctrl+Shift+V"),
            MenuItem(label=_("&Echo on or off"), callback=call("script_toggleEcho"),
                     shortcut_hint="NVDA+Ctrl+Shift+O"),
            MenuItem(label=_("&Hold pedal on or off (notes keep ringing)"), callback=call("script_toggleHoldPedal")),
            MenuItem(label=_("&Short-note (no sustain) mode on or off"), callback=call("script_toggleNoSustain")),
            MenuItem(label=_("Speak note &names as you play on or off"), callback=call("script_toggleSpeakNotes")),
        ]),
    ])

    # ---------- STUDIO: record, layer, edit, transform, mix, arrange ----------
    studio_menu = MenuItem(label=_("St&udio"), children=[
        MenuItem(label=_("&Open the studio"), callback=call("script_openStudio"),
                 shortcut_hint="NVDA+Alt+Shift+D"),
        MenuItem(label=_("&Effects and plug-ins"), children=[
            MenuItem(label=_("Choose an &effects preset..."),
                     callback=v3call("script_effectsRack"),
                     shortcut_hint="NVDA+Alt+Shift+F"),
            MenuItem(label=_("&VST plug-ins and native audio..."),
                     callback=v3call("script_nativePlugins"),
                     shortcut_hint="NVDA+Alt+Shift+V"),
        ]),
        MenuItem(separator=True),
        MenuItem(label=_("&Record"), children=[
            MenuItem(label=_("Start or stop &recording"), callback=call("script_toggleRecord"),
                     shortcut_hint=_("F2 while playing")),
            MenuItem(label=_("&Play back your recording"), callback=call("script_playRecording"),
                     shortcut_hint=_("F3 while playing")),
            MenuItem(label=_("&Clear your recording"), callback=call("script_clearRecording")),
            MenuItem(separator=True),
            MenuItem(label=_("&Use my recording (not a loaded file)"), callback=v3call("script_useRecording"),
                     shortcut_hint="NVDA+Alt+U"),
        ]),
        MenuItem(label=_("Saved recordings (li&brary)"), children=[
            MenuItem(label=_("&Save the recording to a file..."), callback=call("script_saveRecording")),
            MenuItem(label=_("&Load the selected saved recording"), callback=call("script_loadRecording")),
            MenuItem(label=_("&Next saved recording"), callback=call("script_nextSavedRecording")),
            MenuItem(label=_("&Previous saved recording"), callback=call("script_prevSavedRecording")),
            MenuItem(label=_("&Delete the selected saved recording"), callback=call("script_deleteSavedRecording")),
        ]),
        MenuItem(label=_("Setup &presets"), children=[
            MenuItem(label=_("Save current setup as preset &1"), callback=call("script_savePreset1")),
            MenuItem(label=_("Save current setup as preset &2"), callback=call("script_savePreset2")),
            MenuItem(label=_("Save current setup as preset &3"), callback=call("script_savePreset3")),
            MenuItem(separator=True),
            MenuItem(label=_("Recall preset &1"), callback=call("script_loadPreset1")),
            MenuItem(label=_("Recall preset &2"), callback=call("script_loadPreset2")),
            MenuItem(label=_("Recall preset &3"), callback=call("script_loadPreset3")),
        ]),
        MenuItem(separator=True),
        MenuItem(label=_("&Layers (multitrack overdub)"), children=[
            MenuItem(label=_("Record or finish a &layer"), callback=v3call("script_toggleLayer"),
                     shortcut_hint="NVDA+Alt+L"),
            MenuItem(label=_("&Play all layers"), callback=v3call("script_playLayers"),
                     shortcut_hint="NVDA+Alt+P"),
            MenuItem(separator=True),
            MenuItem(label=_("&Undo last layer"), callback=v3call("script_undoLayer"),
                     shortcut_hint="NVDA+Alt+Z"),
            MenuItem(label=_("&Clear all layers"), callback=v3call("script_clearLayers"),
                     shortcut_hint="NVDA+Alt+C"),
            MenuItem(label=_("&Export layers as MIDI..."), callback=v3call("script_exportLayers"),
                     shortcut_hint="NVDA+Alt+Shift+L"),
        ]),
        MenuItem(label=_("&Mixer (level, pan, mute, solo)"), children=[
            MenuItem(label=_("Select &next layer"), callback=v3call("script_mixSelectNext"),
                     shortcut_hint="NVDA+Ctrl+Alt+Down"),
            MenuItem(label=_("Select &previous layer"), callback=v3call("script_mixSelectPrev"),
                     shortcut_hint="NVDA+Ctrl+Alt+Up"),
            MenuItem(separator=True),
            MenuItem(label=_("Layer &louder"), callback=v3call("script_mixVolumeUp"),
                     shortcut_hint="NVDA+Ctrl+Alt+PageUp"),
            MenuItem(label=_("Layer &quieter"), callback=v3call("script_mixVolumeDown"),
                     shortcut_hint="NVDA+Ctrl+Alt+PageDown"),
            MenuItem(label=_("Pan layer l&eft"), callback=v3call("script_mixPanLeft"),
                     shortcut_hint="NVDA+Ctrl+Alt+Left"),
            MenuItem(label=_("Pan layer &right"), callback=v3call("script_mixPanRight"),
                     shortcut_hint="NVDA+Ctrl+Alt+Right"),
            MenuItem(separator=True),
            MenuItem(label=_("&Mute or unmute layer"), callback=v3call("script_mixToggleMute"),
                     shortcut_hint="NVDA+Ctrl+Alt+M"),
            MenuItem(label=_("&Solo or unsolo layer"), callback=v3call("script_mixToggleSolo"),
                     shortcut_hint="NVDA+Ctrl+Alt+S"),
            MenuItem(label=_("Reset layer to 0 dB, &centre"), callback=v3call("script_mixReset"),
                     shortcut_hint="NVDA+Ctrl+Alt+Backspace"),
            MenuItem(separator=True),
            MenuItem(label=_("&Fade layer in"), callback=v3call("script_autoFadeIn"),
                     shortcut_hint="NVDA+Ctrl+Alt+F"),
            MenuItem(label=_("Fade layer &out"), callback=v3call("script_autoFadeOut"),
                     shortcut_hint="NVDA+Ctrl+Alt+G"),
            MenuItem(label=_("Clear layer &automation"), callback=v3call("script_autoClear"),
                     shortcut_hint="NVDA+Ctrl+Alt+Delete"),
            MenuItem(separator=True),
            MenuItem(label=_("Play the mi&x"), callback=v3call("script_mixPlay"),
                     shortcut_hint="NVDA+Ctrl+Alt+P"),
        ]),
        MenuItem(label=_("&Arrangement (repeat into a longer piece)"), children=[
            MenuItem(label=_("&Play the piece repeated"), callback=v3call("script_arrangePlay"),
                     shortcut_hint="NVDA+Ctrl+Alt+A"),
            MenuItem(label=_("&More repeats"), callback=v3call("script_arrangeMore"),
                     shortcut_hint="NVDA+Ctrl+Alt+="),
            MenuItem(label=_("&Fewer repeats"), callback=v3call("script_arrangeFewer"),
                     shortcut_hint="NVDA+Ctrl+Alt+-"),
            MenuItem(label=_("&Export the repeated piece as MIDI..."), callback=v3call("script_arrangeExport"),
                     shortcut_hint="NVDA+Ctrl+Alt+E"),
        ]),
        MenuItem(separator=True),
        MenuItem(label=_("Note e&ditor (note by note)"), children=[
            MenuItem(label=_("Open the note editor &window"), callback=v3call("script_openNoteEditorWindow"),
                     shortcut_hint="NVDA+Alt+N"),
            MenuItem(separator=True),
            MenuItem(label=_("&Next note"), callback=v3call("script_editNextNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+N"),
            MenuItem(label=_("Pre&vious note"), callback=v3call("script_editPrevNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+B"),
            MenuItem(label=_("&First note"), callback=v3call("script_editFirstNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+Home"),
            MenuItem(label=_("&Last note"), callback=v3call("script_editLastNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+End"),
            MenuItem(label=_("Where a&m I?"), callback=v3call("script_editWhereAmI"),
                     shortcut_hint="NVDA+Shift+Q"),
            MenuItem(separator=True),
            MenuItem(label=_("&Pitch up a semitone"), callback=v3call("script_editPitchUp"),
                     shortcut_hint="NVDA+Ctrl+Alt+I"),
            MenuItem(label=_("Pitch &down a semitone"), callback=v3call("script_editPitchDown"),
                     shortcut_hint="NVDA+Ctrl+Alt+K"),
            MenuItem(label=_("&Quarter-flat"), callback=v3call("script_editQuarterFlat"),
                     shortcut_hint="NVDA+Ctrl+Alt+V"),
            MenuItem(label=_("Quarter-&sharp"), callback=v3call("script_editQuarterSharp"),
                     shortcut_hint="NVDA+Ctrl+Alt+Y"),
            MenuItem(label=_("Natural (&clear microtone)"), callback=v3call("script_editNatural"),
                     shortcut_hint="NVDA+Ctrl+Alt+C"),
            MenuItem(separator=True),
            MenuItem(label=_("L&onger"), callback=v3call("script_editLonger"),
                     shortcut_hint="NVDA+Ctrl+Alt+L"),
            MenuItem(label=_("S&horter"), callback=v3call("script_editShorter"),
                     shortcut_hint="NVDA+Ctrl+Alt+O"),
            MenuItem(label=_("Lou&der"), callback=v3call("script_editLouder"),
                     shortcut_hint="NVDA+Ctrl+Alt+U"),
            MenuItem(label=_("Quie&ter"), callback=v3call("script_editQuieter"),
                     shortcut_hint="NVDA+Ctrl+Alt+J"),
            MenuItem(label=_("Nudge &earlier"), callback=v3call("script_editNudgeEarlier"),
                     shortcut_hint="NVDA+Ctrl+Alt+R"),
            MenuItem(label=_("Nudge l&ater"), callback=v3call("script_editNudgeLater"),
                     shortcut_hint="NVDA+Ctrl+Alt+T"),
            MenuItem(label=_("Cycle the edit &grid"), callback=v3call("script_editCycleGrid"),
                     shortcut_hint="NVDA+Shift+G"),
            MenuItem(separator=True),
            MenuItem(label=_("Delete &note"), callback=v3call("script_editDeleteNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+X"),
            MenuItem(label=_("&Insert a note"), callback=v3call("script_editInsertNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+Insert"),
            MenuItem(label=_("&Undo edit"), callback=v3call("script_editUndo"),
                     shortcut_hint="NVDA+Ctrl+Alt+Z"),
            MenuItem(label=_("&Redo edit"), callback=v3call("script_editRedo"),
                     shortcut_hint="NVDA+Shift+Z"),
        ]),
        MenuItem(label=_("&Transform the recording"), children=[
            MenuItem(label=_("&Transpose..."), callback=v3call("script_transposeRecording"),
                     shortcut_hint="NVDA+Alt+T"),
            MenuItem(label=_("&Retune to this maqam"), callback=v3call("script_retuneRecording"),
                     shortcut_hint="NVDA+Alt+R"),
            MenuItem(label=_("&Quantize (snap to the beat)"), callback=v3call("script_quantizeRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+Q"),
            MenuItem(label=_("Add &swing"), callback=v3call("script_swingRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+W"),
            MenuItem(label=_("&Humanize"), callback=v3call("script_humanizeRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+H"),
            MenuItem(label=_("Add a dr&one (ison) on the tonic"), callback=v3call("script_addDroneToRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+D"),
            MenuItem(separator=True),
            MenuItem(label=_("&Legato (smooth)"), callback=v3call("script_legatoRecording"),
                     shortcut_hint="NVDA+Shift+J"),
            MenuItem(label=_("Stacc&ato (detached)"), callback=v3call("script_staccatoRecording"),
                     shortcut_hint="NVDA+Shift+C"),
            MenuItem(label=_("Re&verse (retrograde)"), callback=v3call("script_reverseRecording"),
                     shortcut_hint="NVDA+Shift+V"),
            MenuItem(label=_("&Crescendo (grow louder)"), callback=v3call("script_crescendoRecording")),
            MenuItem(label=_("&Diminuendo (grow softer)"), callback=v3call("script_diminuendoRecording")),
            MenuItem(label=_("&Even out dynamics"), callback=v3call("script_compressRecording")),
            MenuItem(separator=True),
            MenuItem(label=_("&Invert the melody (upside-down)"), callback=v3call("script_invertRecording")),
            MenuItem(label=_("Add a harmon&y (a third above)"), callback=v3call("script_harmonizeRecording")),
            MenuItem(label=_("Add a&n echo"), callback=v3call("script_echoRecording")),
            MenuItem(label=_("Change the te&mpo..."), callback=v3call("script_changeTempo")),
        ]),
        MenuItem(label=_("A&nalyse"), children=[
            MenuItem(label=_("&Analyse the recording's maqam"), callback=v3call("script_analyzeMaqam"),
                     shortcut_hint="NVDA+Alt+D"),
            MenuItem(label=_("Describe the &piece (range, length, polyphony)"), callback=v3call("script_pieceStatistics"),
                     shortcut_hint="NVDA+Alt+Q"),
            MenuItem(label=_("Describe MIDI &tracks"), callback=v3call("script_describeTracks")),
        ]),
    ])

    # ---------- FILES: open, play and convert MIDI / notation ----------
    files_menu = MenuItem(label=_("&Files and MIDI"), children=[
        MenuItem(label=_("&Open and play a file (MIDI, MusicXML, ABC)..."), callback=v3call("script_playMidiFile"),
                 shortcut_hint="NVDA+Alt+O"),
        MenuItem(label=_("Open the right &window for the file"), callback=v3call("script_openMidiToolsWindow"),
                 shortcut_hint="NVDA+Alt+G"),
        MenuItem(label=_("Edit as &layers (view/edit a MIDI or .mqm file, layer by layer)..."),
                 callback=v3call("script_openLayerEditor")),
        MenuItem(separator=True),
        MenuItem(label=_("&Playback"), children=[
            MenuItem(label=_("&Play or stop the loaded file"), callback=v3call("script_midiPlayPause"),
                     shortcut_hint="NVDA+Alt+Space"),
            MenuItem(label=_("&Stop playback"), callback=v3call("script_stopStudio"),
                     shortcut_hint="NVDA+Alt+S"),
            MenuItem(label=_("Toggle &looping"), callback=v3call("script_toggleLoop"),
                     shortcut_hint="NVDA+Alt+J"),
            MenuItem(separator=True),
            MenuItem(label=_("&Next file in the folder"), callback=v3call("script_midiNextFile")),
            MenuItem(label=_("Pre&vious file in the folder"), callback=v3call("script_midiPrevFile")),
            MenuItem(separator=True),
            MenuItem(label=_("&Describe the loaded file"), callback=v3call("script_describeMidi"),
                     shortcut_hint="NVDA+Alt+I"),
            MenuItem(label=_("Describe the &tracks"), callback=v3call("script_describeTracks")),
        ]),
        MenuItem(label=_("&Export your recording"), children=[
            MenuItem(label=_("As a &MIDI file..."), callback=v3call("script_exportMidi"),
                     shortcut_hint="NVDA+Alt+E"),
            MenuItem(label=_("As Music&XML (sheet music)..."), callback=v3call("script_exportMusicXML"),
                     shortcut_hint="NVDA+Alt+X"),
            MenuItem(label=_("As &ABC notation..."), callback=v3call("script_exportABC"),
                     shortcut_hint="NVDA+Alt+A"),
        ]),
        MenuItem(separator=True),
        MenuItem(label=_("&Convert audio and MIDI"), children=[
            MenuItem(label=_("&Audio to MIDI (transcribe a recording)..."),
                     callback=call("script_audioToMidi")),
            MenuItem(label=_("&MIDI to audio (render with the current sound)..."),
                     callback=call("script_midiToAudio")),
        ]),
        MenuItem(separator=True),
        MenuItem(label=_("Connect a hardware MIDI &keyboard"), callback=call("script_toggleMidiInput"),
                 shortcut_hint="NVDA+Shift+K"),
    ])

    # ---------- LEARN: theory guide and ear-training ----------
    learn_menu = MenuItem(label=_("&Learn"), children=[
        MenuItem(label=_("Maqam &theory guide"), children=[
            MenuItem(label=_("&Describe the current maqam"), callback=call("script_describeMaqam"),
                     shortcut_hint="NVDA+Alt+K"),
            MenuItem(label=_("Its &character and mood"), callback=call("script_maqamCharacter"),
                     shortcut_hint="NVDA+Alt+H"),
            MenuItem(label=_("Name the &intervals of its scale"), callback=call("script_describeIntervals"),
                     shortcut_hint="NVDA+Alt+V"),
            MenuItem(label=_("Maqams in the same &family"), callback=call("script_maqamFamily"),
                     shortcut_hint="NVDA+Alt+F"),
            MenuItem(label=_("Suggest &modulations from it"), callback=call("script_suggestModulations"),
                     shortcut_hint="NVDA+Alt+W"),
            MenuItem(label=_("C&ompare it with another maqam..."), callback=call("script_compareMaqam")),
            MenuItem(label=_("Play a characteristic &phrase (sayr)"), callback=call("script_playSayrPhrase"),
                     shortcut_hint="NVDA+Alt+Y"),
        ]),
        MenuItem(label=_("&Practice and ear training..."), callback=v3call("script_openPractice"),
                 shortcut_hint="NVDA+Alt+B"),
    ])

    # ---------- HELP ----------
    help_menu = MenuItem(label=_("&Help"), children=[
        MenuItem(label=_("&Command reference (all shortcuts)"), callback=call("script_help"),
                 shortcut_hint="NVDA+Shift+H"),
        MenuItem(label=_("Where am &I? (current settings)"), callback=call("script_whereAmI"),
                 shortcut_hint="NVDA+Shift+W"),
        MenuItem(separator=True),
        MenuItem(label=_("Open the &enhanced WebAudio engine"), callback=call("script_openWebAudio")),
    ])

    # Top-level order tells the story of the app: play it, shape the mode, set the
    # sound, produce in the studio, handle files, and learn. The Studio and Files
    # menus' deeper features only wire up when the 3.0 engine is enabled.
    menus = [performance_menu, maqam_menu, sound_menu]
    if v3_enabled:
        menus.append(studio_menu)
        menus.append(files_menu)
    menus.append(learn_menu)
    menus.append(help_menu)
    return menus


def build_wx_menubar(plugin, wx):
    """Build a real wx.MenuBar from the model (for when the editor window
    exists). Returns (menubar, id_to_callback). Later versions attach this to a
    frame; for now it's available and unit-testable."""
    menubar = wx.MenuBar()
    id_to_cb = {}

    def add_items(wx_menu, items):
        for it in items:
            if it.separator:
                wx_menu.AppendSeparator()
            elif it.is_submenu():
                sub = wx.Menu()
                add_items(sub, it.children)
                wx_menu.AppendSubMenu(sub, it.label)
            else:
                item = wx_menu.Append(wx.ID_ANY, it.full_label())
                if it.callback:
                    id_to_cb[item.GetId()] = it.callback

    for top in build_menu_model(plugin):
        m = wx.Menu()
        add_items(m, top.children)
        menubar.Append(m, top.label)
    return menubar, id_to_cb
