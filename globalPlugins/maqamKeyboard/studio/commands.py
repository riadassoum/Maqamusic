# -*- coding: UTF-8 -*-
"""Every command of the studio window: its menu, name, key and explanation.

The menus, the key handling, the command search, the key describer (F12) and
the help (F1) are all made from this one table, so they can never disagree.
Keys follow the habits of Reaper with OSARA where there is one to follow.

run is "studio:method" with arguments for an action of the Studio, or
"window:method" for something that opens a dialog first (see window.py).
"""

from .i18n import _


class Command(object):
    def __init__(self, menu, name, key, run, args=(), text=""):
        self.menu = menu
        self.name = name
        self.key = key                  # "Ctrl+Shift+PageUp" or ""
        self.target, self.method = run.split(":")
        self.args = args
        self.help = text

    @property
    def id(self):
        return "%s.%s%r" % (self.target, self.method, self.args)

    def key_text(self):
        """The key in words that a synthesizer reads well."""
        if not self.key:
            return ""
        words = {
            # Translators: names of keys.
            "Ctrl": _("Control"), "Shift": _("Shift"), "Alt": _("Alt"),
            "Left": _("Left arrow"), "Right": _("Right arrow"), "Up": _("Up arrow"),
            "Down": _("Down arrow"), "PageUp": _("Page Up"), "PageDown": _("Page Down"),
            "Home": _("Home"), "End": _("End"), "Space": _("Space"), "Enter": _("Enter"),
            "Delete": _("Delete"), "Insert": _("Insert"), "Escape": _("Escape"),
            "Tab": _("Tab"), "[": _("left bracket"), "]": _("right bracket"),
            ";": _("semicolon"), "'": _("apostrophe"), ",": _("comma"), ".": _("full stop"),
            "-": _("minus"), "=": _("equals")}
        return "+".join(words.get(k, k) for k in self.key.split("+"))

    def label(self):
        key = self.key_text()
        return "%s (%s)" % (self.name, key) if key else self.name


def menu_names():
    return {
        # Translators: menus of the studio window.
        "file": _("&File"),
        # Translators: menus of the studio window.
        "edit": _("&Edit"),
        # Translators: menus of the studio window.
        "track": _("&Track"),
        # Translators: menus of the studio window.
        "item": _("&Item"),
        # Translators: menus of the studio window.
        "time": _("Ti&me"),
        # Translators: menus of the studio window.
        "play": _("&Play and record"),
        # Translators: menus of the studio window.
        "fx": _("Pl&ug-ins"),
        # Translators: menus of the studio window.
        "auto": _("&Automation"),
        # Translators: menus of the studio window.
        "maqam": _("Ma&qam and rhythm"),
        # Translators: menus of the studio window.
        "levels": _("&Levels"),
        # Translators: menus of the studio window.
        "options": _("&Options"),
        # Translators: menus of the studio window.
        "help": _("&Help")}


def table():
    """The commands in menu order. Built on demand, because the language is
    not known when the module is imported."""
    C = Command
    # Translators: everything in this table is the name of a command in the
    # studio's menus, followed by one sentence that explains it.
    return [
        # ---- file ----
        C("file", _("New project"), "Ctrl+N", "window:new_project", (),
          _("Starts an empty project or one from a template, such as a takht.")),
        C("file", _("Open project"), "Ctrl+O", "window:open_project", (),
          _("Opens a Maqamusic project file.")),
        C("file", _("Save"), "Ctrl+S", "window:save", (),
          _("Saves the project. The version before is kept as a backup.")),
        C("file", _("Save as"), "Ctrl+Shift+S", "window:save_as", (),
          _("Saves the project under another name.")),
        C("file", _("Collect files into the project folder"), "", "studio:collect_files", (),
          _("Copies every recording the project uses beside it, so that the folder can be moved "
            "or given to somebody.")),
        C("file", _("Import"), "Ctrl+I", "window:import_file", (),
          _("Brings in MIDI, Maqamusic text, MusicXML, ABC, sound files, or a recording made "
            "with the keyboard.")),
        C("file", _("Import a keyboard recording"), "", "window:import_recording", (),
          _("Lists the recordings saved by the keyboard and brings one in as a track.")),
        C("file", _("Export notes"), "Ctrl+E", "window:export_notes", (),
          _("Writes the notes as MIDI, Maqamusic text, MusicXML or ABC.")),
        C("file", _("Render to sound"), "Ctrl+Alt+R", "window:render", (),
          _("Makes sound files of the project, the time selection, the regions or each track.")),
        C("file", _("Cancel rendering"), "", "studio:cancel_render", (),
          _("Stops the rendering that is under way.")),
        C("file", _("Save as project template"), "", "window:save_template", (),
          _("Keeps the tracks, plug-ins and routing for new projects, without the music.")),
        C("file", _("Save track as template"), "", "window:save_track_template", (),
          _("Keeps this track's plug-ins and levels for later tracks.")),
        C("file", _("Close the studio"), "Alt+F4", "window:Close", (),
          _("Closes the studio. You are asked about unsaved work.")),

        # ---- edit ----
        C("edit", _("Undo"), "Ctrl+Z", "studio:undo", (),
          _("Takes back the last change and says which it was.")),
        C("edit", _("Redo"), "Ctrl+Y", "studio:redo", (),
          _("Makes the change again that was just undone.")),
        C("edit", _("Cut"), "Ctrl+X", "studio:cut_items", (),
          _("Moves the selected items to the clipboard.")),
        C("edit", _("Copy"), "Ctrl+C", "studio:copy_items", (),
          _("Copies the selected items, or the one here.")),
        C("edit", _("Paste"), "Ctrl+V", "window:paste", (),
          _("Pastes items or plug-ins at the cursor, from this track on.")),
        C("edit", _("Delete items"), "Delete", "studio:delete_items", (),
          _("Deletes the selected items, or the one here.")),
        C("edit", _("Select all items of the track"), "Ctrl+A", "studio:select_items", (),
          _("Selects the track's items, or those inside the time selection.")),
        C("edit", _("Select all items of the project"), "Ctrl+Shift+A", "studio:select_items",
          (True,), _("Selects the items of every track, or those inside the time selection.")),
        C("edit", _("Add item to selection or remove it"), "Ctrl+Shift+Space",
          "studio:toggle_item", (), _("Puts the item here into the selection, or takes it out.")),
        C("edit", _("Clear selection"), "Escape", "studio:clear_selection", (),
          _("Drops the time selection and the selected items.")),
        C("edit", _("Ripple mode"), "Alt+Shift+P", "studio:set_ripple", (),
          _("Switches between off, this track and all tracks. With ripple on, later items follow "
            "when something is moved, pasted or deleted.")),

        # ---- track ----
        C("track", _("New track"), "Ctrl+T", "window:new_track", (),
          _("Adds a track with an instrument you choose.")),
        C("track", _("New empty track"), "Ctrl+Shift+T", "studio:add_track", (),
          _("Adds a track without an instrument, for recordings or effects.")),
        C("track", _("New bus"), "", "window:new_bus", (),
          _("Adds a bus: other tracks can play through it or send to it.")),
        C("track", _("New track from template"), "", "window:track_from_template", (),
          _("Adds a track you saved as a template.")),
        C("track", _("Put marked tracks into a folder"), "Ctrl+G", "window:make_folder", (),
          _("Makes a bus that the marked tracks play through, so that one fader moves them all.")),
        C("track", _("Mark or unmark"), "Shift+Space", "studio:toggle_marked", (),
          _("Marks this track. Mute, solo and arm then act on all marked tracks together.")),
        C("track", _("Rename"), "F2", "window:rename_track", (), _("Gives the track a new name.")),
        C("track", _("Duplicate"), "Ctrl+Shift+D", "studio:duplicate_track", (),
          _("Copies the track with its items, plug-ins and settings.")),
        C("track", _("Delete track"), "Ctrl+Delete", "studio:delete_track", (),
          _("Deletes the track with everything on it. Undo brings it back.")),
        C("track", _("Move up"), "Ctrl+Shift+Up", "studio:move_track", (-1,),
          _("Moves the track before the one above it.")),
        C("track", _("Move down"), "Ctrl+Shift+Down", "studio:move_track", (1,),
          _("Moves the track after the one below it.")),
        C("track", _("Mute"), "F5", "studio:toggle_mute", (), _("Silences the track.")),
        C("track", _("Solo"), "F6", "studio:toggle_solo", (),
          _("Lets only this track be heard, and other tracks on solo.")),
        C("track", _("Arm for recording"), "F7", "studio:toggle_arm", (),
          _("Prepares the track for recording.")),
        C("track", _("Monitoring"), "F8", "studio:toggle_monitor", (),
          _("Lets you hear the track's input.")),
        C("track", _("Clear solo and mute"), "Ctrl+Shift+F6", "studio:clear_solo_mute", (),
          _("Switches off every solo and mute.")),
        C("track", _("Volume up"), "Alt+Up", "studio:nudge_volume", (1.0,),
          _("Makes the track one decibel louder.")),
        C("track", _("Volume down"), "Alt+Down", "studio:nudge_volume", (-1.0,),
          _("Makes the track one decibel softer.")),
        C("track", _("Volume up a little"), "Alt+Shift+Up", "studio:nudge_volume", (0.1,),
          _("Makes the track a tenth of a decibel louder.")),
        C("track", _("Volume down a little"), "Alt+Shift+Down", "studio:nudge_volume", (-0.1,),
          _("Makes the track a tenth of a decibel softer.")),
        C("track", _("Pan left"), "Alt+Left", "studio:nudge_pan", (-0.05,),
          _("Moves the track five percent to the left.")),
        C("track", _("Pan right"), "Alt+Right", "studio:nudge_pan", (0.05,),
          _("Moves the track five percent to the right.")),
        C("track", _("Mixer"), "Ctrl+M", "window:mixer", (),
          _("Volume, pan, width, output, sends and input of every track in one window.")),
        C("track", _("Freeze"), "", "studio:freeze_track", (),
          _("Replaces the track by a recording of itself to spare the processor.")),
        C("track", _("Unfreeze"), "", "studio:unfreeze_track", (),
          _("Makes a frozen track live again, with all its plug-ins.")),
        C("track", _("Describe track"), "I", "window:describe_track", (),
          _("Says everything about the track: levels, plug-ins, sends and input.")),
        C("track", _("Which tracks are muted"), "Alt+Shift+F5", "studio:overview", ("mute",),
          _("Names the muted tracks.")),
        C("track", _("Which tracks are on solo"), "Alt+Shift+F6", "studio:overview", ("solo",),
          _("Names the tracks on solo.")),
        C("track", _("Which tracks are armed"), "Alt+Shift+F7", "studio:overview", ("arm",),
          _("Names the tracks ready to record.")),

        # ---- item ----
        C("item", _("Next item"), "Ctrl+Right", "studio:step_item", (1,),
          _("Goes to the next item on this track.")),
        C("item", _("Previous item"), "Ctrl+Left", "studio:step_item", (-1,),
          _("Goes to the previous item on this track.")),
        C("item", _("Edit notes"), "Enter", "window:notes", (),
          _("Opens the note list of the MIDI item here.")),
        C("item", _("New MIDI item"), "N", "studio:insert_midi_item", (),
          _("Makes an empty item over the time selection, or one bar long.")),
        C("item", _("Split"), "S", "studio:split_items", (),
          _("Cuts items at the cursor, or at both ends of the time selection.")),
        C("item", _("Join"), "J", "studio:join_items", (),
          _("Makes one item of the selected ones.")),
        C("item", _("Duplicate"), "D", "studio:duplicate_items", (),
          _("Puts a copy right after the item.")),
        C("item", _("Repeat several times"), "Shift+D", "window:repeat_items", (),
          _("Puts as many copies after the item as you say.")),
        C("item", _("Move later by the grid"), "Ctrl+Alt+Right", "window:nudge_items", (1,),
          _("Moves the items one grid step later.")),
        C("item", _("Move earlier by the grid"), "Ctrl+Alt+Left", "window:nudge_items", (-1,),
          _("Moves the items one grid step earlier.")),
        C("item", _("Move to the track above"), "Ctrl+Alt+Up", "studio:move_items_to_track", (-1,),
          _("Moves the items to the track above.")),
        C("item", _("Move to the track below"), "Ctrl+Alt+Down", "studio:move_items_to_track",
          (1,), _("Moves the items to the track below.")),
        C("item", _("Trim start to the cursor"), "Shift+[", "studio:trim_start", (),
          _("Lets the item begin at the cursor.")),
        C("item", _("Trim end to the cursor"), "Shift+]", "studio:trim_end", (),
          _("Lets the item end at the cursor.")),
        C("item", _("Length"), "", "window:item_length", (), _("Sets the item's length in beats.")),
        C("item", _("Loop the item"), "Shift+L", "studio:toggle_item_loop", (),
          _("Lets the item repeat its contents when it is made longer.")),
        C("item", _("Mute the item"), "Shift+F5", "studio:toggle_item_mute", (),
          _("Silences the items without deleting them.")),
        C("item", _("Louder"), "Shift+Up", "studio:change_item_gain", (1.0,),
          _("Makes the items one decibel louder.")),
        C("item", _("Softer"), "Shift+Down", "studio:change_item_gain", (-1.0,),
          _("Makes the items one decibel softer.")),
        C("item", _("Fade in up to the cursor"), "F", "studio:set_fade", ("in",),
          _("Lets the item fade in from its start to the cursor.")),
        C("item", _("Fade out from the cursor"), "Shift+F", "studio:set_fade", ("out",),
          _("Lets the item fade out from the cursor to its end.")),
        C("item", _("Crossfade neighbours"), "X", "studio:crossfade", (),
          _("Lets neighbouring audio items fade into each other.")),
        C("item", _("Reverse"), "Shift+R", "studio:reverse_items", (),
          _("Plays the items backwards.")),
        C("item", _("Transpose"), "", "window:transpose_items", (),
          _("Moves MIDI items by semitones; a half is a quarter tone.")),
        C("item", _("Speed of audio"), "", "window:item_rate", (),
          _("Plays a recording faster or slower, which also moves its pitch.")),
        C("item", _("Stretch audio"), "", "window:item_stretch", (),
          _("Makes a recording longer or shorter without moving its pitch.")),
        C("item", _("Stretch audio to the cursor"), "", "studio:stretch_to_cursor", (),
          _("Stretches a recording until it ends at the cursor, without moving its pitch.")),
        C("item", _("Pitch of audio"), "", "window:item_pitch", (),
          _("Moves the pitch of a recording and keeps its length; a half is a quarter tone.")),
        C("item", _("Rename item"), "Shift+F2", "window:rename_item", (),
          _("Gives the items a name.")),
        C("item", _("Next take"), "K", "studio:switch_take", (1,),
          _("Lets another recording of the same item be heard.")),
        C("item", _("Other take in the time selection"), "Shift+K", "studio:comp_here", (),
          _("Uses another take for the selected time only. This is how the best parts of several "
            "takes are put together.")),
        C("item", _("Keep only the chosen takes"), "", "studio:keep_take", (),
          _("Removes the takes that are not heard.")),
        C("item", _("Delete take"), "", "studio:delete_take", (),
          _("Deletes the take being heard.")),

        # ---- time ----
        C("time", _("Later by the grid"), "Right", "studio:step_grid", (1,),
          _("Moves the cursor one grid step later.")),
        C("time", _("Earlier by the grid"), "Left", "studio:step_grid", (-1,),
          _("Moves the cursor one grid step earlier.")),
        C("time", _("Next beat"), "Ctrl+PageDown", "studio:step_beat", (1,),
          _("Moves the cursor one beat later.")),
        C("time", _("Previous beat"), "Ctrl+PageUp", "studio:step_beat", (-1,),
          _("Moves the cursor one beat earlier.")),
        C("time", _("Next bar"), "PageDown", "studio:step_bar", (1,),
          _("Moves the cursor to the next bar.")),
        C("time", _("Previous bar"), "PageUp", "studio:step_bar", (-1,),
          _("Moves the cursor to the start of this bar, then to the one before.")),
        C("time", _("Beginning"), "Home", "studio:go_start", (),
          _("Moves the cursor to the beginning of the project.")),
        C("time", _("End of the project"), "End", "studio:go_end", (),
          _("Moves the cursor to the end of the last item.")),
        C("time", _("Go to bar"), "G", "window:go_to_bar", (), _("Asks for a bar number.")),
        C("time", _("Coarser grid"), "Ctrl+,", "studio:cycle_grid", (-1,),
          _("Makes the steps longer.")),
        C("time", _("Finer grid"), "Ctrl+.", "studio:cycle_grid", (1,),
          _("Makes the steps shorter.")),
        C("time", _("Selection starts here"), "[", "studio:mark_selection", ("start",),
          _("Sets the start of the time selection. It also works while playing.")),
        C("time", _("Selection ends here"), "]", "studio:mark_selection", ("end",),
          _("Sets the end of the time selection. It also works while playing.")),
        C("time", _("Select the time of the items"), "Ctrl+[", "studio:select_time_of_items", (),
          _("Selects the time from the first to the last selected item.")),
        C("time", _("Add marker"), "M", "studio:add_marker", (),
          _("Puts a marker at the cursor, or where the music is now.")),
        C("time", _("Name marker"), "Shift+M", "window:name_marker", (),
          _("Names the marker here, or puts a new one with a name.")),
        C("time", _("Next marker"), ".", "studio:step_marker", (1,),
          _("Goes to the next marker or edge of a region.")),
        C("time", _("Previous marker"), ",", "studio:step_marker", (-1,),
          _("Goes to the previous marker or edge of a region.")),
        C("time", _("Markers and regions"), "Ctrl+Shift+M", "window:markers", (),
          _("Lists all markers and regions to go to, rename or delete.")),
        C("time", _("Region from the time selection"), "Ctrl+R", "window:add_region", (),
          _("Names the selected time, for instance Verse. Regions can be rendered one by one.")),
        C("time", _("Tempo"), "T", "window:tempo", (),
          _("Sets the tempo, or a change of tempo at the cursor.")),
        C("time", _("Tap tempo"), "Shift+T", "studio:tap_tempo", (),
          _("Press it on the beat, at least three times.")),
        C("time", _("Metre"), "", "window:meter", (),
          _("Sets the time signature from this bar on, for example 10 8 for samai.")),
        C("time", _("Insert empty time"), "", "window:insert_time", (),
          _("Moves everything after the cursor later, on every track.")),
        C("time", _("Remove the selected time"), "", "studio:remove_time", (),
          _("Cuts the selected time out of every track and closes the gap.")),
        C("time", _("Where am I"), "W", "window:where", (),
          _("Says the position, the track and the item. Pressed twice, it opens everything in a "
            "text you can read.")),

        # ---- play ----
        C("play", _("Play or stop"), "Space", "studio:play_stop", (),
          _("Plays from the cursor. Pressed again it stops, and the cursor stays.")),
        C("play", _("Pause"), "Ctrl+Space", "studio:pause", (),
          _("Stops and leaves the cursor where the music was.")),
        C("play", _("Play the time selection"), "Shift+Enter", "studio:play_selection", (),
          _("Plays only the selected time, once.")),
        C("play", _("Record"), "R", "studio:record", (),
          _("Records on every armed track, or on this one if none is armed. Press it again to "
            "stop.")),
        C("play", _("How recordings are kept"), "Ctrl+Shift+R", "studio:cycle_record_mode", (),
          _("Switches between joining what is there, keeping takes, and replacing.")),
        C("play", _("Loop"), "L", "studio:toggle_loop", (),
          _("Repeats the time selection. When recording, every round becomes a take.")),
        C("play", _("Punch recording"), "Shift+P", "studio:toggle_punch", (),
          _("Records only inside the time selection, while the rest plays.")),
        C("play", _("Metronome"), "C", "studio:toggle_metronome", (),
          _("Switches the metronome on or off.")),
        C("play", _("Metronome loudness"), "", "window:metronome", (),
          _("Sets how loud the metronome is.")),
        C("play", _("Count-in"), "Shift+C", "studio:set_count_in", (),
          _("Counts from none to four bars before recording.")),
        C("play", _("Step input"), "Shift+I", "studio:toggle_step_input", (),
          _("Writes notes one after another as you play them, each one grid step long.")),
        C("play", _("Rest in step input"), "Shift+Right", "studio:step_rest", (),
          _("Leaves one grid step empty.")),
        C("play", _("Play the keyboard"), "F9", "window:toggle_keys", (),
          _("Turns the letters and digits into musical keys in the maqam of the project. Press it "
            "again to get the commands back.")),

        # ---- plug-ins ----
        C("fx", _("Plug-ins of this track"), "P", "window:chain", (),
          _("Lists the track's plug-ins: add, remove, order, settings, presets.")),
        C("fx", _("Plug-ins of the master"), "Ctrl+P", "window:master_chain", (),
          _("Lists the plug-ins that treat the whole mix.")),
        C("fx", _("Instrument settings"), "Alt+Enter", "window:instrument_params", (),
          _("Opens the parameters of the track's first plug-in.")),
        C("fx", _("Instrument presets"), "Alt+P", "window:instrument_presets", (),
          _("Opens the presets of the track's first plug-in.")),
        C("fx", _("Load crashed plug-ins again"), "Ctrl+Shift+P", "studio:reload_crashed", (),
          _("Starts every plug-in that is not running, with its last settings.")),
        C("fx", _("Search the computer for plug-ins"), "", "window:scan", (),
          _("Looks for VST3, CLAP and VST2 plug-ins. Each is tested in a separate program, so a "
            "bad one does no harm.")),
        C("fx", _("Folders to search"), "", "window:plugin_folders", (),
          _("Adds folders where your plug-ins are.")),

        # ---- automation ----
        C("auto", _("Automation of this track"), "A", "window:automation", (),
          _("Lists the automation points of the track: add, change, remove, ramps.")),
        C("auto", _("Write by moving faders"), "Shift+A", "studio:cycle_automation_mode", (),
          _("Switches between read, touch and latch. It goes back to read when the music stops.")),

        # ---- maqam ----
        C("maqam", _("Maqam"), "Q", "window:maqam", (),
          _("Sets the maqam and its tonic, for the project or from the cursor on. Notes already "
            "written keep their tuning.")),
        C("maqam", _("Intonation"), "", "window:intonation", (),
          _("Chooses whose quarter tones the maqam tools use, for example Egyptian or Syrian.")),
        C("maqam", _("Add rhythm"), "Shift+Q", "window:iqaa", (),
          _("Makes tracks that play an iqa: darbuka, riqq and daff, with fills if you like.")),
        C("maqam", _("Add drone"), "", "studio:add_drone", (),
          _("Makes a track that holds the tonic and the fifth and follows the maqam.")),
        C("maqam", _("Double the melody"), "", "window:double", (),
          _("Lets another instrument play the same item a little freely, as in a takht.")),
        C("maqam", _("Which maqam is this"), "Ctrl+Q", "studio:identify_maqam", (),
          _("Says which maqam the notes of the item seem to be in.")),
        C("maqam", _("Concert pitch"), "", "window:concert_pitch", (),
          _("Sets the frequency of A.")),

        # ---- levels ----
        C("levels", _("Level of this track"), "V", "studio:peak_text", (),
          _("Says the level now and the highest since play began.")),
        C("levels", _("Level of the master"), "Shift+V", "studio:peak_text", ("master",),
          _("Says the level of the whole mix.")),
        C("levels", _("Loudness"), "Ctrl+Shift+L", "studio:loudness_text", (),
          _("Says the loudness of the mix in LUFS and its true peak.")),
        C("levels", _("Gain reduction"), "", "studio:reduction_text", (),
          _("Says how much the compressors, gates and limiters of this track turn it down.")),
        C("levels", _("Compare the tracks"), "Ctrl+Shift+V", "studio:compare_levels", (),
          _("Names the tracks from the loudest to the softest.")),
        C("levels", _("Go to the loudest moment"), "Ctrl+Shift+J", "studio:go_loudest", (),
          _("Moves the cursor to where this track was loudest.")),
        C("levels", _("Announce clipping"), "", "studio:toggle_peak_watch", (),
          _("Speaks up once when a track or the mix gets too loud.")),

        # ---- options ----
        C("options", _("Sound device"), "", "window:device", (),
          _("Chooses the sound card, its rate and its delay.")),
        C("options", _("State of the audio engine"), "Ctrl+Shift+E", "studio:engine_text", (),
          _("Says the sound device, the processor load and the dropouts.")),
        C("options", _("Start the audio engine again"), "", "window:restart_engine", (),
          _("Starts the engine after it gave up, and restores the project.")),
        C("options", _("Hear notes while editing"), "", "window:toggle_preview", (),
          _("Plays each note as you reach or change it.")),
        C("options", _("Speak markers while playing"), "", "window:toggle_marker_speech", (),
          _("Says the name of every marker the music passes.")),
        C("options", _("Keep exclusive mode"), "Ctrl+Shift+Enter", "studio:keep_exclusive", (),
          _("Confirms exclusive mode while it is being tried.")),

        # ---- help ----
        C("help", _("Help for this place"), "F1", "window:help", (),
          _("Explains where you are and the most useful keys here.")),
        C("help", _("Find a command"), "F3", "window:find_command", (),
          _("Search all commands by a word and run one.")),
        C("help", _("Describe keys"), "F12", "window:toggle_key_help", (),
          _("While it is on, every key says what it does instead of doing it.")),
        C("help", _("All commands and keys"), "Shift+F1", "window:key_list", (),
          _("Opens the list of all commands with their keys as text.")),
    ]
