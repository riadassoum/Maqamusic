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
            ui.message("This feature is coming in a future version.")
        except Exception:
            pass

    def call(method_name):
        """Wrap a plugin method so the menu can invoke it with no gesture."""
        def _run(_evt=None):
            fn = getattr(plugin, method_name, None)
            if fn is None:
                return soon()
            try:
                fn(None)
            except TypeError:
                try:
                    fn()
                except Exception:
                    pass
            except Exception:
                pass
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
    performance_menu = MenuItem(label="&Performance", children=[
        MenuItem(label="Turn the maqam &keyboard on or off", callback=call("script_togglePlayMode"),
                 shortcut_hint="NVDA+Shift+M"),
        MenuItem(separator=True),
        MenuItem(label="&Demonstrate", children=[
            MenuItem(label="Play the &scale up and down", callback=call("script_playScale")),
            MenuItem(label="Play a characteristic &phrase (sayr)", callback=call("script_playSayr")),
            MenuItem(label="Play the &tonic", callback=call("script_playTonic")),
        ]),
        MenuItem(label="&Accompaniment", children=[
            MenuItem(label="&Drone (ison) on or off", callback=call("script_toggleDrone"),
                     shortcut_hint="NVDA+Ctrl+D"),
            MenuItem(label="&Metronome on or off", callback=call("script_toggleMetro"),
                     shortcut_hint="NVDA+Ctrl+M"),
            MenuItem(label="&Rhythm (iqa') on or off", callback=call("script_toggleRhythm"),
                     shortcut_hint="NVDA+Shift+R"),
            MenuItem(label="&Tap tempo (tap in rhythm)", callback=call("script_tapTempo"),
                     shortcut_hint="NVDA+Shift+T"),
            MenuItem(separator=True),
            MenuItem(label="&Jam along — loop rhythm and drone to improvise over", callback=v3call("script_toggleJamAlong"),
                     shortcut_hint="NVDA+Shift+U"),
        ]),
        MenuItem(label="&Octave and transpose", children=[
            MenuItem(label="Octave &up", callback=call("script_octaveUp")),
            MenuItem(label="Octave &down", callback=call("script_octaveDown")),
            MenuItem(separator=True),
            MenuItem(label="Transpose up a &semitone", callback=call("script_transposeUp")),
            MenuItem(label="Transpose &down a semitone", callback=call("script_transposeDown")),
            MenuItem(label="&Reset transpose to zero", callback=call("script_resetTranspose")),
        ]),
        MenuItem(label="&Tempo and volume", children=[
            MenuItem(label="&Faster tempo", callback=call("script_tempoUp")),
            MenuItem(label="S&lower tempo", callback=call("script_tempoDown")),
            MenuItem(separator=True),
            MenuItem(label="&Volume up", callback=call("script_volumeUp")),
            MenuItem(label="Volume do&wn", callback=call("script_volumeDown")),
        ]),
        MenuItem(separator=True),
        MenuItem(label="Stop all sound (&panic)", callback=call("script_panic"),
                 shortcut_hint="NVDA+Ctrl+Shift+X"),
        MenuItem(label="Reset &everything to defaults", callback=call("script_resetAll")),
    ])

    # ---------- MAQAM & RHYTHM: choose and build the mode ----------
    maqam_menu = MenuItem(label="&Maqam && rhythm", children=[
        MenuItem(label="&Choose maqam", children=[
            MenuItem(label="Choose from the &list...", callback=call("script_chooseMaqam")),
            MenuItem(label="&Next maqam", callback=call("script_nextMaqam")),
            MenuItem(label="&Previous maqam", callback=call("script_prevMaqam")),
            MenuItem(label="First maqam (&Rast)", callback=call("script_firstMaqam")),
            MenuItem(label="R&andom maqam", callback=call("script_randomMaqam")),
            MenuItem(separator=True),
            MenuItem(label="Maqam &info", callback=call("script_maqamInfo")),
            MenuItem(label="Announce the &scale", callback=call("script_announceScale")),
        ]),
        MenuItem(label="Build a compound maqam (&ajnas)", children=[
            MenuItem(label="Cycle the &lower jins forward", callback=call("script_nextLowerJins")),
            MenuItem(label="Cycle the lower jins &backward", callback=call("script_prevLowerJins")),
            MenuItem(label="Cycle the &upper jins forward", callback=call("script_nextUpperJins")),
            MenuItem(label="Cycle the upper &jins backward", callback=call("script_prevUpperJins")),
            MenuItem(separator=True),
            MenuItem(label="Announce the current j&ins", callback=call("script_announceJins")),
            MenuItem(label="&Reset the jins to the maqam default", callback=call("script_resetJins")),
        ]),
        MenuItem(label="Choose &rhythm (iqa')", children=[
            MenuItem(label="Choose from the &list...", callback=call("script_chooseRhythm")),
            MenuItem(label="&Next rhythm", callback=call("script_nextRhythm")),
            MenuItem(label="&Announce the current rhythm", callback=call("script_announceRhythm")),
            MenuItem(label="Read out the rhythm's &beats", callback=call("script_readRhythmBeats")),
            MenuItem(separator=True),
            MenuItem(label="&Ornament the rhythm on or off (soft fill strokes)", callback=call("script_toggleRhythmOrnaments")),
        ]),
    ])

    # ---------- SOUND: instruments, engine and effects ----------
    sound_menu = MenuItem(label="&Sound", children=[
        MenuItem(label="&Instrument", children=[
            MenuItem(label="Choose &instrument...", callback=call("script_chooseInstrument"),
                     shortcut_hint="NVDA+Shift+L"),
            MenuItem(label="&Next instrument", callback=call("script_nextInstrument")),
            MenuItem(label="&Previous instrument", callback=call("script_prevInstrument")),
            MenuItem(label="Next instrument &bank (jump 10 forward)", callback=call("script_nextInstrumentBank")),
            MenuItem(label="Previous instrument &bank (jump 10 back)", callback=call("script_prevInstrumentBank")),
            MenuItem(label="&Announce the current instrument", callback=call("script_announceInstrument")),
        ]),
        MenuItem(label="Sound &engine", children=[
            MenuItem(label="&Switch sound engine (built-in, SoundFont, WebAudio)", callback=call("script_switchEngine"),
                     shortcut_hint="NVDA+Shift+E"),
            MenuItem(label="Play MIDI files through the SoundFont engine on or off",
                     callback=v3call("script_toggleSoundfontForMidi")),
            MenuItem(label="&Test the sound (which engine is active)", callback=call("script_testSound")),
        ]),
        MenuItem(label="&Effects and feel", children=[
            MenuItem(label="&Reverb on or off", callback=call("script_toggleReverb"),
                     shortcut_hint="NVDA+Ctrl+Shift+V"),
            MenuItem(label="&Echo on or off", callback=call("script_toggleEcho"),
                     shortcut_hint="NVDA+Ctrl+Shift+O"),
            MenuItem(label="&Hold pedal on or off (notes keep ringing)", callback=call("script_toggleHoldPedal")),
            MenuItem(label="&Short-note (no sustain) mode on or off", callback=call("script_toggleNoSustain")),
            MenuItem(label="Speak note &names as you play on or off", callback=call("script_toggleSpeakNotes")),
        ]),
    ])

    # ---------- STUDIO: record, layer, edit, transform, mix, arrange ----------
    studio_menu = MenuItem(label="St&udio", children=[
        MenuItem(label="&Effects and plug-ins", children=[
            MenuItem(label="Choose an &effects preset...",
                     callback=v3call("script_effectsRack"),
                     shortcut_hint="NVDA+Alt+Shift+F"),
            MenuItem(label="&VST plug-ins and native audio...",
                     callback=v3call("script_nativePlugins"),
                     shortcut_hint="NVDA+Alt+Shift+V"),
        ]),
        MenuItem(separator=True),
        MenuItem(label="&Record", children=[
            MenuItem(label="Start or stop &recording", callback=call("script_toggleRecord"),
                     shortcut_hint="F2 while playing"),
            MenuItem(label="&Play back your recording", callback=call("script_playRecording"),
                     shortcut_hint="F3 while playing"),
            MenuItem(label="&Clear your recording", callback=call("script_clearRecording")),
            MenuItem(separator=True),
            MenuItem(label="&Use my recording (not a loaded file)", callback=v3call("script_useRecording"),
                     shortcut_hint="NVDA+Alt+U"),
        ]),
        MenuItem(label="Saved recordings (&library)", children=[
            MenuItem(label="&Save the recording to a file...", callback=call("script_saveRecording")),
            MenuItem(label="&Load the selected saved recording", callback=call("script_loadRecording")),
            MenuItem(label="&Next saved recording", callback=call("script_nextSavedRecording")),
            MenuItem(label="&Previous saved recording", callback=call("script_prevSavedRecording")),
            MenuItem(label="&Delete the selected saved recording", callback=call("script_deleteSavedRecording")),
        ]),
        MenuItem(label="Setup &presets", children=[
            MenuItem(label="Save current setup as preset &1", callback=call("script_savePreset1")),
            MenuItem(label="Save current setup as preset &2", callback=call("script_savePreset2")),
            MenuItem(label="Save current setup as preset &3", callback=call("script_savePreset3")),
            MenuItem(separator=True),
            MenuItem(label="Recall preset &1", callback=call("script_loadPreset1")),
            MenuItem(label="Recall preset &2", callback=call("script_loadPreset2")),
            MenuItem(label="Recall preset &3", callback=call("script_loadPreset3")),
        ]),
        MenuItem(separator=True),
        MenuItem(label="&Layers (multitrack overdub)", children=[
            MenuItem(label="Record or finish a &layer", callback=v3call("script_toggleLayer"),
                     shortcut_hint="NVDA+Alt+L"),
            MenuItem(label="&Play all layers", callback=v3call("script_playLayers"),
                     shortcut_hint="NVDA+Alt+P"),
            MenuItem(separator=True),
            MenuItem(label="&Undo last layer", callback=v3call("script_undoLayer"),
                     shortcut_hint="NVDA+Alt+Z"),
            MenuItem(label="&Clear all layers", callback=v3call("script_clearLayers"),
                     shortcut_hint="NVDA+Alt+C"),
            MenuItem(label="&Export layers as MIDI...", callback=v3call("script_exportLayers"),
                     shortcut_hint="NVDA+Alt+Shift+L"),
        ]),
        MenuItem(label="&Mixer (level, pan, mute, solo)", children=[
            MenuItem(label="Select &next layer", callback=v3call("script_mixSelectNext"),
                     shortcut_hint="NVDA+Ctrl+Alt+Down"),
            MenuItem(label="Select &previous layer", callback=v3call("script_mixSelectPrev"),
                     shortcut_hint="NVDA+Ctrl+Alt+Up"),
            MenuItem(separator=True),
            MenuItem(label="Layer &louder", callback=v3call("script_mixVolumeUp"),
                     shortcut_hint="NVDA+Ctrl+Alt+PageUp"),
            MenuItem(label="Layer &quieter", callback=v3call("script_mixVolumeDown"),
                     shortcut_hint="NVDA+Ctrl+Alt+PageDown"),
            MenuItem(label="Pan layer l&eft", callback=v3call("script_mixPanLeft"),
                     shortcut_hint="NVDA+Ctrl+Alt+Left"),
            MenuItem(label="Pan layer &right", callback=v3call("script_mixPanRight"),
                     shortcut_hint="NVDA+Ctrl+Alt+Right"),
            MenuItem(separator=True),
            MenuItem(label="&Mute or unmute layer", callback=v3call("script_mixToggleMute"),
                     shortcut_hint="NVDA+Ctrl+Alt+M"),
            MenuItem(label="&Solo or unsolo layer", callback=v3call("script_mixToggleSolo"),
                     shortcut_hint="NVDA+Ctrl+Alt+S"),
            MenuItem(label="Reset layer to 0 dB, &centre", callback=v3call("script_mixReset"),
                     shortcut_hint="NVDA+Ctrl+Alt+Backspace"),
            MenuItem(separator=True),
            MenuItem(label="&Fade layer in", callback=v3call("script_autoFadeIn"),
                     shortcut_hint="NVDA+Ctrl+Alt+F"),
            MenuItem(label="Fade layer &out", callback=v3call("script_autoFadeOut"),
                     shortcut_hint="NVDA+Ctrl+Alt+G"),
            MenuItem(label="Clear layer &automation", callback=v3call("script_autoClear"),
                     shortcut_hint="NVDA+Ctrl+Alt+Delete"),
            MenuItem(separator=True),
            MenuItem(label="Play the mi&x", callback=v3call("script_mixPlay"),
                     shortcut_hint="NVDA+Ctrl+Alt+P"),
        ]),
        MenuItem(label="&Arrangement (repeat into a longer piece)", children=[
            MenuItem(label="&Play the piece repeated", callback=v3call("script_arrangePlay"),
                     shortcut_hint="NVDA+Ctrl+Alt+A"),
            MenuItem(label="&More repeats", callback=v3call("script_arrangeMore"),
                     shortcut_hint="NVDA+Ctrl+Alt+="),
            MenuItem(label="&Fewer repeats", callback=v3call("script_arrangeFewer"),
                     shortcut_hint="NVDA+Ctrl+Alt+-"),
            MenuItem(label="&Export the repeated piece as MIDI...", callback=v3call("script_arrangeExport"),
                     shortcut_hint="NVDA+Ctrl+Alt+E"),
        ]),
        MenuItem(separator=True),
        MenuItem(label="Note &editor (note by note)", children=[
            MenuItem(label="Open the note editor &window", callback=v3call("script_openNoteEditorWindow"),
                     shortcut_hint="NVDA+Alt+N"),
            MenuItem(separator=True),
            MenuItem(label="&Next note", callback=v3call("script_editNextNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+N"),
            MenuItem(label="Pre&vious note", callback=v3call("script_editPrevNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+B"),
            MenuItem(label="&First note", callback=v3call("script_editFirstNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+Home"),
            MenuItem(label="&Last note", callback=v3call("script_editLastNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+End"),
            MenuItem(label="Where am &I?", callback=v3call("script_editWhereAmI"),
                     shortcut_hint="NVDA+Shift+Q"),
            MenuItem(separator=True),
            MenuItem(label="Pitch &up a semitone", callback=v3call("script_editPitchUp"),
                     shortcut_hint="NVDA+Ctrl+Alt+I"),
            MenuItem(label="Pitch &down a semitone", callback=v3call("script_editPitchDown"),
                     shortcut_hint="NVDA+Ctrl+Alt+K"),
            MenuItem(label="&Quarter-flat", callback=v3call("script_editQuarterFlat"),
                     shortcut_hint="NVDA+Ctrl+Alt+V"),
            MenuItem(label="Quarter-&sharp", callback=v3call("script_editQuarterSharp"),
                     shortcut_hint="NVDA+Ctrl+Alt+Y"),
            MenuItem(label="Natura&l (clear microtone)", callback=v3call("script_editNatural"),
                     shortcut_hint="NVDA+Ctrl+Alt+C"),
            MenuItem(separator=True),
            MenuItem(label="L&onger", callback=v3call("script_editLonger"),
                     shortcut_hint="NVDA+Ctrl+Alt+L"),
            MenuItem(label="S&horter", callback=v3call("script_editShorter"),
                     shortcut_hint="NVDA+Ctrl+Alt+O"),
            MenuItem(label="Lou&der", callback=v3call("script_editLouder"),
                     shortcut_hint="NVDA+Ctrl+Alt+U"),
            MenuItem(label="Quie&ter", callback=v3call("script_editQuieter"),
                     shortcut_hint="NVDA+Ctrl+Alt+J"),
            MenuItem(label="Nudge &earlier", callback=v3call("script_editNudgeEarlier"),
                     shortcut_hint="NVDA+Ctrl+Alt+R"),
            MenuItem(label="Nudge l&ater", callback=v3call("script_editNudgeLater"),
                     shortcut_hint="NVDA+Ctrl+Alt+T"),
            MenuItem(label="Cycle the edit &grid", callback=v3call("script_editCycleGrid"),
                     shortcut_hint="NVDA+Shift+G"),
            MenuItem(separator=True),
            MenuItem(label="Delete &note", callback=v3call("script_editDeleteNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+X"),
            MenuItem(label="&Insert a note", callback=v3call("script_editInsertNote"),
                     shortcut_hint="NVDA+Ctrl+Alt+Insert"),
            MenuItem(label="&Undo edit", callback=v3call("script_editUndo"),
                     shortcut_hint="NVDA+Ctrl+Alt+Z"),
            MenuItem(label="&Redo edit", callback=v3call("script_editRedo"),
                     shortcut_hint="NVDA+Shift+Z"),
        ]),
        MenuItem(label="&Transform the recording", children=[
            MenuItem(label="&Transpose...", callback=v3call("script_transposeRecording"),
                     shortcut_hint="NVDA+Alt+T"),
            MenuItem(label="&Retune to this maqam", callback=v3call("script_retuneRecording"),
                     shortcut_hint="NVDA+Alt+R"),
            MenuItem(label="&Quantize (snap to the beat)", callback=v3call("script_quantizeRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+Q"),
            MenuItem(label="Add &swing", callback=v3call("script_swingRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+W"),
            MenuItem(label="&Humanize", callback=v3call("script_humanizeRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+H"),
            MenuItem(label="Add a dr&one (ison) on the tonic", callback=v3call("script_addDroneToRecording"),
                     shortcut_hint="NVDA+Ctrl+Alt+D"),
            MenuItem(separator=True),
            MenuItem(label="&Legato (smooth)", callback=v3call("script_legatoRecording"),
                     shortcut_hint="NVDA+Shift+J"),
            MenuItem(label="Stacc&ato (detached)", callback=v3call("script_staccatoRecording"),
                     shortcut_hint="NVDA+Shift+C"),
            MenuItem(label="Re&verse (retrograde)", callback=v3call("script_reverseRecording"),
                     shortcut_hint="NVDA+Shift+V"),
            MenuItem(label="&Crescendo (grow louder)", callback=v3call("script_crescendoRecording")),
            MenuItem(label="&Diminuendo (grow softer)", callback=v3call("script_diminuendoRecording")),
            MenuItem(label="&Even out dynamics", callback=v3call("script_compressRecording")),
            MenuItem(separator=True),
            MenuItem(label="&Invert the melody (upside-down)", callback=v3call("script_invertRecording")),
            MenuItem(label="Add a &harmony (a third above)", callback=v3call("script_harmonizeRecording")),
            MenuItem(label="Add an ec&ho", callback=v3call("script_echoRecording")),
            MenuItem(label="Change the te&mpo...", callback=v3call("script_changeTempo")),
        ]),
        MenuItem(label="A&nalyse", children=[
            MenuItem(label="&Analyse the recording's maqam", callback=v3call("script_analyzeMaqam"),
                     shortcut_hint="NVDA+Alt+D"),
            MenuItem(label="Describe the &piece (range, length, polyphony)", callback=v3call("script_pieceStatistics"),
                     shortcut_hint="NVDA+Alt+Q"),
            MenuItem(label="Describe MIDI &tracks", callback=v3call("script_describeTracks")),
        ]),
    ])

    # ---------- FILES: open, play and convert MIDI / notation ----------
    files_menu = MenuItem(label="&Files && MIDI", children=[
        MenuItem(label="&Open and play a file (MIDI, MusicXML, ABC)...", callback=v3call("script_playMidiFile"),
                 shortcut_hint="NVDA+Alt+O"),
        MenuItem(label="Open the right &window for the file", callback=v3call("script_openMidiToolsWindow"),
                 shortcut_hint="NVDA+Alt+G"),
        MenuItem(label="Edit as &layers (view/edit a MIDI or .mqm file, layer by layer)...",
                 callback=v3call("script_openLayerEditor")),
        MenuItem(separator=True),
        MenuItem(label="&Playback", children=[
            MenuItem(label="&Play or stop the loaded file", callback=v3call("script_midiPlayPause"),
                     shortcut_hint="NVDA+Alt+Space"),
            MenuItem(label="&Stop playback", callback=v3call("script_stopStudio"),
                     shortcut_hint="NVDA+Alt+S"),
            MenuItem(label="Toggle &looping", callback=v3call("script_toggleLoop"),
                     shortcut_hint="NVDA+Alt+J"),
            MenuItem(separator=True),
            MenuItem(label="&Next file in the folder", callback=v3call("script_midiNextFile")),
            MenuItem(label="Pre&vious file in the folder", callback=v3call("script_midiPrevFile")),
            MenuItem(separator=True),
            MenuItem(label="&Describe the loaded file", callback=v3call("script_describeMidi"),
                     shortcut_hint="NVDA+Alt+I"),
            MenuItem(label="Describe the &tracks", callback=v3call("script_describeTracks")),
        ]),
        MenuItem(label="&Export your recording", children=[
            MenuItem(label="As a &MIDI file...", callback=v3call("script_exportMidi"),
                     shortcut_hint="NVDA+Alt+E"),
            MenuItem(label="As Music&XML (sheet music)...", callback=v3call("script_exportMusicXML"),
                     shortcut_hint="NVDA+Alt+X"),
            MenuItem(label="As &ABC notation...", callback=v3call("script_exportABC"),
                     shortcut_hint="NVDA+Alt+A"),
        ]),
        MenuItem(separator=True),
        MenuItem(label="&Convert audio and MIDI", children=[
            MenuItem(label="&Audio to MIDI (transcribe a recording)...",
                     callback=call("script_audioToMidi")),
            MenuItem(label="&MIDI to audio (render with the current sound)...",
                     callback=call("script_midiToAudio")),
        ]),
        MenuItem(separator=True),
        MenuItem(label="&Connect a hardware MIDI keyboard", callback=call("script_toggleMidiInput"),
                 shortcut_hint="NVDA+Shift+K"),
    ])

    # ---------- LEARN: theory guide and ear-training ----------
    learn_menu = MenuItem(label="&Learn", children=[
        MenuItem(label="Maqam &theory guide", children=[
            MenuItem(label="&Describe the current maqam", callback=call("script_describeMaqam"),
                     shortcut_hint="NVDA+Alt+K"),
            MenuItem(label="Its &character and mood", callback=call("script_maqamCharacter"),
                     shortcut_hint="NVDA+Alt+H"),
            MenuItem(label="Name the &intervals of its scale", callback=call("script_describeIntervals"),
                     shortcut_hint="NVDA+Alt+V"),
            MenuItem(label="Maqams in the same &family", callback=call("script_maqamFamily"),
                     shortcut_hint="NVDA+Alt+F"),
            MenuItem(label="Suggest &modulations from it", callback=call("script_suggestModulations"),
                     shortcut_hint="NVDA+Alt+W"),
            MenuItem(label="&Compare it with another maqam...", callback=call("script_compareMaqam")),
            MenuItem(label="Play a characteristic &phrase (sayr)", callback=call("script_playSayrPhrase"),
                     shortcut_hint="NVDA+Alt+Y"),
        ]),
        MenuItem(label="&Practice and ear training...", callback=v3call("script_openPractice"),
                 shortcut_hint="NVDA+Alt+B"),
    ])

    # ---------- HELP ----------
    help_menu = MenuItem(label="&Help", children=[
        MenuItem(label="&Command reference (all shortcuts)", callback=call("script_help"),
                 shortcut_hint="NVDA+Shift+H"),
        MenuItem(label="Where am &I? (current settings)", callback=call("script_whereAmI"),
                 shortcut_hint="NVDA+Shift+W"),
        MenuItem(separator=True),
        MenuItem(label="Open the &enhanced WebAudio engine", callback=call("script_openWebAudio")),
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
                label = it.label
                if it.shortcut_hint:
                    label = "%s\t%s" % (it.label, it.shortcut_hint)
                item = wx_menu.Append(wx.ID_ANY, label)
                if it.callback:
                    id_to_cb[item.GetId()] = it.callback

    for top in build_menu_model(plugin):
        m = wx.Menu()
        add_items(m, top.children)
        menubar.Append(m, top.label)
    return menubar, id_to_cb
