# -*- coding: UTF-8 -*-
# Maqam Keyboard — an accessible Arabic/oriental musical keyboard for NVDA.
#
# Turns the computer keyboard into a quarter-tone maqam instrument that speaks
# through NVDA. All 20 maqamat with exact quarter tones, the jins/murakkab
# system (build فروع live), transpose, flat/half-flat accidentals, 20
# instruments, and dum-tak rhythm patterns.
#
# Audio is synthesized in pure Python (synth.py) and played via winmm, so the
# add-on has no external dependencies and is easy to share as one
# .nvda-addon file.
#
# Keys are captured by PHYSICAL POSITION (scan code) via NVDA's supported
# inputCore.decide_handleRawKey extension point, so any keyboard language
# plays identically. Capture is only active while play mode is on, and we
# never block keys we don't explicitly use, so the user's keyboard is never
# disabled.

import copy
import os
import re
import sys
import struct
import threading
import time
import json

import globalPluginHandler
import ui
from scriptHandler import script

# ---------------------------------------------------------------------------
# Translations.
#
# NVDA does NOT give an add-on a translated _() for free. Every module in an
# add-on that uses _() must call addonHandler.initTranslation(), which installs
# a _() bound to THIS add-on's own catalogue (locale/<lang>/LC_MESSAGES/nvda.mo).
# Without this call, _() silently falls through to NVDA's core catalogue, which
# knows nothing about our strings, so every string stays English no matter how
# complete the translation is. That was exactly the bug: the Arabic .mo was fine,
# but nothing was ever looked up in it.
#
# Guarded so the module still imports outside NVDA (for offline testing), where
# we fall back to an identity _().
try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    import builtins
    if not hasattr(builtins, "_"):
        builtins._ = lambda s: s

try:
    import inputCore
except Exception:
    inputCore = None

try:
    from logHandler import log as _nvda_log
except Exception:
    _nvda_log = None


def _log_failure(what):
    """Note the exception being handled in NVDA's log. A failure that is caught
    so it cannot harm the screen reader must still leave a trace."""
    if _nvda_log is not None:
        try:
            _nvda_log.error("Maqamusic: " + what, exc_info=True)
        except Exception:
            pass


# NVDA's user config directory — recordings are saved here so they persist
# across sessions. Guarded so the module still imports for standalone testing.
try:
    import globalVars
    _CONFIG_DIR = globalVars.appArgs.configPath
except Exception:
    globalVars = None
    _CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".maqamKeyboard")


def _recordings_dir():
    """Folder where saved recordings live; created on demand."""
    d = os.path.join(_CONFIG_DIR, "maqamKeyboard", "recordings")
    try:
        if not os.path.isdir(d):
            os.makedirs(d)
    except Exception:
        pass
    return d


def _web_html_path():
    """Path to the bundled WebAudio simulator HTML inside the add-on."""
    return os.path.join(os.path.dirname(__file__), "web", "maqam.html")


def _path_to_url(path):
    """Turn a local filesystem path into a file:// URL the WebView can load."""
    try:
        import urllib.request, urllib.parse
        return urllib.parse.urljoin("file:", urllib.request.pathname2url(path))
    except Exception:
        p = path.replace("\\", "/")
        if not p.startswith("/"):
            p = "/" + p
        return "file://" + p

# NVDA config + settings GUI (guarded so the module still imports for testing)
try:
    import config
    import gui
    from gui import settingsDialogs
    import wx
    _HAVE_GUI = True
except Exception:
    config = None
    gui = None
    settingsDialogs = None
    wx = None
    _HAVE_GUI = False

_thisdir = os.path.dirname(__file__)
if _thisdir not in sys.path:
    sys.path.insert(0, _thisdir)

import maqamat as MAQ
import synth as SYNTH
import iqaat as IQ
import saynames as NAMES     # how a name is said in the language NVDA speaks
import sayreasons as REASONS

# Scala tuning export and the taqsim outline generator (pure Python, optional).
try:
    import scala as SCALA
except Exception:
    SCALA = None
try:
    import taqsim as TAQSIM
except Exception:
    TAQSIM = None

# The SoundFont (sample-playback) engine is optional; importing it must never
# break the add-on if something about it is unavailable.
try:
    import sfengine as SF_ENGINE
except Exception:
    SF_ENGINE = None

# SFZ multisample engine (pure Python, reuses the SoundFont voice renderer).
try:
    import sfzengine as SFZ_ENGINE
except Exception:
    SFZ_ENGINE = None

# the audio engine as the short way from key to sound, and its settings
try:
    import enginelink as ENGINELINK
    import livesound as LIVESOUND
    import latency as LATENCY
except Exception:
    ENGINELINK = LIVESOUND = LATENCY = None

# keyboard sound sets (Korg, Yamaha and others): the library and what plays them
import soundlibrary as SOUNDLIB

try:
    import midiinput as MIDI_IN
except Exception:
    MIDI_IN = None

# audio <-> MIDI conversion (pure-Python DSP; FFmpeg used for MP3 when present)
try:
    import transcribe as TRANSCRIBE
except Exception:
    TRANSCRIBE = None
try:
    import renderaudio as RENDERAUDIO
except Exception:
    RENDERAUDIO = None
try:
    import audiodsp as AUDIODSP
except Exception:
    AUDIODSP = None

# The studio effects rack (real biquad EQ, compressor, delay, modulation...).
# Pure Python, no dependencies — this is what finally APPLIES an EQ curve to
# actual samples instead of merely storing it.
try:
    import fx as FX
except Exception:
    FX = None

# Optional native audio: VST plug-ins and low-latency SoundFont playback through
# the BASS libraries, IF the user has installed them. Runs in a separate process
# so a misbehaving plug-in can never take NVDA down with it. Entirely optional —
# everything works without it.
try:
    import nativebridge as NATIVE
except Exception:
    NATIVE = None

# FluidSynth: a real, mature LGPL SoundFont synthesizer. Optional — the add-on's
# own engines work without it — but when the DLL is present it gives markedly
# better SoundFont sound, correct sample looping, and a master volume that
# actually takes effect everywhere.
try:
    import fluidsynth as FLUID
except Exception:
    FLUID = None

# FluidSynth-backed SoundFont engine. A drop-in for the pure-Python SFEngine that
# plays through FluidSynth when it is installed, giving the ORDINARY SoundFont
# path (play mode, mixer, MIDI files) correct sample looping and an instant
# master volume — the two rough edges of the pure-Python engine. Optional in
# every direction: if FluidSynth or this module is missing, the built-in engine
# is used exactly as before.
try:
    import fluidengine as FLUIDENGINE
except Exception:
    FLUIDENGINE = None

# Provisioning for the optional native libraries (FluidSynth, BASS): checks what
# is installed and installs downloaded DLLs into place for the user.
try:
    import nativeprovision as NATIVEPROVISION
except Exception:
    NATIVEPROVISION = None

# A browsable library of free VST instruments to download and use.
try:
    import vstlibrary as VSTLIBRARY
except Exception:
    VSTLIBRARY = None

# From 3.3 Maqamusic targets 64-bit NVDA (2026.1 and later) only. That is what
# lets us use modern 64-bit libraries without maintaining a parallel 32-bit path
# for everything. The manifest already refuses to install on older NVDA; this is
# a second, clearer check in case the add-on is run some other way.
try:
    import ctypes as _ct
    IS_64BIT = (_ct.sizeof(_ct.c_void_p) == 8)
except Exception:
    IS_64BIT = True

# 3.0 foundations (music model, MIDI files, player, menu bar). Imported
# defensively so they never break the running add-on while they mature.
try:
    import score as SCORE
except Exception:
    SCORE = None
try:
    import midifile as MIDIFILE
except Exception:
    MIDIFILE = None
try:
    import player as PLAYER
except Exception:
    PLAYER = None
try:
    import menubar as MENUBAR
except Exception:
    MENUBAR = None
try:
    import session as SESSION
except Exception:
    SESSION = None
# V3 sheet-music and editing backbone (dormant; see V3_FEATURES_ENABLED).
try:
    import musicxml as MUSICXML
except Exception:
    MUSICXML = None
try:
    import abcnotation as ABCNOTATION
except Exception:
    ABCNOTATION = None
try:
    import editor as EDITOR
except Exception:
    EDITOR = None
try:
    import maqamanalysis as MAQAMANALYSIS
except Exception:
    MAQAMANALYSIS = None
try:
    import midiplayer as MIDIPLAYER
except Exception:
    MIDIPLAYER = None
try:
    import transforms as TRANSFORMS
except Exception:
    TRANSFORMS = None
try:
    import mixing as MIXING
except Exception:
    MIXING = None
try:
    import automation as AUTOMATION
except Exception:
    AUTOMATION = None
try:
    import arrangement as ARRANGEMENT
except Exception:
    ARRANGEMENT = None
try:
    import maqamtheory as THEORY
except Exception:
    THEORY = None
try:
    import editorwindow as EDITORWINDOW
except Exception:
    EDITORWINDOW = None
try:
    import midtools as MIDTOOLS
except Exception:
    MIDTOOLS = None
try:
    import trainer as TRAINER
except Exception:
    TRAINER = None
try:
    import ornaments as ORNAMENTS
except Exception:
    ORNAMENTS = None
try:
    import mqm as MQM
except Exception:
    MQM = None


# The General MIDI program that stands for each built-in instrument, in the order
# of synth.INSTRUMENTS, so that a layer or recording made with the built-in sound
# leaves the add-on as a MIDI file with a fitting instrument.
_BUILTIN_GM = (
    107, 24, 105, 15, 77, 21, 48, 19, 110, 75, 25, 111, 20, 42, 12, 89, 14, 4,
    32, 52, 106, 40, 26, 104, 71, 56, 73, 92, 68, 95, 10, 109)


def _builtin_to_gm(index):
    return _BUILTIN_GM[index] if 0 <= index < len(_BUILTIN_GM) else 0


if PLAYER is not None:
    class _BuiltinEngine(PLAYER.EngineAdapter):
        """The built-in sound as a player engine that knows which built-in
        instrument each part was really played with. The GM numbers in a score only
        lead back to the nearest family, so a saz layer came back as an oud."""

        def __init__(self, synth, instrument_index=0, voices=None):
            super(_BuiltinEngine, self).__init__(synth, instrument_index)
            self._voices = dict(voices or {})

        def set_program(self, gm_program):
            if gm_program in self._voices:
                self.instrument_index = self._voices[gm_program]
            else:
                super(_BuiltinEngine, self).set_program(gm_program)

        def note_on(self, freq, velocity=100, program=None, bank=None, pan=None):
            if program in self._voices:
                inst = self._voices[program]
                try:
                    return self._synth.play(inst, freq, short=False, loop=True,
                                            pan=self.pan if pan is None else pan,
                                            velocity=velocity)
                except Exception:
                    return None
            return super(_BuiltinEngine, self).note_on(freq, velocity, program, bank, pan)


def _bundled_soundfont_path():
    """Path to the General MIDI SoundFont bundled with the add-on."""
    return os.path.join(os.path.dirname(__file__), "soundfonts", "maqam_gm.sf2")

# Persistent settings live under config.conf["maqamKeyboard"]. The spec gives
# each its type and default. These become the startup defaults the user can
# change in NVDA's Settings dialog.
CONFIG_SECTION = "maqamKeyboard"
CONFIG_SPEC = {
    # NOTE: keep these maxima comfortably ABOVE the current counts. They were
    # previously pinned to the exact list lengths (19 / 31), which meant a newly
    # added maqam or instrument could not be saved as the default at all — the
    # Percussion Kit (index 32) was silently unsavable for exactly this reason.
    # The code clamps to the real list length at load, so a generous ceiling is
    # safe and stops this class of bug recurring.
    "defaultMaqam": "integer(default=0,min=0,max=99)",
    "defaultInstrument": "integer(default=0,min=0,max=99)",
    # optional folder holding the user's BASS DLLs for native/VST support
    "nativeDir": "string(default='')",
    # Path to a 32-bit python.exe, used to run a second helper for 32-bit VST
    # plug-ins (most VST2 instruments are 32-bit and cannot load in the 64-bit
    # host). Empty means 32-bit plug-ins are unsupported until the user sets it.
    "python32": "string(default='')",
    "defaultRhythm": "integer(default=5,min=0,max=99)",
    "speakNotes": "boolean(default=False)",
    "speakNoteNames": "boolean(default=True)",   # speak note name vs. degree only
    "noSustain": "boolean(default=False)",
    "tempo": "integer(default=100,min=40,max=240)",
    "masterVolume": "integer(default=80,min=10,max=100)",
    "transpose": "integer(default=0,min=-12,max=12)",
    "announceOnPlayModeStart": "boolean(default=True)",
    # --- additional customization ---
    "defaultOctaveShift": "integer(default=0,min=-2,max=2)",   # starting register
    "droneVolume": "integer(default=70,min=10,max=100)",       # ison loudness
    "rhythmVolume": "integer(default=70,min=10,max=100)",      # percussion loudness
    "rhythmOrnaments": "boolean(default=False)",  # play ornamented (filled) iqa' patterns
    "stereoWidth": "boolean(default=True)",       # widen the built-in engine's output to true stereo
    "latencyMode": "string(default='auto')",  # a key of latency.MODES
    "latencyDevices": "string(default='')",   # what was learnt about each sound device
    "soundfontWasapi": "boolean(default=False)",  # SoundFont engine outputs via NVDA's WASAPI (nvwave)
    # When FluidSynth is installed, use it as the engine BEHIND ordinary SoundFont
    # playback (stable looping, instant master volume). On by default so the user
    # simply benefits once they install it; set False to force the pure-Python
    # engine even when FluidSynth is present.
    "preferFluidSynth": "boolean(default=True)",
    "scaleSpeak": "boolean(default=True)",      # speak degree names during play-scale
    "announceAccidentals": "boolean(default=True)",   # say "flat"/"half-flat" with notes
    "startDroneOn": "boolean(default=False)",   # turn drone on automatically with play mode
    "wrapSelection": "boolean(default=True)",   # maqam/instrument lists wrap around
    "noteSpeechInterrupt": "boolean(default=False)",  # interrupt speech on each note
    # whose quarter tones the keyboard plays: a key of maqamat.INTONATIONS. Free
    # text, so that a name from a newer version is ignored and not an error.
    "intonation": "string(default='24tet')",
    "concertPitch": "integer(default=440,min=415,max=466)",  # A4 reference in Hz
    "reverbOn": "boolean(default=False)",            # algorithmic reverb on/off
    "reverbAmount": "integer(default=25,min=0,max=80)",  # wet mix percent
    "engineMode": "option('builtin','webaudio','soundfont',default='builtin')",  # sound engine
    "soundfontProgram": "integer(default=0,min=0,max=127)",  # GM program for SF engine
    "soundfontPath": "string(default='')",  # currently selected .sf2 (empty = bundled)
    "soundfontList": "string(default='')",  # saved library: newline-separated 'path\tname' entries
    "midiSnapToMaqam": "boolean(default=True)",  # snap MIDI notes to the maqam scale
    "echoOn": "boolean(default=False)",          # stereo ping-pong echo
    "echoAmount": "integer(default=32,min=0,max=80)",   # echo wet mix percent
    "echoTime": "integer(default=300,min=40,max=1000)", # echo delay in ms
    "instrumentSpeechInterrupt": "boolean(default=True)",  # interrupt speech when switching instruments
    "layerCountIn": "boolean(default=True)",  # metronome count-in before recording a layer
    "preset1": "string(default='')",   # saved setups (maqam/jins/instrument/tempo)
    "preset2": "string(default='')",
    "preset3": "string(default='')",
    "bendRange": "integer(default=2,min=1,max=12)",   # max pitch-wheel bend in semitones
    "bendStep": "integer(default=50,min=10,max=200)", # bend per key press, in cents
    "messageSpeechInterrupt": "boolean(default=True)",  # interrupt speech for add-on messages
    "midiAutoPlay": "boolean(default=True)",  # play a MIDI file immediately on opening it
    "soundfontForMidi": "boolean(default=True)",  # play MIDI files through the SoundFont engine (like a normal MIDI player) regardless of the selected engine
    # --- audio <-> MIDI conversion ---
    "transcribeSensitivity": "integer(default=50,min=0,max=100)",  # audio->MIDI sensitivity
    "transcribeMaqamMode": "boolean(default=True)",  # keep quarter tones when transcribing
    "transcribeDetectTempo": "boolean(default=True)",  # estimate the tempo of a transcription
    "transcribeMinMs": "integer(default=70,min=20,max=500)",  # drop notes shorter than this
    "audioBitrate": "integer(default=192,min=64,max=320)",  # MP3/compressed bitrate (kbps)
    "renderTailMs": "integer(default=1000,min=0,max=5000)",  # reverb/decay tail added when rendering
    # --- more keyboard/playing customizations ---
    "keyVelocity": "integer(default=100,min=1,max=127)",  # velocity for played notes
    "velocityFromRow": "boolean(default=False)",  # louder on the upper rows, softer on the lower
    "sustainReleaseMs": "integer(default=120,min=10,max=1500)",  # how long a released note rings
    "droneNote": "option('tonic','fifth','tonic+fifth',default='tonic')",  # what the drone plays
    "clickVolume": "integer(default=60,min=0,max=100)",  # metronome/rhythm click loudness
    "beepOnMaqamChange": "boolean(default=False)",  # short confirming beep when the maqam changes
    "octaveShiftKeys": "boolean(default=True)",  # allow the octave shift shortcut keys
    "showToastMessages": "boolean(default=True)",  # brief on-screen (braille/visual) confirmations
    "highContrastReadout": "boolean(default=False)",  # simpler, terser spoken read-outs
}


def _init_config():
    if config is None:
        return
    try:
        config.conf.spec[CONFIG_SECTION] = CONFIG_SPEC
    except Exception:
        pass


def _cfg(key, fallback):
    if config is None:
        return fallback
    try:
        return config.conf[CONFIG_SECTION][key]
    except Exception:
        return fallback


# ---- PHYSICAL key layout by scan code (PC set-1 codes, language-independent) ----
SCAN_ROWS = [
    [0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1B],  # Q row +2
    [0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28],        # A row +1
    [0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35],              # Z row base
]
ROW_OCTAVE = {0: 2, 1: 1, 2: 0}
SCAN_POS = {}
for _ri, _row in enumerate(SCAN_ROWS):
    for _col, _sc in enumerate(_row):
        SCAN_POS[_sc] = (_col, ROW_OCTAVE[_ri])

SCAN_NUMS = {0x02: 0, 0x03: 1, 0x04: 2, 0x05: 3, 0x06: 4,
             0x07: 5, 0x08: 6, 0x09: 7, 0x0A: 8, 0x0B: 9}

# Map the printable characters of a US-QWERTY layout to the SAME physical scan
# codes the music keyboard uses, so a sub-window (e.g. the practice game) that
# only sees typed characters can still trigger the exact same notes. Rows match
# SCAN_ROWS above. This is only a convenience for windows that receive characters
# rather than raw scan codes; the main keyboard hook still works by scan code and
# is layout-independent.
_CHAR_ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"]
CHAR_TO_SCAN = {}
for _ri, _chars in enumerate(_CHAR_ROWS):
    _row = SCAN_ROWS[_ri]
    for _ci, _cch in enumerate(_chars):
        if _ci < len(_row):
            CHAR_TO_SCAN[_cch] = _row[_ci]

# Physical scan code (PC set-1) for each key NAME used in command gestures, so we
# can recognise a command chord by physical position — independent of keyboard
# language, exactly like the note keys. Letters here collide with note-key scan
# codes on purpose: while play mode is on we tell them apart by whether a command
# modifier (NVDA / Ctrl / Alt) is held, and capture the command chords outright so
# they override any conflicting NVDA or third-party shortcut.
KEYNAME_SCAN = {
    "a": 0x1E, "b": 0x30, "c": 0x2E, "d": 0x20, "e": 0x12, "f": 0x21, "g": 0x22,
    "h": 0x23, "i": 0x17, "j": 0x24, "k": 0x25, "l": 0x26, "m": 0x32, "n": 0x31,
    "o": 0x18, "p": 0x19, "q": 0x10, "r": 0x13, "s": 0x1F, "t": 0x14, "u": 0x16,
    "v": 0x2F, "w": 0x11, "x": 0x2D, "y": 0x15, "z": 0x2C,
    "equal": 0x0D, "minus": 0x0C, "space": 0x39, "escape": 0x01,
    "backspace": 0x0E, "home": 0x47, "comma": 0x33, "period": 0x34,
    "pageup": 0x49, "pagedown": 0x51,
    "uparrow": 0x48, "downarrow": 0x50, "leftarrow": 0x4B, "rightarrow": 0x4D,
    "delete": 0x53, "insert": 0x52, "end": 0x4F,
}
# Key names whose scan code is an EXTENDED key (the 0xE0-prefixed set): arrows,
# navigation cluster. We match these only when the extended flag is set, so the
# numpad equivalents don't trigger them.
KEYNAME_EXTENDED = {"home", "pageup", "pagedown",
                    "uparrow", "downarrow", "leftarrow", "rightarrow",
                    "delete", "insert", "end"}

# Scan codes that are "letter-like" command targets beyond the note grid and
# number row: function keys, navigation cluster, punctuation used by commands.
# Used to decide which stray modified chords to swallow during play mode so a
# conflicting global shortcut cannot fire.
_CAPTURABLE_SCANS = set([
    0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44,  # F1..F10
    0x57, 0x58,                                                  # F11, F12
    0x47, 0x48, 0x49, 0x4B, 0x4D, 0x4F, 0x50, 0x51, 0x52, 0x53,  # nav cluster + arrows
    0x33, 0x34, 0x0C, 0x0D, 0x1A, 0x1B, 0x27, 0x28, 0x29, 0x2B,  # punctuation
])

VK_SHIFT = (0x10, 0xA0, 0xA1)
VK_CONTROL = (0x11, 0xA2, 0xA3)
VK_ALT = (0x12, 0xA4, 0xA5)
VK_LWIN = (0x5B, 0x5C)
_MODIFIER_VKS = frozenset(VK_SHIFT + VK_CONTROL + VK_ALT + VK_LWIN)

# Scan codes of the navigation cluster. With the extended flag these are the
# arrows and Home/End block, without it the number pad.
_NAV_SCANS = frozenset([0x47, 0x48, 0x49, 0x4B, 0x4D, 0x4F, 0x50, 0x51, 0x52, 0x53])

# Commands that make sense again and again while their keys are held. Every other
# command runs once per press: a held "record" or "play" chord must not switch
# itself on and off with the keyboard's auto-repeat.
_REPEATING_COMMANDS = frozenset([
    "nextMaqam", "prevMaqam", "nextInstrument", "prevInstrument",
    "nextUpperJins", "prevUpperJins", "nextLowerJins", "prevLowerJins",
    "nextRhythm", "tempoUp", "tempoDown", "volumeUp", "volumeDown",
    "nextInstrumentBank", "prevInstrumentBank",
    "prevSavedRecording", "nextSavedRecording",
    "editNextNote", "editPrevNote", "editPitchUp", "editPitchDown",
    "editLonger", "editShorter", "editLouder", "editQuieter",
    "editNudgeEarlier", "editNudgeLater",
    "mixSelectNext", "mixSelectPrev", "mixVolumeUp", "mixVolumeDown",
    "mixPanLeft", "mixPanRight", "arrangeMore", "arrangeFewer",
])

# Windows repeats a held key at most about a second after the first press, so a
# press later than this is a new one whose key-up was lost (a secure desktop or
# the lock screen swallows it).
_KEY_REPEAT_WINDOW = 2.0

# A reference to the running plugin instance, so the settings panel's
# "open enhanced engine" button can reach it.
_ACTIVE_PLUGIN = [None]


def _windows_says_up(vkCode):
    """True if Windows is sure this key is not held."""
    try:
        import ctypes
        return not ctypes.windll.user32.GetKeyState(vkCode) & 0x8000
    except Exception:
        return False


def _time_now():
    """Monotonic seconds, for ordering key presses. Never raises."""
    try:
        return time.perf_counter()
    except Exception:
        return time.time()

# Version 3.0 is being built up gradually in the codebase: the music model
# (score), MIDI file read/write (midifile), the multi-engine player (player),
# the multi-track overdub session (session), and the menu bar (menubar) all
# exist and are tested. They are the backbone of the future 3.0 "music producer"
# release — a full accessible MIDI editor, multi-track layering studio, and
# sheet-music import/export. None of it is exposed to the user yet: the commands
# below are present so the backbone can grow and be tested, but this flag keeps
# them inert until 3.0 is ready. Flip it to True only when 3.0 ships.
# V3 ("studio") features are now ON for the 3.0 public beta: layering/overdub,
# MIDI file play and export, notation export, maqam analysis, and the musical
# transforms. The flag remains so anything still maturing can be turned off in a
# hurry, but for 3.0 Beta the studio layer is live.
V3_FEATURES_ENABLED = True

# Editing grids for the note editor: (spoken name, fraction of a whole note).
# Used for nudging notes and for the insert length. Index 2 (quarter) is the
# default — a sensible musical step.
_EDIT_GRIDS = [
    (_("whole note"), 1.0),
    (_("half note"), 0.5),
    (_("quarter note"), 0.25),
    (_("eighth note"), 0.125),
    (_("sixteenth note"), 0.0625),
]


# NVDA+Shift+ this letter turns the keyboard on and off. It is bound in NVDA for
# switching on and in the add-on's own command table for switching off, so both
# read it from here. The letter is spelt out in the help texts too.
TOGGLE_KEY = "p"


class GlobalPlugin(globalPluginHandler.GlobalPlugin):

    scriptCategory = _("Maqamusic")

    # Gestures bound ONLY while play mode is active, so they never
    # conflict with NVDA or other add-ons when the keyboard is off.
    _FEATURE_GESTURES = {
        'kb:NVDA+shift+rightArrow': 'script_nextMaqam',
        'kb:NVDA+shift+leftArrow': 'script_prevMaqam',
        'kb:NVDA+shift+downArrow': 'script_nextInstrument',
        'kb:NVDA+shift+upArrow': 'script_prevInstrument',
        'kb:NVDA+control+rightArrow': 'script_nextUpperJins',
        'kb:NVDA+control+leftArrow': 'script_prevUpperJins',
        'kb:NVDA+control+shift+rightArrow': 'script_nextLowerJins',
        'kb:NVDA+control+shift+leftArrow': 'script_prevLowerJins',
        'kb:NVDA+shift+r': 'script_toggleRhythm',
        'kb:NVDA+control+r': 'script_nextRhythm',
        'kb:NVDA+shift+n': 'script_toggleSpeakNotes',
        'kb:NVDA+shift+w': 'script_whereAmI',
        'kb:NVDA+control+equal': 'script_tempoUp',
        'kb:NVDA+control+minus': 'script_tempoDown',
        'kb:NVDA+shift+space': 'script_stopSound',
        'kb:NVDA+shift+escape': 'script_stopAndExit',
        'kb:NVDA+control+d': 'script_toggleDrone',
        'kb:NVDA+control+m': 'script_toggleMetro',
        'kb:NVDA+control+s': 'script_toggleNoSustain',
        'kb:NVDA+control+h': 'script_toggleHoldPedal',
        'kb:NVDA+alt+downArrow': 'script_nextInstrumentBank',
        'kb:NVDA+alt+upArrow': 'script_prevInstrumentBank',
        'kb:NVDA+shift+s': 'script_announceScale',
        'kb:NVDA+control+j': 'script_announceJins',
        'kb:NVDA+control+i': 'script_announceInstrument',
        'kb:NVDA+control+shift+r': 'script_announceRhythm',
        'kb:NVDA+control+home': 'script_firstMaqam',
        'kb:NVDA+control+shift+backspace': 'script_resetAll',
        'kb:NVDA+shift+h': 'script_help',
        'kb:NVDA+control+t': 'script_testSound',
        'kb:NVDA+control+p': 'script_playScale',
        'kb:NVDA+control+shift+p': 'script_playSayr',
        'kb:NVDA+shift+i': 'script_maqamInfo',
        'kb:NVDA+control+shift+g': 'script_randomMaqam',
        'kb:NVDA+control+shift+i': 'script_chooseIntonation',
        'kb:NVDA+control+shift+n': 'script_nextIntonation',
        'kb:NVDA+control+shift+c': 'script_compareIntonations',
        'kb:NVDA+control+shift+v': 'script_toggleReverb',
        'kb:NVDA+control+shift+o': 'script_toggleEcho',
        'kb:NVDA+control+shift+x': 'script_panic',
        'kb:NVDA+alt+m': 'script_openMenu',
        'kb:NVDA+shift+e': 'script_switchEngine',
        'kb:NVDA+shift+k': 'script_toggleMidiInput',
        'kb:NVDA+shift+l': 'script_chooseInstrument',
        'kb:NVDA+shift+o': 'script_chooseMaqam',
        'kb:NVDA+shift+y': 'script_chooseRhythm',
        'kb:NVDA+shift+b': 'script_readRhythmBeats',
        'kb:NVDA+control+k': 'script_playTonic',
        'kb:NVDA+control+upArrow': 'script_octaveUp',
        'kb:NVDA+control+downArrow': 'script_octaveDown',
        'kb:NVDA+control+pageUp': 'script_volumeUp',
        'kb:NVDA+control+pageDown': 'script_volumeDown',
        'kb:NVDA+control+e': 'script_toggleRecord',
        'kb:NVDA+control+y': 'script_playRecording',
        'kb:NVDA+control+shift+e': 'script_clearRecording',
        'kb:NVDA+control+w': 'script_saveRecording',
        'kb:NVDA+control+comma': 'script_prevSavedRecording',
        'kb:NVDA+control+period': 'script_nextSavedRecording',
        'kb:NVDA+control+l': 'script_loadRecording',
        'kb:NVDA+control+delete': 'script_deleteSavedRecording',
        # ---- 3.0 "studio" features ----
        # Layering / overdub
        'kb:NVDA+alt+l': 'script_toggleLayer',
        'kb:NVDA+alt+p': 'script_playLayers',
        'kb:NVDA+alt+z': 'script_undoLayer',
        'kb:NVDA+alt+c': 'script_clearLayers',
        'kb:NVDA+alt+shift+l': 'script_exportLayers',
        # MIDI file play / export
        'kb:NVDA+alt+o': 'script_playMidiFile',
        'kb:NVDA+alt+e': 'script_exportMidi',
        # Notation export
        'kb:NVDA+alt+x': 'script_exportMusicXML',
        'kb:NVDA+alt+a': 'script_exportABC',
        # Maqam analysis of the current recording
        'kb:NVDA+alt+d': 'script_analyzeMaqam',
        # Musical transforms on the current recording
        'kb:NVDA+alt+t': 'script_transposeRecording',
        'kb:NVDA+alt+r': 'script_retuneRecording',
        'kb:NVDA+alt+u': 'script_useRecording',
        'kb:NVDA+control+alt+q': 'script_quantizeRecording',
        'kb:NVDA+control+alt+w': 'script_swingRecording',
        'kb:NVDA+control+alt+h': 'script_humanizeRecording',
        'kb:NVDA+control+alt+d': 'script_addDroneToRecording',
        # tap tempo and loop
        'kb:NVDA+shift+t': 'script_tapTempo',
        'kb:NVDA+alt+j': 'script_toggleLoop',
        # articulation transforms
        'kb:NVDA+shift+j': 'script_legatoRecording',
        'kb:NVDA+shift+c': 'script_staccatoRecording',
        'kb:NVDA+shift+v': 'script_reverseRecording',
        # sub-windows with their own single-key keymaps
        'kb:NVDA+alt+n': 'script_openNoteEditorWindow',
        'kb:NVDA+alt+g': 'script_openMidiToolsWindow',
        # ---- maqam theory ----
        'kb:NVDA+alt+k': 'script_describeMaqam',
        'kb:NVDA+alt+v': 'script_describeIntervals',
        'kb:NVDA+alt+w': 'script_suggestModulations',
        'kb:NVDA+alt+y': 'script_playSayrPhrase',
        'kb:NVDA+control+shift+t': 'script_generateTaqsim',
        'kb:NVDA+alt+shift+s': 'script_exportScala',
        'kb:NVDA+alt+shift+z': 'script_loadSFZ',
        # sounds and styles from other keyboards
        'kb:NVDA+alt+shift+k': 'script_loadSounds',
        'kb:NVDA+alt+shift+r': 'script_reportLatency',
        'kb:NVDA+alt+shift+t': 'script_testSoundDevice',
        'kb:NVDA+alt+shift+n': 'script_nextStylePart',
        'kb:NVDA+alt+shift+e': 'script_endStyle',
        # ---- studio: effects rack and native plug-ins ----
        'kb:NVDA+alt+shift+d': 'script_openStudio',
        'kb:NVDA+alt+shift+f': 'script_effectsRack',
        'kb:NVDA+alt+shift+v': 'script_nativePlugins',
        'kb:NVDA+alt+h': 'script_maqamCharacter',
        'kb:NVDA+alt+f': 'script_maqamFamily',
        'kb:NVDA+alt+b': 'script_openPractice',
        'kb:NVDA+shift+u': 'script_toggleJamAlong',
        'kb:NVDA+alt+q': 'script_pieceStatistics',
        # ---- note editor (a spoken, keyboard-driven note editor) ----
        'kb:NVDA+control+alt+n': 'script_editNextNote',
        'kb:NVDA+control+alt+b': 'script_editPrevNote',
        'kb:NVDA+control+alt+home': 'script_editFirstNote',
        'kb:NVDA+control+alt+end': 'script_editLastNote',
        'kb:NVDA+control+alt+i': 'script_editPitchUp',
        'kb:NVDA+control+alt+k': 'script_editPitchDown',
        'kb:NVDA+control+alt+l': 'script_editLonger',
        'kb:NVDA+control+alt+o': 'script_editShorter',
        'kb:NVDA+control+alt+u': 'script_editLouder',
        'kb:NVDA+control+alt+j': 'script_editQuieter',
        'kb:NVDA+control+alt+r': 'script_editNudgeEarlier',
        'kb:NVDA+control+alt+t': 'script_editNudgeLater',
        'kb:NVDA+control+alt+v': 'script_editQuarterFlat',
        'kb:NVDA+control+alt+y': 'script_editQuarterSharp',
        'kb:NVDA+control+alt+c': 'script_editNatural',
        'kb:NVDA+control+alt+x': 'script_editDeleteNote',
        'kb:NVDA+control+alt+z': 'script_editUndo',
        'kb:NVDA+control+alt+insert': 'script_editInsertNote',
        'kb:NVDA+shift+g': 'script_editCycleGrid',
        'kb:NVDA+shift+z': 'script_editRedo',
        'kb:NVDA+shift+q': 'script_editWhereAmI',
        'kb:NVDA+alt+i': 'script_describeMidi',
        'kb:NVDA+alt+s': 'script_stopStudio',
        # dedicated MIDI player (independent of the studio editing commands)
        'kb:NVDA+alt+space': 'script_midiPlayPause',
        'kb:NVDA+alt+comma': 'script_midiPrevFile',
        'kb:NVDA+alt+period': 'script_midiNextFile',
        # ---- mixer (per-layer volume / pan / mute / solo) ----
        'kb:NVDA+control+alt+downArrow': 'script_mixSelectNext',
        'kb:NVDA+control+alt+upArrow': 'script_mixSelectPrev',
        'kb:NVDA+control+alt+pageUp': 'script_mixVolumeUp',
        'kb:NVDA+control+alt+pageDown': 'script_mixVolumeDown',
        'kb:NVDA+control+alt+leftArrow': 'script_mixPanLeft',
        'kb:NVDA+control+alt+rightArrow': 'script_mixPanRight',
        'kb:NVDA+control+alt+m': 'script_mixToggleMute',
        'kb:NVDA+control+alt+s': 'script_mixToggleSolo',
        'kb:NVDA+control+alt+p': 'script_mixPlay',
        'kb:NVDA+control+alt+backspace': 'script_mixReset',
        # ---- automation (volume fades on the selected layer) ----
        'kb:NVDA+control+alt+f': 'script_autoFadeIn',
        'kb:NVDA+control+alt+g': 'script_autoFadeOut',
        'kb:NVDA+control+alt+delete': 'script_autoClear',
        # ---- arrangement (repeat your layers into a longer piece) ----
        'kb:NVDA+control+alt+a': 'script_arrangePlay',
        'kb:NVDA+control+alt+e': 'script_arrangeExport',
        'kb:NVDA+control+alt+equal': 'script_arrangeMore',
        'kb:NVDA+control+alt+minus': 'script_arrangeFewer',
    }

    def _build_command_map(self):
        """Translate _FEATURE_GESTURES into a physical-scan-code lookup so the raw
        key hook can recognise and CAPTURE each command chord by position, before
        NVDA's gesture system runs. This is what lets the add-on's shortcuts work
        whatever the user's keyboard language, and override any conflicting NVDA
        or third-party shortcut while play mode is on (just like NVDA+Ctrl+S).

        Key: (nvda, ctrl, alt, shift, scancode, extended) -> script method name.
        """
        cmd = {}
        # The play-mode toggle must also work WHILE playing (to turn off), so add
        # it explicitly — it isn't in _FEATURE_GESTURES (which are play-mode-only).
        cmd[(True, False, False, True, KEYNAME_SCAN[TOGGLE_KEY], False)] = "togglePlayMode"
        for gest, scriptName in self._FEATURE_GESTURES.items():
            spec = gest[len("kb:"):] if gest.startswith("kb:") else gest
            parts = spec.split("+")
            keyname = parts[-1].lower()
            mods = set(p.lower() for p in parts[:-1])
            sc = KEYNAME_SCAN.get(keyname)
            if sc is None:
                continue
            ext = keyname in KEYNAME_EXTENDED
            key = (("nvda" in mods), ("control" in mods), ("alt" in mods),
                   ("shift" in mods), sc, ext)
            cmd[key] = scriptName[len("script_"):] if scriptName.startswith("script_") else scriptName
        return cmd

    def __init__(self, *args, **kwargs):
        super(GlobalPlugin, self).__init__(*args, **kwargs)
        _init_config()
        _ACTIVE_PLUGIN[0] = self
        self.synth = SYNTH.Synth()
        # the optional SoundFont (sample-playback) engine is created lazily the
        # first time the user switches to it, so it costs nothing otherwise.
        self.sf_engine = None
        self.sfz_engine = None        # the sampled instrument on the keys
        self._sfz_active = False
        self._sfz_name = self._sfz_path = ""
        self._sfz_is_kit = False
        self._latency = None          # latency.Settings, once the audio engine is there
        self._device_test = None      # a sound device test that is running
        self._samplers = SOUNDLIB.SamplerGroup()
        self._samplers_wanted = False
        self._layer_sound = ""        # the .sfz the layer being recorded is played on
        self._sampler_lock = threading.Lock()
        self._sounds = None           # behind the "Load sounds" window, once opened
        self._style = None            # a keyboard style chosen as the rhythm
        self._style_parts = "drums"
        self._style_running = None    # the StylePlayer that is the rhythm now
        self._sf_engine_path = None   # which .sf2 the current engine loaded
        self._sf_active = False
        self.sf_program = _cfg("soundfontProgram", 0)
        # optional hardware MIDI keyboard input (scaffolding; see midiinput.py)
        self.midi_in = None
        self._midi_notes = {}  # MIDI note number -> playing voice handle
        self._midi_bend = 0.0  # current pitch-bend (-1..1)
        self._midi_sustain = False  # sustain pedal state
        self._midi_sustained = []   # voices held by the sustain pedal
        self._voice_lock = threading.RLock()  # keys, MIDI and stop all touch voices
        self._glide_lock = threading.Lock()
        self._count_in = None       # stop Event of the layer count-in, if one runs
        self._playing_score = None  # what the studio player is playing
        self._layer_voices = {}     # GM program of a layer -> built-in instrument
        self._layer_is_drums = False
        self.reverb_on = _cfg("reverbOn", False)
        self.echo_on = _cfg("echoOn", False)
        self.midi_snap = True       # snap MIDI notes to the current maqam
        # initial state seeded from saved settings (NVDA Settings dialog)
        # Clamp to the real list lengths. The config's ceiling is deliberately
        # generous (so a newly added maqam/instrument is always savable), which
        # means a stale or out-of-range stored value must be brought back into
        # range here rather than being indexed straight into the list.
        try:
            self.maqam = max(0, min(len(MAQ.MAQAMS) - 1, int(_cfg("defaultMaqam", 0))))
        except Exception:
            self.maqam = 0
        try:
            self.instrument = max(0, min(len(SYNTH.INSTRUMENTS) - 1,
                                         int(_cfg("defaultInstrument", 0))))
        except Exception:
            self.instrument = 0
        self.transpose = _cfg("transpose", 0)
        self.intonation = self._saved_intonation()   # a key of MAQ.INTONATIONS
        self.cur_lower = None
        self.cur_upper = None
        self.cur_join = None
        self.speak_notes = _cfg("speakNotes", False)
        self.speak_note_names = _cfg("speakNoteNames", True)
        self.no_sustain = _cfg("noSustain", False)
        self.hold_pedal = False
        self._pedal_held = []
        self.play_mode = False
        # clamp: the config ceiling is generous, so bring a stale value in range
        try:
            self.iqa_index = max(0, min(len(IQ.IQAAT) - 1,
                                        int(_cfg("defaultRhythm", 0))))
        except Exception:
            self.iqa_index = 0
        self.iqa_on = False
        self.iqa_thread = None
        self.iqa_stop = threading.Event()
        self.bpm = _cfg("tempo", 100)
        self.master_volume = _cfg("masterVolume", 80) / 100.0
        # drone (ison)
        self.drone_on = False
        self.drone_thread = None
        self.drone_stop = threading.Event()
        self._drone_voices = []
        # metronome
        self.metro_on = False
        self.metro_thread = None
        self.metro_stop = threading.Event()
        self._held_notes = set()
        # scanCode -> voice handle (for continuous looping tones) or None (for
        # plucked notes); used to loop continuous instruments and suppress
        # OS key auto-repeat
        self._active_voices = {}
        self._shift = False
        self._ctrl = False
        self._alt = False
        self._win = False
        self._nvda = False
        self._nvda_is_caps = False   # whether a held NVDA key is CapsLock
        # the authoritative set of currently-held modifier keys, keyed by vkCode
        # (left/right variants and NVDA keys tracked independently).
        self._mod_down = {}
        # keys whose press we kept from Windows, as (scanCode, extended), and when
        # each was last pressed
        self._consumed_keys = set()
        self._key_time = {}
        self._pitch_key = None       # the arrow now bending, as (scanCode, extended)
        self._alt_passthrough = False
        self._command_time = 0.0     # when the last command chord was pressed
        # NVDA creates plug-ins on its main thread; speech and wx belong to it
        self._main_thread_id = threading.get_ident()
        self._dialog_flag = False    # see _dialog_open
        self._dialog_tokens = set()  # the dialogs of ours that are open now
        self._focus_aside = False    # focus is in a dialog or in NVDA's own windows
        self._conversion_running = False  # True while a conversion progress dialog is up
        # physical-scan-code command table (built once); see _build_command_map
        self._command_map = self._build_command_map()
        # octave shift for the whole keyboard, and recording state
        self.octave_shift = _cfg("defaultOctaveShift", 0)
        # pitch wheel state (spring-loaded with glide + tap-vibrato)
        self._pitch_bend = 0.0          # current actual bend (semitones)
        self._pitch_target = 0.0        # where the spring is pulling toward
        self._pitch_dir = 0             # which arrow is held (-1, 0, +1)
        self._pitch_press_time = 0.0
        self._vibrato_until = 0.0
        self._vibrato_dir = 1
        self._glide_thread = None
        self._glide_stop = False
        self.bend_range = _cfg("bendRange", 2)
        self.bend_step = _cfg("bendStep", 50) / 100.0   # cents -> semitones
        self.recording = False
        self.recorded = []
        self._rec_start = 0.0
        self._saved_files = []
        self._saved_index = 0
        # multi-track overdub session (V3 backbone). Created on first use.
        self._session = None
        self._session_player = None
        # a MIDI file (or other Score) loaded for the studio commands to work on
        # instead of the live recording. None means "use the live recording".
        self._loaded_score = None
        self._loaded_score_name = None
        self._loaded_kind = "midi"   # 'midi' | 'musicxml' | 'abc' — what was loaded
        self._mqm_editor_host = None   # the layer-editor host while it's open
        # the interactive practice / ear-training trainer (created lazily), and
        # the capture bridge that is set while a call-and-response question is
        # waiting for the user to play the phrase back.
        self._trainer = None
        self._practice_capture = None
        # the studio mixing console and automation for the layering session,
        # created lazily alongside the session. _mix_sel is the track (layer)
        # currently selected for mixing commands.
        self._session_mixer = None
        self._session_automation = None
        self._mix_sel = 0
        self._arrange_reps = 2   # how many times the arrangement repeats the piece
        self._midi_file_path = None   # path of the MIDI file loaded in the player
        self._loop_playback = False   # repeat the MIDI/score player when it ends
        self._tap_times = []          # recent tap-tempo timestamps
        self._editor = None           # ScoreEditor for the note-by-note editor
        self._editor_grid_index = 2   # default edit grid (index into _EDIT_GRIDS)
        # additional customization (also refreshed in _apply_settings)
        self.drone_volume = _cfg("droneVolume", 70) / 100.0
        self.rhythm_volume = _cfg("rhythmVolume", 70) / 100.0
        self.rhythm_ornaments = _cfg("rhythmOrnaments", False)
        self.stereo_width = _cfg("stereoWidth", True)
        try:
            if self.synth is not None:
                self.synth.set_stereo_width(self.stereo_width)
        except Exception:
            pass
        self.scale_speak = _cfg("scaleSpeak", True)
        self.announce_accidentals = _cfg("announceAccidentals", True)
        self.wrap_selection = _cfg("wrapSelection", True)
        self.note_speech_interrupt = _cfg("noteSpeechInterrupt", False)
        self.instrument_speech_interrupt = _cfg("instrumentSpeechInterrupt", True)
        self.layer_count_in = _cfg("layerCountIn", True)
        self.message_speech_interrupt = _cfg("messageSpeechInterrupt", True)
        self.midi_auto_play = _cfg("midiAutoPlay", True)
        self.soundfont_for_midi = _cfg("soundfontForMidi", True)
        # what these settings said when they were last applied; see _apply_settings
        self._settings_seen = {key: _cfg(key, None) for key in self._LIVE_SETTINGS}
        self._raw_registered = False
        self._register_raw()
        # Explicitly bind the global on/off toggle so it is active the moment the
        # add-on loads, independently of decorator timing. This is the one gesture
        # that must always work without the user opening Input Gestures.
        try:
            self.bindGesture("kb:NVDA+shift+" + TOGGLE_KEY, "togglePlayMode")
        except Exception:
            pass
        self._connect_live_sound()
        # add our panel to NVDA's multi-category Settings dialog
        self._panel_registered = False
        if _HAVE_GUI:
            try:
                gui.settingsDialogs.NVDASettingsDialog.categoryClasses.append(MaqamSettingsPanel)
                self._panel_registered = True
            except Exception:
                self._panel_registered = False

    # ---------- the audio engine plays the keys: latency ----------

    def _connect_live_sound(self):
        """Let the audio engine sound the notes. Returns at once and opens nothing
        yet; without an engine everything plays as it always did."""
        try:
            if LATENCY is None or ENGINELINK.engine_path() is None:
                return

            def save(name, text):
                def write():
                    config.conf[CONFIG_SECTION][name] = text
                self._run_on_main(write)
            self._latency = LATENCY.connect(
                LIVESOUND.board(), ENGINELINK.get_link(),
                lambda name: _cfg(name, "auto" if name == "latencyMode" else ""), save, self._msg)
        except Exception:
            self._latency = None
            _log_failure("the audio engine could not be asked to play the keys")

    def _hold_live_sound(self, on):
        """The keyboard went on or off: keep the sound device open, or not."""
        if self._latency is not None:
            try:
                LIVESOUND.board().hold(on)
            except Exception:
                _log_failure("the audio engine did not follow the keyboard")

    @script(description=_("Report the latency: how long a key takes to sound"))
    def script_reportLatency(self, gesture):
        if self._latency is None:
            # Translators: the audio engine is missing, so its latency cannot be told
            self._msg(_("The audio engine is not available, so the latency cannot be measured."))
            return
        LATENCY.report(ENGINELINK.get_link(), LIVESOUND.board(),
                       lambda sentences: self._msg(" ".join(sentences)))

    @script(description=_("Test my sound device: find the shortest latency it plays cleanly"))
    def script_testSoundDevice(self, gesture):
        if self._device_test is not None:
            self._device_test.cancel()
            return
        if self._latency is None:
            self._msg(_("The audio engine is not available, so the latency cannot be measured."))
            return
        board = LIVESOUND.board()
        if not board.live:
            board.hold(True)
            if getattr(board, "no_device", False):
                # Trying again in a moment would not help before one is connected.
                self._msg(_("No sound device is open."))
                return
            # Translators: the test needs the audio engine, which has just been started
            self._msg(_("The audio engine is starting. Try again in a moment."))
            return

        def done(sentence):
            self._device_test = None
            self._hold_live_sound(self.play_mode)
            if sentence:
                self._msg(sentence)
        self._device_test = LATENCY.DeviceTest(
            ENGINELINK.get_link(), board, self._latency, self._msg, done)
        self._device_test.start()

    def terminate(self):
        # Stop background loops first so nothing keeps touching audio.
        self.iqa_stop.set()
        self.drone_stop.set()
        self.metro_stop.set()
        try:
            self._stop_everything()
        except Exception:
            _log_failure("could not stop the sound on the way out")
        self._glide_stop = True
        if self._device_test is not None:
            self._device_test.cancel()
        if LIVESOUND is not None:
            try:
                LIVESOUND.board().shutdown()    # before the engine it speaks to
            except Exception:
                _log_failure("the audio engine was not let go")
        self._close_studio()
        # Leave play mode cleanly: this unregisters the raw-key hook AND clears
        # every gesture this plugin bound. Doing it here (not only on the toggle)
        # is essential — when NVDA reloads plugins (NVDA+Ctrl+F3) terminate() is
        # how we must release the raw-key interception and the gesture bindings,
        # otherwise a stale hook can disturb typing and old bindings can linger.
        try:
            self._exit_play_mode_for_terminate()
        except Exception:
            pass
        # Clear ALL gesture bindings this plugin instance registered, so nothing
        # it bound (including feature gestures that overlap NVDA's own) survives
        # into the next instance.
        try:
            self.clearGestureBindings()
        except Exception:
            pass
        self._unregister_raw()
        if self._panel_registered and _HAVE_GUI:
            try:
                gui.settingsDialogs.NVDASettingsDialog.categoryClasses.remove(MaqamSettingsPanel)
            except Exception:
                pass
            self._panel_registered = False
        # Tear down audio: stop voices, join the mixer thread, and (critically)
        # release the 1 ms multimedia timer resolution we raised. If that timer
        # is left raised after the plugin goes away, the whole system's timer
        # behaviour stays altered, which can make keyboard echo feel laggy.
        try:
            self.synth.stop_all()
            self.synth.cleanup()
        except Exception:
            pass
        if self.sf_engine is not None:
            try:
                self.sf_engine.close()
            except Exception:
                pass
            self.sf_engine = None
        if self._sounds is not None:
            self._sounds.close()
        sfz_output = getattr(self, "_sfz_output", None)
        if sfz_output is not None:
            try:
                sfz_output.close()
            except Exception:
                pass
        if self.midi_in is not None:
            try:
                self.midi_in.close()
            except Exception:
                pass
            self.midi_in = None
        if self._session_player is not None:
            try:
                self._session_player.stop()
            except Exception:
                pass
            self._session_player = None
        for _attr in ("_native_bridge", "_native_bridge32"):
            _b = getattr(self, _attr, None)
            if _b is not None:
                try:
                    _b.stop()
                except Exception:
                    pass
                setattr(self, _attr, None)
        _ACTIVE_PLUGIN[0] = None
        super(GlobalPlugin, self).terminate()

    @staticmethod
    def _close_studio():
        """Close the studio window and its engine, if either was ever used."""
        for name, close in (("studio.window", lambda m: m.close_studio(quiet=True)),
                            ("enginelink", lambda m: m.shutdown())):
            for full in (__name__ + "." + name, name):
                module = sys.modules.get(full)
                if module is None:
                    continue
                try:
                    close(module)
                except Exception:
                    _log_failure("could not close %s" % name)

    def _exit_play_mode_for_terminate(self):
        """A minimal, exception-safe version of leaving play mode, used during
        terminate to ensure the raw-key hook and feature gestures are gone."""
        if getattr(self, "play_mode", False):
            self.play_mode = False
        self._unregister_raw()

    # ---------- raw key handling (supported extension point) ----------

    def _register_raw(self):
        if inputCore is None:
            return
        decider = getattr(inputCore, "decide_handleRawKey", None)
        if decider is None:
            return  # older NVDA: commands work, live play unavailable
        try:
            decider.register(self._handleRawKey)
            self._raw_registered = True
        except Exception:
            self._raw_registered = False

    def _unregister_raw(self):
        if not self._raw_registered or inputCore is None:
            return
        decider = getattr(inputCore, "decide_handleRawKey", None)
        try:
            decider.unregister(self._handleRawKey)
        except Exception:
            pass
        self._raw_registered = False

    def _run_on_main(self, fn, *args):
        """Run fn on NVDA's main thread: now if we are on it, soon if not. Keys
        arrive on NVDA's hook thread and notes finish on worker threads; speech,
        wx and gesture bindings may only be touched from the main one."""
        def _call():
            try:
                fn(*args)
            except Exception:
                _log_failure("error in %s" % getattr(fn, "__name__", "a command"))
                # Translators: spoken when a command fails unexpectedly
                self._msg(_("That command did not work. The details are in the NVDA log."))
        if wx is None or threading.get_ident() == self._main_thread_id:
            _call()
        else:
            wx.CallAfter(_call)

    def _run_named_script(self, scriptName, gesture=None):
        """Invoke one of our script_* methods by its short name (without the
        'script_' prefix), as used in the command map."""
        method = getattr(self, "script_" + scriptName, None)
        if method is not None:
            self._run_on_main(method, gesture)

    @staticmethod
    def _is_nvda_key(vkCode, extended):
        """True if this key is one the user chose as an NVDA key."""
        try:
            import keyboardHandler
            return bool(keyboardHandler.isNVDAModifierKey(vkCode, extended))
        except Exception:
            return vkCode in (0x2D, 0x14)

    def _nvda_key_held(self):
        """True if the NVDA modifier key is currently held.

        We check two sources and treat the key as held if EITHER reports it:
          * NVDA's own keyboardHandler.currentModifiers (authoritative, and it
            cannot get stuck), and
          * our raw-event tracking, including the scan-code 0x52 fallback for the
            numpad-0 / Insert key whose vkCode can be inconsistent.
        Using both means we recognise the NVDA key whatever vkCode NVDA's build
        happens to record for a numpad Insert, while the tracking flag is cleared
        on the key-up event and whenever play mode is toggled, so it does not
        stick.

        VK_NUMPAD0 (0x60) is never an NVDA key — it is the digit 0 typed with
        NumLock on."""
        NVDA_VKS = (0x2D, 0x14)  # extended/numpad Insert, and CapsLock
        try:
            import keyboardHandler
            cur = getattr(keyboardHandler, "currentModifiers", None)
            if cur:
                for item in cur:
                    vk = item[0] if isinstance(item, (tuple, list)) else item
                    if vk in NVDA_VKS:
                        return True
        except Exception:
            pass
        d = self._mod_down
        return bool(d.get(0x2D) or d.get(0x14))

    def _mod_held(self):
        """Return (ctrl, alt, shift, win, nvda) from our own event tracking.

        We do NOT use GetKeyState here. Inside this raw scan-code hook, the live
        key state is unreliable for keys NVDA injects or holds (the NVDA modifier,
        and sometimes Shift/Alt depending on left vs right and language layers).
        Instead we track each modifier key's down/up exactly as the raw hook
        delivers it — every physical modifier (left and right variants tracked
        independently in _mod_down) — which is the one source that is always
        correct for the keystroke being processed. The NVDA key is asked of NVDA
        directly via _nvda_key_held, which is authoritative. _mod_down is reset
        whenever the keyboard is (re)entered, so it cannot get stuck."""
        d = self._mod_down
        ctrl = bool(d.get(0xA2) or d.get(0xA3) or d.get(0x11))
        alt = bool(d.get(0xA4) or d.get(0xA5) or d.get(0x12))
        shift = bool(d.get(0xA0) or d.get(0xA1) or d.get(0x10))
        win = bool(d.get(0x5B) or d.get(0x5C))
        nvda = self._nvda_key_held()
        return ctrl, alt, shift, win, nvda

    def _msg(self, text, interrupt=None):
        """Speak/braille an add-on message. When the message-interrupt setting is
        on (the default), cancel any in-progress speech first so the new message
        is heard immediately instead of queuing behind older speech. This is the
        single point all add-on announcements go through, from any thread.

        When "show brief on-screen and braille confirmations" is off, the message
        is spoken only (no braille flash / on-screen notification), for people who
        find those distracting; when on (the default), the full ui.message path is
        used so braille displays and visual notifications get it too."""
        if wx is not None and threading.get_ident() != self._main_thread_id:
            wx.CallAfter(self._msg, text, interrupt)
            return
        if interrupt is None:
            interrupt = getattr(self, "message_speech_interrupt", True)
        try:
            if interrupt:
                try:
                    import speech
                    speech.cancelSpeech()
                except Exception:
                    pass
            if _cfg("showToastMessages", True):
                ui.message(text)
            else:
                # speech only, no braille/visual toast
                try:
                    import speech
                    speech.speakMessage(text)
                except Exception:
                    ui.message(text)
        except Exception:
            # never let an announcement failure break the calling command
            _log_failure("could not speak a message")

    # ---- stepping aside ----

    @property
    def _dialog_open(self):
        """True while one of our dialogs is up, so the key hook leaves every key
        alone. Each tracked dialog holds its own token: with one shared flag, a
        dialog that finished closing late switched the notes back on underneath
        the dialog that had replaced it."""
        return self._dialog_flag or bool(self._dialog_tokens)

    @_dialog_open.setter
    def _dialog_open(self, value):
        self._dialog_flag = bool(value)

    def _focus_wants_keys(self, obj):
        """True if the focused object is somewhere the letter keys must keep their
        normal meaning: any dialog, or a window of NVDA itself, which includes
        this add-on's own windows, the studio and the NVDA menu."""
        if obj is None:
            return False
        if getattr(obj, "processID", None) == os.getpid():
            return True
        import controlTypes
        dialog = controlTypes.Role.DIALOG
        chain = [obj]
        try:
            import api
            chain.extend(api.getFocusAncestors()[-5:])
        except Exception:
            pass
        return any(getattr(o, "role", None) == dialog for o in chain)

    def chooseNVDAObjectOverlayClasses(self, obj, clsList):
        # A row in the studio's lists that changes under the focus stays quiet: the
        # action that changed it has spoken. NVDA asks this for every object it
        # meets, so do nothing at all until the studio has been opened.
        window = sys.modules.get(__name__ + ".studio.window")
        if window is None:
            return
        try:
            window.choose_overlay(obj, clsList)
        except Exception:
            if _nvda_log is not None:
                _nvda_log.debugWarning("Maqamusic: studio overlay", exc_info=True)

    def event_gainFocus(self, obj, nextHandler):
        # Worked out here, once per focus change and on the main thread. Asking
        # the focused application from the key hook, on every key, could hold up
        # all typing in Windows while a busy program made up its mind.
        self._note_focus(obj)
        nextHandler()

    def _note_focus(self, obj):
        try:
            self._focus_aside = self._focus_wants_keys(obj)
        except Exception:
            self._focus_aside = False

    # ---- the hook itself ----

    def _handleRawKey(self, vkCode=None, scanCode=None, extended=None, pressed=None, **kwargs):
        """Return True to let NVDA process the key normally, False to block it.
        NVDA calls this on its keyboard hook thread, so nothing here may wait.

        We only block keys we actively use while play mode is on; all others
        pass through, so the keyboard is never disabled. The musical keyboard
        only claims bare Shift or bare Alt (for flat / half-flat accidentals).

        The ENTIRE body is wrapped so that, no matter what goes wrong, we return
        True (let NVDA handle the key): a bug in here must never be able to stop
        NVDA from processing or speaking keystrokes."""
        try:
            return self._handle_raw_key_body(vkCode, scanCode, bool(extended), bool(pressed))
        except Exception:
            _log_failure("error in the key hook")
            return True

    def _handle_raw_key_body(self, vkCode, scanCode, extended, pressed):
        # Insert on the number pad may arrive under another code while it acts as
        # the NVDA key; VK_NUMPAD0 (0x60) is the digit 0 typed with NumLock on.
        if scanCode == 0x52 and vkCode not in (0x60, 0x2D) and vkCode is not None:
            vkCode = 0x2D
        if vkCode in _MODIFIER_VKS or self._is_nvda_key(vkCode, extended):
            self._track_modifier(vkCode, pressed)
            # Always let modifiers through, both ways. NVDA and Windows each keep
            # their own idea of what is held; hiding a release from them leaves
            # the key stuck down there long after the finger has gone.
            return True

        key = (scanCode, extended)
        if not pressed:
            return self._key_released(key)
        if not self.play_mode:
            return True

        now = _time_now()
        repeat = (key in self._consumed_keys and
                  now - self._key_time.get(key, 0.0) < _KEY_REPEAT_WINDOW)
        self._key_time[key] = now
        if self._key_pressed(vkCode, scanCode, extended, repeat):
            self._consumed_keys.discard(key)
            if self._alt:
                self._alt_passthrough = True
            return True
        self._consumed_keys.add(key)
        if not repeat:
            self._after_capture()
        return False

    def _track_modifier(self, vkCode, pressed):
        """Keep _mod_down, the one record of which modifiers are held."""
        was_down = vkCode in self._mod_down
        if pressed:
            self._mod_down[vkCode] = True
            # remember WHEN shift and alt were pressed, so if both end up tracked
            # (a missed key-up), the accidental can honour the one the player
            # pressed most recently instead of always favouring flat.
            if vkCode in VK_SHIFT:
                self._shift_press_t = _time_now()
            elif vkCode in VK_ALT:
                self._alt_press_t = _time_now()
                if not was_down:
                    self._alt_passthrough = False
        else:
            self._mod_down.pop(vkCode, None)
            # Alt pressed and released with nothing seen in between opens the menu
            # bar of the focused window. Notes played with Alt are hidden from
            # Windows, so give it something else to see first.
            if (vkCode in VK_ALT and self.play_mode and not self._alt_passthrough
                    and not self._stepping_aside()):
                self._mask_modifiers()

    @staticmethod
    def _mask_modifiers():
        """Send the reserved key 0xFF, which does nothing, so that Windows does not
        take the modifiers as pressed alone: Alt would open the menu bar, and
        Alt+Shift or Ctrl+Shift would change the keyboard language. This is how
        NVDA covers up its own commands."""
        try:
            import keyboardHandler
            import winUser
            with keyboardHandler.ignoreInjection():
                winUser.keybd_event(0xFF, 0, 0, 0)
                winUser.keybd_event(0xFF, 0, 2, 0)
        except Exception:
            _log_failure("could not mask the modifier keys")

    def _after_capture(self):
        """Tidy up after keeping a key press to ourselves."""
        ctrl, alt, shift, win, nvda = self._mod_held()
        if alt or win or (ctrl and shift):
            self._mask_modifiers()
        if nvda:
            # NVDA did not see this key, so it would take the next quick press of
            # the NVDA key as a double press and hand it to Windows: Caps Lock
            # would switch on, or Insert would reach the document.
            try:
                import keyboardHandler as kh
                kh.lastNVDAModifier = None
                sticky = getattr(kh, "stickyNVDAModifier", None)
                if sticky and not getattr(kh, "stickyNVDAModifierLocked", False):
                    kh.currentModifiers.discard(sticky)
                    kh.stickyNVDAModifier = None
            except Exception:
                pass

    def _key_released(self, key):
        """A key came up. End whatever its press began, whichever modifiers,
        dialogs or modes have come and gone since, or the note rings for ever.
        The release is hidden from Windows exactly when the press was."""
        if self._pitch_key == key:
            self._pitch_key = None
            self._pitch_key_event(+1 if key[0] == 0x4D else -1, False)
        if not key[1] and key[0] in self._active_voices:
            self._on_release_scan(key[0])
        if key in self._consumed_keys:
            self._consumed_keys.discard(key)
            return False
        return True

    def _stepping_aside(self):
        return self._dialog_open or self._focus_aside

    def _drop_stale_modifiers(self):
        """Safety net against a stuck modifier: ask Windows which modifiers are
        physically down and forget any tracked one that Windows says is up. This
        corrects rare missed key-ups. We only CLEAR here, never set.

        IMPORTANT: GetKeyState is reliable for the GENERIC modifier codes (0x10
        shift, 0x11 control, 0x12 alt) but NOT for the location-specific left and
        right codes (0xA0..0xA5): querying 0xA1 (right shift) can report "up" even
        while it is held. So a left/right code is checked through its generic
        counterpart. NVDA keys are left to their key-up event."""
        for vk in list(self._mod_down):
            if vk in (0x14, 0x2D):
                continue
            generic = (0x10 if vk in VK_SHIFT else 0x11 if vk in VK_CONTROL
                       else 0x12 if vk in VK_ALT else vk)
            if _windows_says_up(generic):
                self._mod_down.pop(vk, None)

    def _user_gave_us(self, vkCode, scanCode, extended):
        """Did the user give this chord to one of our commands, in NVDA's Input
        Gestures? Then NVDA has to see it. Only asked for NVDA and Control chords
        that are not ours already, so playing never waits for it."""
        try:
            import inputCore
            import keyboardHandler
            gesture = keyboardHandler.KeyboardInputGesture(
                keyboardHandler.currentModifiers, vkCode, scanCode, extended)
            for identifier in gesture.normalizedIdentifiers:
                for cls, script_name in inputCore.manager.userGestureMap.getScriptsForGesture(
                        identifier):
                    if script_name and isinstance(cls, type) and isinstance(self, cls):
                        return True
        except Exception:
            _log_failure("the user's own gestures could not be read")
        return False

    def _key_pressed(self, vkCode, scanCode, extended, repeat):
        """A non-modifier key went down in play mode. True lets it through."""
        self._drop_stale_modifiers()
        ctrl, alt, shift, win, nvda = self._mod_held()
        # Expose shift/alt to the note-dispatch code (they are the bare-key
        # flat / half-flat accidentals).
        self._shift = shift
        self._alt = alt

        # While a dialog or one of NVDA's own windows has the focus, do NOT
        # capture anything: arrows, typing, Enter and Escape belong to it.
        if self._stepping_aside():
            return True
        # The Windows key is never one of ours; let the system handle it.
        if win:
            return True

        # ---- COMMAND CAPTURE ----------------------------------------------
        # If this chord is one of the add-on's commands, run it directly and
        # CAPTURE the key (return False) so NVDA never sees it: this overrides
        # any conflicting NVDA or third-party shortcut while play mode is on. We
        # match by physical scan code, so it is keyboard-language independent.
        #
        # Bare Alt (with no NVDA and no Ctrl) is NOT a command, it is the
        # half-flat accidental, so it falls through to play a note.
        if nvda or ctrl:
            mods = (nvda, ctrl, alt, shift, scanCode)
            name = self._command_map.get(mods + (extended,))
            # Some keys (Home, arrows) report the extended flag inconsistently on
            # a few systems; if an exact match misses, try the other value.
            if name is None and scanCode in _NAV_SCANS:
                name = self._command_map.get(mods + (not extended,))
            if name is None and self._user_gave_us(vkCode, scanCode, extended):
                return True
            if name is not None:
                if not repeat or name in _REPEATING_COMMANDS:
                    self._command_time = _time_now()
                    self._run_named_script(name)
                return False
            # A command modifier is held but this isn't one of our chords. To
            # honour "while the keyboard is on, only the add-on's own shortcuts
            # work", swallow it if the key is one we use. An extended key outside
            # the navigation cluster is a media key or part of the number pad that
            # merely shares its number with a letter.
            ours = (scanCode in _NAV_SCANS if extended else
                    (scanCode in SCAN_POS or scanCode in SCAN_NUMS or
                     scanCode in _CAPTURABLE_SCANS))
            return not ours

        # Arrow keys = the pitch wheel (oriental-keyboard pitch bend), spring
        # loaded: HOLD Left to bend down, HOLD Right to bend up; the pitch glides
        # to the held target and, on release, springs smoothly back to centre. A
        # QUICK TAP instead fires a short vibrato pulse, for ornamentation. Only
        # the extended arrows (not numpad) are used, and only on their own: with
        # Shift or Alt the arrow is a selection or a system shortcut.
        if extended:
            if shift or alt:
                return True
            if scanCode in (0x4D, 0x4B):
                if not repeat:
                    self._pitch_key = (scanCode, True)
                    self._pitch_key_event(+1 if scanCode == 0x4D else -1, True)
                return False
            if scanCode in (0x48, 0x50):   # Up / Down: reach of a full bend
                step = 1 if scanCode == 0x48 else -1
                self.bend_range = max(1, min(12, self.bend_range + step))
                self._msg(_("Bend range {n} semitones").format(n=self.bend_range))
                return False
            return True

        # Keys that act on their own. Function keys bypass NVDA gesture conflicts
        # entirely; the bracket keys are not here because they play the top octave.
        # value: (what to run, may it repeat while held)
        bare = {
            0x3B: (self._speak_full_summary, False),                # F1
            0x01: (self._escape_pressed, False),                    # Escape
            0x39: (self._stop_everything, False),                   # Space
            0x0C: (lambda: self._do_transpose(-1), True),           # minus
            0x0D: (lambda: self._do_transpose(1), True),            # equals
            0x0E: (self._do_reset_jins, False),                     # Backspace
            0x3C: (lambda: self.script_toggleRecord(None), False),  # F2
            0x3D: (lambda: self.script_playRecording(None), False),  # F3
            0x3E: (lambda: self.script_saveRecording(None), False),  # F4
            0x3F: (self._load_selected_recording, False),           # F5
            0x40: (self._delete_selected_recording, False),         # F6
            0x41: (lambda: self.script_clearRecording(None), False),  # F7
            0x42: (lambda: self._browse_saved(-1), True),           # F8
            0x43: (lambda: self._browse_saved(1), True),            # F9
        }.get(scanCode)
        if bare is not None:
            action, may_repeat = bare
            if scanCode == 0x01:
                self.play_mode = False   # at once: the next key is not ours
            if not repeat or may_repeat:
                self._run_on_main(action)
            return False

        if scanCode in SCAN_POS:
            if not repeat:
                if scanCode in self._active_voices:
                    # its key-up never came; do not leave the old note ringing
                    self._on_release_scan(scanCode)
                self._on_play_scan(scanCode)
            return False
        if scanCode in SCAN_NUMS:
            # number keys 1-0 select maqams 1-10; Shift selects the second ten and
            # Alt the third.
            idx = SCAN_NUMS[scanCode] + (10 if shift else 20 if alt else 0)
            if idx < len(MAQ.MAQAMS) and not repeat:
                self._run_on_main(self._select_maqam, idx)
            return False
        return True

    def _escape_pressed(self):
        self._leave_play_mode(_("Maqam keyboard off."))

    def _leave_play_mode(self, message):
        """The one way out of play mode: silence, give the keys back, say so."""
        self.play_mode = False
        self._stop_everything()
        self._hold_live_sound(False)
        self._unbind_feature_gestures()
        self._msg(message)

    def _on_play_scan(self, scanCode):
        # Ignore OS key-repeat: if this scan code is already sounding, do
        # nothing. For continuous instruments the looping tone is already
        # ringing; for plucked ones this stops a held key from machine-gunning.
        if scanCode in self._active_voices:
            return
        col, row_oct = SCAN_POS[scanCode]
        # Percussion Kit: the keys play drums, not scale notes. Map the physical
        # (row, column) to a drum and hit it. Each drum is a one-shot, so there is
        # nothing to hold or release; we still record a marker to suppress repeat.
        if self._playing_drum_kit():
            # row_oct is 0 (base) .. 2 (top); the layout uses the same rows/columns.
            # Holding Shift reaches a second bank of percussion and Alt a third, so
            # all ~68 drum sounds are playable across the three physical rows.
            if self._shift:
                layout = getattr(SYNTH, "PERCUSSION_LAYOUT_SHIFT", SYNTH.PERCUSSION_LAYOUT)
            elif self._alt:
                layout = getattr(SYNTH, "PERCUSSION_LAYOUT_ALT", SYNTH.PERCUSSION_LAYOUT)
            else:
                layout = SYNTH.PERCUSSION_LAYOUT
            drum = layout.get((row_oct, col))
            vel = int(_cfg("keyVelocity", 100))
            self._cur_velocity = vel
            if drum is not None:
                self._capture_drum(drum, vel)
                # The Percussion Kit is a BUILT-IN instrument, so always play its
                # drums through the built-in synth (each drum has its own distinct
                # synthesised sound). We do NOT route these to the SoundFont engine
                # even when one is loaded, so the kit sounds the same regardless of
                # the current SoundFont and every key is its own drum.
                # A kit from a loaded sound set answers on the same keys.
                try:
                    if self._sfz_active:
                        self.sfz_engine.note_on(440.0 * 2 ** ((drum - 69) / 12.0),
                                                velocity=vel, key=drum)
                    else:
                        self.synth.play_drum(drum, velocity=vel)
                except Exception:
                    pass
                if self.speak_notes:
                    self._msg(NAMES.say(SYNTH.drum_name(drum)) if hasattr(SYNTH, "drum_name") else _("drum"))
            self._active_voices[scanCode] = None
            return
        # Which accidental: Shift = flat (-100c), Alt = half-flat (-50c). If BOTH
        # are somehow held (e.g. a Shift key-up was missed while Alt is now down),
        # honour whichever was pressed MORE RECENTLY, so "release Shift, press Alt"
        # reliably gives a half-flat instead of sticking on flat.
        if self._shift and self._alt:
            st = getattr(self, "_shift_press_t", 0.0)
            at = getattr(self, "_alt_press_t", 0.0)
            accidental = -50 if at >= st else -100
        elif self._shift:
            accidental = -100
        elif self._alt:
            accidental = -50
        else:
            accidental = 0
        m = MAQ.MAQAMS[self.maqam]
        f = MAQ.freq_for(m, col, row_oct, self.transpose, accidental, self.cur_lower,
                         self.cur_upper, self.cur_join, self.intonation)
        if self.octave_shift:
            f *= 2 ** self.octave_shift     # whole-keyboard octave shift
        # velocity for this note: a base level from the settings, optionally louder
        # on the upper rows and softer on the lower so playing has some dynamics.
        vel = int(_cfg("keyVelocity", 100))
        if _cfg("velocityFromRow", False):
            # row_oct is 0 (lower) .. 2 (upper); nudge +/- around the base
            vel = int(max(1, min(127, vel - 18 + row_oct * 18)))
        self._cur_velocity = vel
        self._capture_note(f, vel)
        self._active_voices[scanCode] = self._start_voice(f, vel)
        if self.speak_notes:
            spoken = MAQ.spoken_note(m, col, self.transpose, accidental,
                                     self.cur_lower, self.cur_upper, self.cur_join)
            if not getattr(self, "speak_note_names", True):
                spoken = spoken.split(",")[0]
            if accidental and getattr(self, "announce_accidentals", True):
                if accidental == -100:
                    # Translators: a note played with Shift, e.g. "4th, G flat"
                    spoken = _("{note} flat").format(note=spoken)
                else:
                    # Translators: a note played with Alt, e.g. "4th, G half-flat"
                    spoken = _("{note} half-flat").format(note=spoken)
            # either setting asks for speech to be cut short for a snappier response
            self._msg(spoken, interrupt=(self.message_speech_interrupt or
                                         self.note_speech_interrupt))

    # ---- one place that starts and ends a note, whatever makes the sound ----

    def _capture_note(self, freq, velocity):
        """Hand a played note to whatever is listening: the recording, the layer
        being recorded, and a practice question waiting for an answer."""
        if self.recording:
            self.recorded.append((time.time() - self._rec_start, self.instrument, freq))
        self._feed_layer(freq, velocity)
        cap = getattr(self, "_practice_capture", None)
        if cap is not None:
            try:
                cap.note_played(freq)
            except Exception:
                _log_failure("the practice question missed a note")

    def _capture_drum(self, drum, velocity):
        if self.recording:
            self.recorded.append((time.time() - self._rec_start,
                                  self.instrument, ("drum", drum)))
        if self._session is not None:
            # a drum has a key number, not a pitch; the layer is marked as
            # percussion when it is kept (see _toggle_layer)
            self._feed_layer(self._session.a4 * 2 ** ((drum - 69) / 12.0), velocity)

    def _feed_layer(self, freq, velocity):
        if (self._session is not None and SESSION is not None and
                self._session.state in (SESSION.RECORDING, SESSION.OVERDUBBING)):
            try:
                self._session.feed_note(freq, velocity=velocity)
            except Exception:
                _log_failure("the layer missed a note")

    def _builtin_velocity(self, velocity):
        """Velocity for the built-in sound. Its instruments are balanced to sound
        right at full strength, and 100 is the setting's default, so 100 must stay
        exactly as loud as it always was."""
        if _cfg("velocityFromRow", False):
            return velocity
        return max(1, min(127, int(round(velocity * 1.27))))

    def _start_voice(self, freq, velocity):
        """Sound one note on the current source and return a handle for
        _release_voice, or None if it ends by itself."""
        with self._voice_lock:
            handle = self._start_voice_now(freq, velocity)
        # A voice starts unbent, so while the wheel is pushed a new note has to be
        # moved to where the others already are.
        bend = self._total_bend()
        if abs(bend) > 0.001:
            self._apply_bend(bend)
        return handle

    def _start_voice_now(self, freq, velocity):
        vid, bridge = getattr(self, "_vst_loaded", None), getattr(self, "_vst_bridge", None)
        if getattr(self, "_vst_as_instrument", False) and vid is not None and bridge is not None:
            # a loaded plug-in instrument: nearest key plus the exact cents left over
            key, cents = self._freq_to_key_cents(freq)
            try:
                voice = bridge.note_on(vid, key, velocity, cents=cents)
                if voice != 0:   # 0: the helper is gone, so play it ourselves
                    return ("vst", vid, key, bridge, voice)
            except Exception:
                _log_failure("the plug-in did not take a note")
        if getattr(self, "_sfz_active", False) and getattr(self, "sfz_engine", None) is not None:
            key, _cents = self._freq_to_key_cents(freq)
            return ("sfz", self.sfz_engine.note_on(freq, velocity=velocity, key=key))
        if getattr(self, "_sf_active", False) and self.sf_engine is not None:
            # release time from the setting: map ms onto the engine's release
            # scale (its natural release is ~40ms, so scale = ms/40, clamped).
            # With short notes chosen, keep the release tight.
            try:
                scale = 1.0
                if not self.no_sustain:
                    scale = max(1.0, min(30.0, int(_cfg("sustainReleaseMs", 120)) / 40.0))
                self.sf_engine.set_release_scale(scale)
            except Exception:
                pass
            return ("sf", self.sf_engine.note_on(freq, velocity=velocity))
        vel = self._builtin_velocity(velocity)
        if SYNTH.INSTRUMENTS[self.instrument].get("sustain", False) and not self.no_sustain:
            # one continuous looping tone, held until the key is released
            return self.synth.play(self.instrument, freq, short=False, loop=True, velocity=vel)
        # plucked / short: a single decaying note that overlaps with others
        self.synth.play(self.instrument, freq, short=self.no_sustain, velocity=vel)
        return None

    def _release_voice(self, handle):
        """End a note started by _start_voice, on the engine that is playing it."""
        if handle is None:
            return
        try:
            if not isinstance(handle, tuple) or handle[0] not in ("vst", "sfz", "sf"):
                self.synth.release(handle)
            elif handle[0] == "vst":
                handle[3].note_off(handle[1], handle[2], voice=handle[4])
            elif handle[1] is not None:
                engine = self.sf_engine if handle[0] == "sf" else getattr(self, "sfz_engine", None)
                if engine is not None:
                    engine.note_off(handle[1])
        except Exception:
            _log_failure("a note could not be released")

    def play_music_char(self, ch, shift=False, alt=False):
        """Play a musical note from a typed character (used by sub-windows such as
        the practice game, which see characters rather than raw scan codes). Maps
        the character to the same physical key the main keyboard uses and plays it
        through the ordinary note path, so the sound, recording, and
        call-and-response capture all behave exactly as on the live keyboard.
        Returns True if the character was a music key."""
        sc = CHAR_TO_SCAN.get((ch or "").lower())
        if sc is None:
            return False
        # honour Shift/Alt for the half-flat / quarter-flat accidentals, matching
        # the live keyboard, then restore the previous modifier state.
        prev_shift, prev_alt = self._shift, self._alt
        self._shift, self._alt = bool(shift), bool(alt)
        try:
            self._on_play_scan(sc)
        finally:
            self._shift, self._alt = prev_shift, prev_alt
        return True

    def release_music_char(self, ch):
        """Release a note started by play_music_char (for sustained instruments)."""
        sc = CHAR_TO_SCAN.get((ch or "").lower())
        if sc is None:
            return False
        self._on_release_scan(sc)
        return True

    def _on_release_scan(self, scanCode):
        # stop a continuous tone when its key is released — UNLESS the hold
        # pedal is on, in which case the note keeps ringing until the pedal is
        # released or sound is stopped. For plucked notes there's nothing to do
        # (they decay on their own); just clear the auto-repeat marker.
        if self.hold_pedal:
            # keep the voice ringing; move it to a held-by-pedal set so the
            # pedal-off can release it later, but free the scanCode so the key
            # can be played again.
            handle = self._active_voices.pop(scanCode, None)
            if handle is not None:
                self._pedal_held.append(handle)
            return
        self._release_voice(self._active_voices.pop(scanCode, None))

    @staticmethod
    def _freq_to_key_cents(freq):
        """Split a frequency into the nearest MIDI key and leftover cents, so a
        maqam quarter tone can be played on a VST as key + a small pitch bend."""
        import math
        if not freq or freq <= 0:
            return 60, 0.0
        midi = 69.0 + 12.0 * math.log(freq / 440.0, 2)
        key = int(round(midi))
        key = max(0, min(127, key))
        return key, (midi - key) * 100.0

    # ---------- NVDA commands ----------

    @script(description=_("Toggle the maqam musical keyboard on or off"),
            gesture="kb:NVDA+shift+" + TOGGLE_KEY)
    def script_togglePlayMode(self, gesture):
        self.play_mode = not self.play_mode
        if self.play_mode:
            # start with a clean modifier-tracking slate so nothing held from
            # before play mode (or a missed key-up) lingers.
            self._mod_down = {}
            self._consumed_keys.clear()
            self._dialog_open = False
            try:
                import api
                self._note_focus(api.getFocusObject())
            except Exception:
                self._focus_aside = False
            m = MAQ.MAQAMS[self.maqam]
            if not self._raw_registered:
                # registration may have failed or not been attempted at startup;
                # try again now before giving up, so a transient startup issue
                # doesn't permanently disable live play.
                self._register_raw()
            if not self._raw_registered:
                self._msg(_("Maqam keyboard needs NVDA 2025.1 or newer to play notes. "
                             "Commands still work."))
                self.play_mode = False
                return
            # re-read live settings so changes in NVDA Settings take effect. Only once
            # the keyboard is really on, because this may start the drone.
            self._hold_live_sound(True)
            self._apply_settings()
            self._bind_feature_gestures()
            if _cfg("announceOnPlayModeStart", True):
                self._msg(_("Maqam keyboard on. {maqam}, {inst}. Play the letter keys. Press F1 for help.").format(
                    maqam=NAMES.say(MAQ.active_name(m, self.cur_lower, self.cur_upper, self.cur_join)),
                    inst=NAMES.say(SYNTH.INSTRUMENTS[self.instrument]["n"])))
            else:
                self._msg(_("Maqam keyboard on."))
        else:
            self._leave_play_mode(_("Maqam keyboard off."))

    # Settings that also have a key of their own while playing.
    _LIVE_SETTINGS = ("speakNotes", "noSustain", "tempo", "masterVolume", "transpose",
                      "defaultOctaveShift", "bendRange", "reverbOn", "echoOn")

    def _setting_changed(self, key):
        """True if the user changed this setting since it was last applied. What
        was chosen by key while playing then survives switching the keyboard off
        and on; it used to jump back to the default without a word, and a tempo
        that jumped back pulled the recorded layers apart."""
        value = _cfg(key, None)
        changed = value is not None and value != self._settings_seen.get(key)
        self._settings_seen[key] = value
        return changed

    def _apply_settings(self):
        """Pull current values from NVDA config (the Settings panel) into the
        live state. Called when play mode turns on."""
        if self._setting_changed("speakNotes"):
            self.speak_notes = _cfg("speakNotes", self.speak_notes)
        self.speak_note_names = _cfg("speakNoteNames", True)
        if self._setting_changed("noSustain"):
            self.no_sustain = _cfg("noSustain", self.no_sustain)
        locked = self._session is not None and self._session.tempo_locked
        if not locked and self._setting_changed("tempo"):
            self.bpm = _cfg("tempo", self.bpm)
        if self._setting_changed("masterVolume"):
            self.master_volume = _cfg("masterVolume", 80) / 100.0
        if self._setting_changed("transpose"):
            self.transpose = _cfg("transpose", self.transpose)
        # additional customization
        if self._setting_changed("defaultOctaveShift"):
            self.octave_shift = _cfg("defaultOctaveShift", 0)
        if self._setting_changed("bendRange"):
            self.bend_range = _cfg("bendRange", 2)
        self.bend_step = _cfg("bendStep", 50) / 100.0
        self.drone_volume = _cfg("droneVolume", 70) / 100.0
        self.rhythm_volume = _cfg("rhythmVolume", 70) / 100.0
        self.rhythm_ornaments = _cfg("rhythmOrnaments", False)
        self.stereo_width = _cfg("stereoWidth", True)
        try:
            if self.synth is not None:
                self.synth.set_stereo_width(self.stereo_width)
        except Exception:
            pass
        self.scale_speak = _cfg("scaleSpeak", True)
        self.announce_accidentals = _cfg("announceAccidentals", True)
        self.wrap_selection = _cfg("wrapSelection", True)
        self.note_speech_interrupt = _cfg("noteSpeechInterrupt", False)
        self.instrument_speech_interrupt = _cfg("instrumentSpeechInterrupt", True)
        self.layer_count_in = _cfg("layerCountIn", True)
        self.message_speech_interrupt = _cfg("messageSpeechInterrupt", True)
        self.midi_auto_play = _cfg("midiAutoPlay", True)
        self.midi_snap = _cfg("midiSnapToMaqam", True)
        self.intonation = self._saved_intonation()
        # concert-pitch tuning (A4 reference)
        try:
            MAQ.set_concert_pitch(_cfg("concertPitch", 440))
        except Exception:
            pass
        # reverb
        if self._setting_changed("reverbOn"):
            self.reverb_on = _cfg("reverbOn", False)
        self.reverb_amount = _cfg("reverbAmount", 25) / 100.0
        if self._setting_changed("echoOn"):
            self.echo_on = _cfg("echoOn", False)
        self.echo_amount = _cfg("echoAmount", 32) / 100.0
        self.echo_time_ms = float(_cfg("echoTime", 300))
        try:
            self.synth.set_reverb(self.reverb_on, self.reverb_amount)
            self.synth.set_echo(self.echo_on, self.echo_amount, 0.42, self.echo_time_ms)
        except Exception:
            pass
        try:
            self.synth.set_master(self.master_volume)
        except Exception:
            pass
        # restore the chosen sound engine (SoundFont engine loads on demand)
        engine = _cfg("engineMode", "builtin")
        if engine == "soundfont":
            if self._ensure_sf_engine():
                self._sf_active = True
                self.sf_program = _cfg("soundfontProgram", 0)
            else:
                self._sf_active = False
        else:
            self._sf_active = False
        if self.sf_engine is not None:
            try:
                self.sf_engine.set_master(self.master_volume)
                self.sf_engine.set_reverb(self.reverb_on, self.reverb_amount)
            except Exception:
                pass
        # optionally start the drone automatically
        if _cfg("startDroneOn", False) and not self.drone_on:
            self.drone_on = True
            self._start_drone()

    def _bind_feature_gestures(self):
        """Bind all feature commands — only while play mode is on, so they
        never clash with NVDA or other add-ons at other times."""
        for gest, scriptName in self._FEATURE_GESTURES.items():
            try:
                self.bindGesture(gest, scriptName[len("script_"):])
            except Exception:
                pass

    def _unbind_feature_gestures(self):
        try:
            self.clearGestureBindings()
            # re-add the global toggle binding (cleared by the line above)
            self.bindGesture("kb:NVDA+shift+" + TOGGLE_KEY, "togglePlayMode")
        except Exception:
            pass

    @script(description=_("Next maqam"))
    def script_nextMaqam(self, gesture):
        self._select_maqam(self.maqam + 1)

    @script(description=_("Previous maqam"))
    def script_prevMaqam(self, gesture):
        self._select_maqam(self.maqam - 1)

    @script(description=_("Next instrument"))
    def script_nextInstrument(self, gesture):
        if getattr(self, "_sf_active", False):
            self._select_instrument(getattr(self, "sf_program", 0) + 1)
        else:
            self._select_instrument(self.instrument + 1)

    @script(description=_("Previous instrument"))
    def script_prevInstrument(self, gesture):
        if getattr(self, "_sf_active", False):
            self._select_instrument(getattr(self, "sf_program", 0) - 1)
        else:
            self._select_instrument(self.instrument - 1)

    @script(description=_("Cycle the upper jins to build a compound maqam"))
    def script_nextUpperJins(self, gesture):
        self._cycle_upper(1)

    @script(description=_("Cycle the upper jins backward"))
    def script_prevUpperJins(self, gesture):
        self._cycle_upper(-1)

    @script(description=_("Cycle the lower jins"))
    def script_nextLowerJins(self, gesture):
        self._cycle_lower(1)

    @script(description=_("Cycle the lower jins backward"))
    def script_prevLowerJins(self, gesture):
        self._cycle_lower(-1)

    @script(description=_("Reset the maqam to its own ajnas"))
    def script_resetJins(self, gesture):
        self._do_reset_jins()

    def _do_reset_jins(self):
        self.cur_lower = None
        self.cur_upper = None
        self.cur_join = None
        self._msg(_("Reset to {name}").format(name=NAMES.say(MAQ.MAQAMS[self.maqam]["n"])))

    @script(description=_("Transpose up a semitone"))
    def script_transposeUp(self, gesture):
        self._do_transpose(1)

    @script(description=_("Transpose down a semitone"))
    def script_transposeDown(self, gesture):
        self._do_transpose(-1)

    def _do_transpose(self, direction):
        self.transpose = max(-12, min(12, self.transpose + direction))
        if self.drone_on:
            self._start_drone()  # retune ison to the new pitch
        n = ("+%d" % self.transpose) if self.transpose > 0 else str(self.transpose)
        self._msg(_("Transpose {n}").format(n=n))

    @script(description=_("Toggle the rhythm pattern on or off"))
    def script_toggleRhythm(self, gesture):
        self._toggle_iqa()

    @script(description=_("Next rhythm pattern"))
    def script_nextRhythm(self, gesture):
        self._select_iqa(self.iqa_index + 1)

    @script(description=_("Toggle rhythm ornamentation (soft fill strokes between the main beats)"))
    def script_toggleRhythmOrnaments(self, gesture):
        self.rhythm_ornaments = not getattr(self, "rhythm_ornaments", False)
        try:
            config.conf[CONFIG_SECTION]["rhythmOrnaments"] = self.rhythm_ornaments
        except Exception:
            pass
        self._msg(_("Rhythm ornaments on") if self.rhythm_ornaments
                  else _("Rhythm ornaments off"))

    @script(description=_("Toggle speaking the note names as you play"))
    def script_toggleSpeakNotes(self, gesture):
        self.speak_notes = not self.speak_notes
        self._msg(_("Speak notes on") if self.speak_notes else _("Speak notes off"))

    @script(description=_("Speak the current maqam, jins, instrument and transpose"))
    def script_whereAmI(self, gesture):
        self._announce_state()

    @script(description=_("Faster tempo"))
    def script_tempoUp(self, gesture):
        if self._tempo_locked_by_layers():
            return
        self.bpm = min(240, self.bpm + 6)
        self._msg(_("Tempo {n}").format(n=self.bpm))

    @script(description=_("Slower tempo"))
    def script_tempoDown(self, gesture):
        if self._tempo_locked_by_layers():
            return
        self.bpm = max(40, self.bpm - 6)
        self._msg(_("Tempo {n}").format(n=self.bpm))

    def _tempo_locked_by_layers(self):
        """While layers exist, the tempo is fixed so the layers stay in sync.
        Tell the user instead of silently changing nothing."""
        if self._session is not None and self._session.tempo_locked:
            self._msg(_("Tempo is locked while you have layers. Clear them to change it."))
            return True
        return False

    @script(description=_("Tap tempo: tap this several times in rhythm to set the tempo"))
    def script_tapTempo(self, gesture):
        if self._tempo_locked_by_layers():
            return
        # the moment the keys went down, not the later one when NVDA got round to
        # this command, which wobbles with whatever NVDA is doing
        now = _time_now()
        if 0.0 <= now - self._command_time < 1.0:
            now = self._command_time
            self._command_time = 0.0
        taps = getattr(self, "_tap_times", [])
        # forget taps older than 2.5 seconds so a new tapping session starts fresh
        if taps and (now - taps[-1]) > 2.5:
            taps = []
        taps.append(now)
        # keep the last several taps for a stable average
        taps = taps[-6:]
        self._tap_times = taps
        if len(taps) < 2:
            self._msg(_("Tap again to set the tempo."))
            return
        # average the intervals between consecutive taps
        intervals = [taps[i + 1] - taps[i] for i in range(len(taps) - 1)]
        avg = sum(intervals) / len(intervals)
        if avg <= 0:
            return
        bpm = int(round(60.0 / avg))
        bpm = max(40, min(240, bpm))
        self.bpm = bpm
        self._msg(_("Tempo {n}").format(n=bpm))

    @script(description=_("Stop all sound now"))
    def script_stopSound(self, gesture):
        self._stop_everything()
        self._msg(_("Stopped"))

    @script(description=_("Stop all sound and exit the keyboard"))
    def script_stopAndExit(self, gesture):
        self._leave_play_mode(_("Maqam keyboard stopped and off."))

    def _stop_everything(self):
        """Silence notes and halt the drone, metronome and rhythm loops, and any
        studio playback (layers, mix, arrangement, or a loaded MIDI file). This is
        the single place that brings the add-on fully quiet, so every stop path —
        the stop command, panic, leaving play mode, toggling the add-on off —
        also stops the studio player."""
        # First what would go on making notes, then the notes themselves.
        self.iqa_stop.set()
        self.drone_stop.set()
        self.metro_stop.set()
        count_in, self._count_in = self._count_in, None
        if count_in is not None:
            count_in.set()
        if self._device_test is not None:
            self._device_test.cancel()
        phrase_stop = getattr(self, "_phrase_stop", None)
        if phrase_stop is not None:
            phrase_stop.set()
        self._stop_session_playback()
        self.iqa_on = self.drone_on = self.metro_on = False
        with self._voice_lock:
            self._active_voices.clear()
            self._pedal_held = []
            self._midi_notes.clear()
            self._midi_sustained = []
            self._drone_voices = []
            self._held_notes.clear()
            for engine in (self.synth, self.sf_engine):
                if engine is not None:
                    try:
                        engine.stop_all()
                    except Exception:
                        _log_failure("an engine did not stop")
        # plug-in instruments and SFZ
        silence = getattr(self, "_silence_plugins", None)
        if silence is not None:
            try:
                silence()
            except Exception:
                _log_failure("the plug-ins did not stop")
        # let the pitch wheel go
        self._pitch_key = None
        self._pitch_dir = 0
        self._pitch_target = 0.0
        self._vibrato_until = 0.0
        if self._pitch_bend:
            self._ensure_glide()

    @staticmethod
    def _spoken_gesture(gesture):
        """'kb:NVDA+shift+rightArrow' -> 'NVDA+shift+right arrow', with the key
        names NVDA itself uses in the user's language."""
        try:
            from keyLabels import localizedKeyLabels as labels
        except Exception:
            labels = {}
        keys = gesture.split(":", 1)[1].split("+")
        return "+".join(k if k == "NVDA" else labels.get(k.lower(), k) for k in keys)

    def _command_groups(self):
        """The headings of the command reference and the commands under each."""
        return (
            # Translators: headings in the command reference
            (_("Maqam and jins:"),
             "nextMaqam prevMaqam firstMaqam randomMaqam chooseMaqam nextUpperJins "
             "prevUpperJins nextLowerJins prevLowerJins announceJins announceScale "
             "maqamInfo playScale playSayr playTonic whereAmI "
             "chooseIntonation nextIntonation compareIntonations"),
            (_("Instruments and sound:"),
             "nextInstrument prevInstrument nextInstrumentBank prevInstrumentBank "
             "chooseInstrument announceInstrument switchEngine loadSounds loadSFZ nativePlugins "
             "effectsRack toggleReverb toggleEcho volumeUp volumeDown octaveUp octaveDown "
             "toggleNoSustain toggleHoldPedal toggleSpeakNotes toggleMidiInput testSound "
             "reportLatency testSoundDevice"),
            (_("Rhythm, drone and tempo:"),
             "toggleRhythm nextRhythm chooseRhythm announceRhythm readRhythmBeats "
             "nextStylePart endStyle "
             "toggleDrone toggleMetro tempoUp tempoDown tapTempo toggleJamAlong"),
            (_("Stopping, help and the menu:"),
             "stopSound panic stopAndExit resetAll help openMenu"),
            (_("Recording:"),
             "toggleRecord playRecording saveRecording clearRecording prevSavedRecording "
             "nextSavedRecording loadRecording deleteSavedRecording"),
            (_("The studio, and recording in layers:"),
             "openStudio toggleLayer playLayers undoLayer clearLayers exportLayers"),
            (_("Mixing the layers:"),
             "mixSelectNext mixSelectPrev mixVolumeUp mixVolumeDown mixPanLeft mixPanRight "
             "mixToggleMute mixToggleSolo mixPlay mixReset autoFadeIn autoFadeOut autoClear"),
            (_("Repeating your layers as a longer piece:"),
             "arrangePlay arrangeMore arrangeFewer arrangeExport"),
            (_("Opening and playing files (MIDI, MusicXML, ABC):"),
             "playMidiFile midiPlayPause midiPrevFile midiNextFile toggleLoop stopStudio "
             "describeMidi pieceStatistics openMidiToolsWindow useRecording"),
            (_("Changing the recording or the loaded file:"),
             "transposeRecording retuneRecording quantizeRecording swingRecording "
             "humanizeRecording legatoRecording staccatoRecording reverseRecording "
             "addDroneToRecording analyzeMaqam exportMidi exportMusicXML exportABC"),
            (_("Editing note by note:"),
             "openNoteEditorWindow editNextNote editPrevNote editFirstNote editLastNote "
             "editWhereAmI editPitchUp editPitchDown editQuarterFlat editQuarterSharp "
             "editNatural editLonger editShorter editLouder editQuieter editNudgeEarlier "
             "editNudgeLater editCycleGrid editInsertNote editDeleteNote editUndo editRedo"),
            (_("Theory and practice:"),
             "describeMaqam maqamCharacter maqamFamily describeIntervals suggestModulations "
             "playSayrPhrase generateTaqsim exportScala openPractice"),
        )

    def _build_reference_lines(self):
        """The full command reference as a list of lines. The shortcuts and what
        they do come from the live gesture table, so none can be missing or stale."""
        L = [_("Maqamusic — command reference"), "",
             _("Turn the keyboard on or off: NVDA+Shift+P"), "",
             _("Playing notes:"),
             _("  The three bottom letter rows play the scale. Each row is one octave: the Z row is low, the A row is one octave up, the Q row one octave higher. The same column across rows is the same note in different octaves."),
             _("  Hold Shift with a key for a flat (bemol) note."),
             _("  Hold Alt with a key for a half-flat (half bemol) note."),
             _("  Number keys 1 to 0 choose maqams 1 to 10, with Shift 11 to 20, and with Alt from 21 on."),
             "",
             _("Keys that work while playing (no modifier):"),
             _("  Minus ( - ): transpose down a semitone"),
             _("  Equals ( = ): transpose up a semitone"),
             _("  Backspace: reset the jins to the maqam default"),
             _("  Space: stop all sound"),
             _("  Escape: stop all sound and turn the keyboard off"),
             _("  F1: open this command reference"),
             _("  F2: start or stop recording      F3: play the recording"),
             _("  F4: save recording      F5: load the selected recording"),
             _("  F6: delete the selected recording      F7: clear recording"),
             _("  F8 / F9: previous / next saved recording"),
             "",
             _("Pitch wheel (while playing):"),
             _("  Hold Right or Left arrow: bend the sounding notes up or down; release to spring back"),
             _("  A quick tap of Right or Left: a short vibrato"),
             _("  Up / Down arrow: widen or narrow how far a full bend reaches")]
        keys = {}
        for gesture, script_name in self._FEATURE_GESTURES.items():
            keys.setdefault(script_name[len("script_"):], []).append(self._spoken_gesture(gesture))

        def add(name):
            for key in keys.pop(name, ()):
                # Translators: one line of the command reference, a shortcut and
                # what it does
                L.append("  " + _("{key}: {action}").format(
                    key=key, action=getattr(self, "script_" + name).__doc__))
        for title, names in self._command_groups():
            L.extend(["", title])
            for name in names.split():
                add(name)
        if keys:
            # Translators: heading in the command reference
            L.extend(["", _("Other commands:")])
            for name in list(keys):
                add(name)
        L.append("")
        L.append(_("Every command above can be reassigned in NVDA's Input Gestures dialog, under the Maqamusic category. A few extra commands (such as switching MIDI playback to the SoundFont engine) have no default shortcut and can be assigned there too."))
        L.append("")
        L.append(_("Tip: most settings (default maqam, instrument, volumes, and more) are in NVDA Settings, Maqamusic category."))
        return L

    def _run_tracked_dialog(self, dlg):
        """Show a modal dialog while marking _dialog_open so the musical key hook
        steps aside (arrows, typing, etc. work normally in the dialog). The flag
        is set now and cleared ONLY when the dialog is destroyed — never on the
        call returning, because runScriptModalDialog does not block, so clearing
        on return would drop the flag while the dialog is still open (which let
        the arrows keep bending in the help window)."""
        token = object()
        self._dialog_tokens.add(token)
        dialog_id = dlg.GetId()

        def _closed(_result=None):
            self._dialog_tokens.discard(token)

        def _clear(_evt):
            # The destroy event also climbs up from the controls inside, so check
            # whose it is, by window id: by then wx no longer hands back the same
            # Python object, and comparing objects left the notes off for good.
            if _evt.GetId() == dialog_id:
                _closed()
            _evt.Skip()
        for ev in ("EVT_WINDOW_DESTROY", "EVT_CLOSE"):
            try:
                dlg.Bind(getattr(wx, ev), _clear)
            except Exception:
                pass
        try:
            runner = getattr(gui, "runScriptModalDialog", None)
            if runner is not None:
                runner(dlg, _closed)   # returns at once; calls back when closed
            else:
                try:
                    dlg.ShowModal()  # blocking
                finally:
                    self._dialog_tokens.discard(token)
                    try:
                        dlg.Destroy()
                    except Exception:
                        pass
        except Exception:
            self._dialog_tokens.discard(token)
            _log_failure("a dialog did not open")

    def _run_file_dialog(self, dlg):
        """Show a native file open/save dialog (which is modal and blocking)
        while marking _dialog_open, so the musical key hook steps aside and the
        user can type a filename and use the dialog normally. Returns the chosen
        path on OK, else None, and always destroys the dialog and clears the flag.

        Without this, the raw key hook keeps capturing keys while the file
        browser is up (play mode is still on), so the player can't type — this is
        the fix for that."""
        path = None
        token = object()
        self._dialog_tokens.add(token)
        try:
            if dlg.ShowModal() == wx.ID_OK:
                path = dlg.GetPath()
        except Exception:
            _log_failure("the file dialog failed")
            path = None
        finally:
            self._dialog_tokens.discard(token)
            try:
                dlg.Destroy()
            except Exception:
                pass
        return path

    def _speak_full_summary(self):
        """F1 while playing: open the reference window (falls back to speaking
        a short summary if the GUI is not available)."""
        lines = self._build_reference_lines()
        if _HAVE_GUI and wx is not None:
            try:
                self._show_help_window(lines)  # does its own CallAfter
                return
            except Exception:
                pass
        # fallback: speak a brief summary
        self._msg(_("Maqam keyboard reference. Press NVDA+Shift+P to toggle. "
                     "Letter rows play; Shift is flat, Alt is half-flat. "
                     "Minus and equals transpose, Backspace resets. "
                     "All commands are in NVDA Input Gestures, Maqamusic category."))

    def _open_webaudio_engine(self):
        """Open the enhanced WebAudio simulator inside an embedded browser view.
        Stops the built-in engine's sound first so the two don't overlap."""
        if not (_HAVE_GUI and wx is not None):
            self._msg(_("The enhanced engine needs the graphical interface and isn't available here."))
            return
        # silence the built-in engine while the enhanced one is open
        try:
            self._stop_everything()
        except Exception:
            pass
        html_path = _web_html_path()
        if not os.path.isfile(html_path):
            self._msg(_("The enhanced engine files are missing from the add-on."))
            return
        lang = "en"
        try:
            import languageHandler
            lang = languageHandler.getLanguage() or "en"
        except Exception:
            pass

        def _open():
            # The enhanced engine needs a modern (Chromium/Edge) web backend so
            # it can run Web Audio. The old IE backend can't. Check explicitly and,
            # if the modern backend is missing, point the user to the small free
            # Microsoft WebView2 runtime instead of failing cryptically.
            try:
                from wx import html2
            except Exception:
                self._msg(_("The enhanced WebAudio engine could not start because this "
                             "copy of NVDA has no web view component. Please use the "
                             "built-in engine."))
                return
            edge_ok = False
            try:
                backend = getattr(html2, "WebViewBackendEdge", None)
                if backend is not None:
                    edge_ok = bool(html2.WebView.IsBackendAvailable(backend))
            except Exception:
                edge_ok = False
            if not edge_ok:
                self._offer_webview2_install()
                return
            try:
                parent = gui.mainFrame
            except Exception:
                parent = None
            try:
                dlg = MaqamWebAudioDialog(parent, html_path, lang)
                dlg.Show()
                dlg.Raise()
                try:
                    dlg.web.SetFocus()
                except Exception:
                    pass
                self._msg(_("Enhanced WebAudio engine open. Press Escape in its "
                             "window to close it."))
            except Exception:
                self._offer_webview2_install()

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _offer_webview2_install(self):
        """The Edge/WebView2 runtime needed to host the enhanced engine inside the
        add-on's own window isn't present. Explain plainly and offer to download
        Microsoft's free installer directly (a small "Evergreen Bootstrapper"
        executable the user runs once). The built-in and SoundFont engines need
        none of this and are the recommended path."""
        # direct download of the Evergreen Standalone/Bootstrapper installer
        installer_url = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
        info_url = "https://developer.microsoft.com/en-us/microsoft-edge/webview2/"
        msg = _("The enhanced (WebAudio) engine runs inside this add-on's own "
                "window, but to do that Windows needs Microsoft's free WebView2 "
                "runtime, which isn't installed on this computer. The built-in and "
                "SoundFont engines work without it.\n\n"
                "Would you like to download the WebView2 installer now? Choosing "
                "Yes downloads a small Microsoft installer (MicrosoftEdgeWebview2"
                "Setup.exe); run it once, then reopen the enhanced engine.")

        def _ask():
            res = None
            try:
                res = gui.messageBox(
                    msg, _("Enhanced engine needs WebView2"),
                    wx.YES_NO | wx.ICON_QUESTION)
            except Exception:
                res = None
            if res == wx.YES:
                # try the direct installer download first; if that somehow fails,
                # fall back to the information page which has a manual link.
                ok = self._open_url(installer_url)
                if not ok:
                    self._open_url(info_url)
        try:
            wx.CallAfter(_ask)
        except Exception:
            _ask()

    def _open_url(self, url):
        """Open a URL in the user's default browser. NVDA runs in a frozen
        Python where the webbrowser module is often unreliable, so prefer the
        Windows shell (os.startfile / ShellExecute), which always uses the
        registered default browser, and fall back through the alternatives.
        Returns True if some method reported success."""
        # 1) os.startfile — the normal Windows way, uses the default browser
        try:
            os.startfile(url)
            return True
        except Exception:
            pass
        # 2) ShellExecute via ctypes — same effect, lower level
        try:
            import ctypes
            res = ctypes.windll.shell32.ShellExecuteW(None, u"open", url, None, None, 1)
            # ShellExecute returns a value > 32 on success
            if not res or int(res) > 32:
                return True
        except Exception:
            pass
        # 3) webbrowser module — last resort
        try:
            import webbrowser
            if webbrowser.open(url):
                return True
        except Exception:
            pass
        # 4) nothing worked: tell the user what to search for
        self._msg(_("Could not open the page automatically. Please search the web for "
                     "'Microsoft Edge WebView2 Runtime' and install it."))
        return False

    def _open_instrument_picker(self):
        """Open a list dialog to choose the instrument. For the SoundFont engine
        this lists all 128 General MIDI instruments; otherwise the built-in set.
        The list supports first-character typing (numbers and letters), so the
        user can jump quickly, and selecting applies the instrument immediately."""
        if not (_HAVE_GUI and wx is not None):
            self._msg(_("The instrument list needs the graphical interface."))
            return
        sf_mode = getattr(self, "_sf_active", False) and SF_ENGINE is not None
        if sf_mode:
            items = ["%d. %s" % (i, NAMES.say(n)) for i, n in enumerate(SF_ENGINE.GM_NAMES)]
            others = SF_ENGINE.GM_NAMES
            current = getattr(self, "sf_program", 0)
            title = _("Choose a SoundFont instrument")
        else:
            others = [inst["n"] for inst in SYNTH.INSTRUMENTS]
            items = ["%d. %s" % (i, NAMES.say(n)) for i, n in enumerate(others)]
            current = self.instrument
            title = _("Choose an instrument")
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamInstrumentDialog(parent, title, items, current, others)

                # Apply the choice inside the callback (the runner is non-blocking).
                def _on_done(idx):
                    try:
                        self._select_instrument(idx)
                    except Exception:
                        pass
                dlg.on_choose = _on_done
                # Run modally with the key hook stepped aside, so the list's own
                # keys (arrows, first-letter typing, Enter, Escape) work normally.
                self._run_tracked_dialog(dlg)
            except Exception:
                self._msg(_("Could not open the instrument list."))

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _show_help_window(self, lines):
        """Open the arrow-navigable reference dialog. Shown modally through
        NVDA's gui helper so focus and Escape behave correctly."""
        lines = REASONS.page(lines)
        full_text = "\n".join(lines)
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamHelpDialog(parent, lines, full_text)
                self._run_tracked_dialog(dlg)
            except Exception:
                try:
                    self._msg(_("Could not open the reference window. All commands "
                                 "are in NVDA Input Gestures, Maqamusic category."))
                except Exception:
                    pass

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    @script(description=_("Toggle the drone (ison) on the tonic"))
    def script_toggleDrone(self, gesture):
        self._toggle_drone()

    @script(description=_("Toggle the metronome"))
    def script_toggleMetro(self, gesture):
        self._toggle_metro()

    @script(description=_("Toggle no-sustain (short notes) mode"))
    def script_toggleNoSustain(self, gesture):
        self.no_sustain = not self.no_sustain
        self._msg(_("Short notes on") if self.no_sustain else _("Sustain restored"))

    @script(description=_("Toggle the hold pedal (keep notes ringing after release)"))
    def script_toggleHoldPedal(self, gesture):
        self.hold_pedal = not self.hold_pedal
        if self.hold_pedal:
            self._msg(_("Hold pedal on"))
        else:
            # release everything the pedal was holding
            held, self._pedal_held = self._pedal_held, []
            for h in held:
                self._release_voice(h)
            self._msg(_("Hold pedal off"))

    @script(description=_("Next instrument in the second bank (jump forward by ten)"))
    def script_nextInstrumentBank(self, gesture):
        # jump forward by 10 to reach a later bank quickly
        if getattr(self, "_sf_active", False):
            self._select_instrument(getattr(self, "sf_program", 0) + 10)
        else:
            self._select_instrument(self.instrument + 10)

    @script(description=_("Previous instrument bank (jump back by ten)"))
    def script_prevInstrumentBank(self, gesture):
        if getattr(self, "_sf_active", False):
            self._select_instrument(getattr(self, "sf_program", 0) - 10)
        else:
            self._select_instrument(self.instrument - 10)

    @script(description=_("Open a list to choose the instrument (type a number or letter to jump)"))
    def script_chooseInstrument(self, gesture):
        self._open_instrument_picker()

    @script(description=_("Open a list of all maqams to choose from (type to jump)"))
    def script_chooseMaqam(self, gesture):
        self._open_maqam_picker()

    def _open_maqam_picker(self):
        """A searchable list of all maqams, mirroring the instrument picker. Pick
        one and it becomes the active maqam at once. Helpful when there are many
        maqams and arrowing through them is slow."""
        if not (_HAVE_GUI and wx is not None):
            self._msg(_("The maqam list needs the graphical interface."))
            return
        items = []
        for i, m in enumerate(MAQ.MAQAMS):
            # show the maqam name and a short character note for context
            label = "%d. %s" % (i + 1, NAMES.say(m["n"]))
            info = NAMES.mood(m["n"])
            if info and info[1]:
                # (family, character); take a few words of the character
                desc = re.split("[;,؛،]", info[1])[0].strip()
                if desc:
                    label += " — %s" % desc
            items.append(label)
        current = self.maqam
        title = _("Choose a maqam")
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamInstrumentDialog(parent, title, items, current,
                                            [m["n"] for m in MAQ.MAQAMS])

                # Apply the choice INSIDE the callback: the dialog runner does
                # not block, so any code after it would run before the user has
                # chosen. on_choose fires when they confirm a selection.
                def _on_done(idx):
                    try:
                        self._select_maqam(idx)
                    except Exception:
                        pass
                dlg.on_choose = _on_done
                self._run_tracked_dialog(dlg)
            except Exception:
                self._msg(_("Could not open the maqam list."))

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    @script(description=_("Announce the notes of the current scale"))
    def script_announceScale(self, gesture):
        self._announce_scale()

    @script(description=_("Open a list of all rhythms (iqa'at) to choose from (type to jump)"))
    def script_chooseRhythm(self, gesture):
        self._open_rhythm_picker()

    @script(description=_("Read out the beats of the current rhythm (dum, tak and rests)"))
    def script_readRhythmBeats(self, gesture):
        iq = IQ.IQAAT[self.iqa_index]
        # speak the beats using Arabic stroke names (dum/tak/es) when NVDA is in
        # Arabic, otherwise English (dum/tak/rest).
        ar = False
        try:
            import languageHandler
            ar = (languageHandler.getLanguage() or "en").lower().startswith("ar")
        except Exception:
            ar = False
        beats = IQ.beat_reading_ar(iq) if ar else IQ.beat_reading(iq)
        self._msg(_("{name}, {beats} beats: {pattern}").format(
            name=NAMES.say(iq["n"]), beats=iq.get("beats", len(iq["pat"])), pattern=beats))

    def _open_rhythm_picker(self):
        """A searchable list of all rhythms (iqa'at), mirroring the maqam and
        instrument pickers. Choosing one makes it the active rhythm at once."""
        if not (_HAVE_GUI and wx is not None):
            self._msg(_("The rhythm list needs the graphical interface."))
            return
        items = []
        for i, iq in enumerate(IQ.IQAAT):
            # show the rhythm name and its time signature (beats) for context
            items.append("%d. %s (%d)" % (i + 1, NAMES.say(iq["n"]), iq.get("beats", 0)))
        current = self.iqa_index
        title = _("Choose a rhythm")
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamInstrumentDialog(parent, title, items, current,
                                            [iq["n"] for iq in IQ.IQAAT])

                # Apply the choice inside the callback (the runner is non-blocking).
                def _on_done(idx):
                    try:
                        self._select_iqa(idx)
                        # turn the rhythm on if it wasn't, so the choice is heard
                        if not self.iqa_on:
                            self._toggle_iqa()
                    except Exception:
                        pass
                dlg.on_choose = _on_done
                self._run_tracked_dialog(dlg)
            except Exception:
                self._msg(_("Could not open the rhythm list."))

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    @script(description=_("Describe the current maqam: its family and character"))
    def script_maqamInfo(self, gesture):
        m = MAQ.MAQAMS[self.maqam]
        info = NAMES.mood(m["n"])
        if info:
            family, mood = info
            text = _("{name}. Family: {family}. {mood}.").format(
                name=NAMES.say(m["n"]), family=family, mood=mood)
        else:
            text = NAMES.say(m["n"]) + "."
        if self.intonation != "24tet":
            degs = MAQ.tuned_degrees(m, self.intonation, self.cur_lower, self.cur_upper,
                                     self.cur_join)
            # Translators: end of the maqam info: whose quarter tones are played,
            # and how many cents its notes stand above the tonic
            text += " " + _("Intonation: {name}. Cents above the tonic: {cents}.").format(
                name=MAQ.intonation_name(self.intonation),
                cents=", ".join(str(int(round(c))) for c in degs[1:]))
        self._msg(text)

    # ---------- intonation: whose quarter tones ----------

    @staticmethod
    def _saved_intonation():
        key = _cfg("intonation", "24tet")
        return key if key in MAQ.INTONATIONS else "24tet"

    def _use_intonation(self, key, say=True):
        """Play in another intonation from the next note on. Notes that are ringing
        keep their pitch: each is held by its own handle, not by its frequency."""
        tonic = self._tonic_freq()
        self.intonation = key if key in MAQ.INTONATIONS else "24tet"
        if config is not None:
            try:
                config.conf[CONFIG_SECTION]["intonation"] = self.intonation
            except Exception:
                _log_failure("the intonation was not saved")
        # The drone moves only if its own note does: under Sikah, not under Rast.
        if self.drone_on and abs(self._tonic_freq() - tonic) > 0.0001:
            self._start_drone()
        if say:
            self._msg(self._intonation_line(self.intonation))

    @staticmethod
    def _intonation_line(key):
        # Translators: an intonation and how high it puts the third of maqam Rast
        return _("{name}: third of Rast at {cents} cents").format(
            name=MAQ.intonation_name(key), cents=int(round(MAQ.rast_third(key))))

    @staticmethod
    def _intonation_note(key):
        """A sentence on where the numbers of an intonation come from."""
        return {
            # Translators: what an intonation is
            "24tet": _("The octave in 24 equal steps, as quarter tones are written. "
                       "This is how Maqamusic has always sounded."),
            # Translators: what an intonation is
            "egyptian": _("A lower Sikah, after tuning presets published by Sami Abu Shumays. "
                          "Bayati is worked out from his Rast."),
            # Translators: what an intonation is
            "syrian": _("A higher Sikah, after a preset for mid 20th century Syria published "
                        "by Sami Abu Shumays. Bayati is worked out from his Rast."),
            # Translators: what an intonation is
            "cairo1932": _("Middle values measured on Egyptian recordings of the 1932 Cairo "
                           "Congress. The players differed a good deal from one another."),
            # Translators: what an intonation is
            "turkish": _("The written theory of Turkish makam music, 53 commas to the octave. "
                         "Players often go lower than it says."),
        }.get(key, "")

    def _play_steps(self, steps):
        """Play (text or None, frequencies, seconds each) one after another on a
        thread, in the sound the keys have now. A text is given time to be heard."""
        stop = self._new_phrase()

        def run():
            for text, freqs, secs in steps:
                if text and not stop.is_set():
                    self._msg(text)
                    stop.wait(0.9 + 0.055 * len(text))
                for freq in freqs:
                    if stop.is_set():
                        return
                    handle = self._start_voice(freq, 92)
                    stop.wait(secs)
                    self._release_voice(handle)
        threading.Thread(target=run, daemon=True).start()

    def _third_of_rast(self, key):
        """[tonic, third] of Rast in an intonation, near middle C."""
        rast = MAQ.MAQAMS[0]
        return [MAQ.freq_for(rast, col, 1, self.transpose, intonation=key) for col in (0, 2)]

    def _hear_third(self, key):
        self._play_steps([(None, self._third_of_rast(key), 0.7)])

    def _hear_scale(self, key):
        """The current maqam, up an octave, as it would sound in an intonation."""
        m = MAQ.MAQAMS[self.maqam]
        n = len(MAQ.active_degrees(m, self.cur_lower, self.cur_upper, self.cur_join))
        self._play_steps([(None, [
            MAQ.freq_for(m, col, 1, self.transpose, 0, self.cur_lower, self.cur_upper,
                         self.cur_join, key) for col in range(n + 1)], 0.35)])

    def _hear_all_thirds(self):
        self._play_steps([(MAQ.intonation_name(key), self._third_of_rast(key), 0.8)
                          for key in MAQ.INTONATION_ORDER])

    @script(description=_("Choose the intonation: whose quarter tones the keyboard plays"))
    def script_chooseIntonation(self, gesture):
        self._open_intonation_dialog()

    @script(description=_("Next intonation (equal quarter tones, Egyptian, Levantine, Cairo 1932, Turkish)"))
    def script_nextIntonation(self, gesture):
        order = MAQ.INTONATION_ORDER
        self._use_intonation(order[(order.index(self.intonation) + 1) % len(order)])

    @script(description=_("Compare the intonations: hear the third of Rast in each, one after another"))
    def script_compareIntonations(self, gesture):
        self._hear_all_thirds()

    def _open_intonation_dialog(self):
        if not (_HAVE_GUI and wx is not None):
            self._use_intonation(self.intonation)
            return

        def _open():
            try:
                self._run_tracked_dialog(MaqamIntonationDialog(gui.mainFrame, self))
            except Exception:
                _log_failure("the intonation list did not open")
                self._msg(_("Could not open the intonation list."))
        wx.CallAfter(_open)

    @script(description=_("Play a characteristic phrase (sayr) of the current maqam"))
    def script_playSayr(self, gesture):
        t = threading.Thread(target=self._sayr_demo_loop)
        t.daemon = True
        t.start()

    @script(description=_("Jump to a random maqam (for practice and discovery)"))
    def script_randomMaqam(self, gesture):
        import random
        self._select_maqam(random.randrange(len(MAQ.MAQAMS)))

    @script(description=_("Toggle reverb (adds a sense of space)"))
    def script_toggleReverb(self, gesture):
        self.reverb_on = not getattr(self, "reverb_on", False)
        amt = getattr(self, "reverb_amount", 0.25)
        # reverb and echo are mutually exclusive; turning reverb on turns echo off
        if self.reverb_on and getattr(self, "echo_on", False):
            self.echo_on = False
            try:
                self.synth.set_echo(False)
            except Exception:
                pass
        try:
            self.synth.set_reverb(self.reverb_on, amt)
        except Exception:
            pass
        # the SoundFont engine has its own reverb too
        if self.sf_engine is not None:
            try:
                self.sf_engine.set_reverb(self.reverb_on, amt)
            except Exception:
                pass
        self._msg(_("Reverb on") if self.reverb_on else _("Reverb off"))

    @script(description=_("Toggle echo: rhythmic stereo repeats for a studio feel"))
    def script_toggleEcho(self, gesture):
        self.echo_on = not getattr(self, "echo_on", False)
        # reverb and echo are mutually exclusive; turning echo on turns reverb off
        if self.echo_on and getattr(self, "reverb_on", False):
            self.reverb_on = False
            try:
                self.synth.set_reverb(False)
            except Exception:
                pass
            if self.sf_engine is not None:
                try:
                    self.sf_engine.set_reverb(False)
                except Exception:
                    pass
        try:
            self.synth.set_echo(self.echo_on,
                                getattr(self, "echo_amount", 0.32),
                                0.42,
                                getattr(self, "echo_time_ms", 300.0))
        except Exception:
            pass
        self._msg(_("Echo on") if self.echo_on else _("Echo off"))

    # ---------- pitch wheel (oriental-keyboard pitch bend) ----------
    # Spring-loaded: holding bends toward a target and releasing glides back to
    # centre. A very quick tap fires a vibrato pulse instead. A background glide
    # thread moves the actual pitch smoothly so bends and the spring-back sound
    # continuous rather than stepped.

    @script(description=_("Pitch wheel: bend the sounding notes up (hold), or tap for vibrato"))
    def script_bendUp(self, gesture):
        # command-bound version: a single nudge up (for users who map a key)
        self._pitch_target = min(self.bend_range, getattr(self, "_pitch_target", 0.0) + 0.5)
        self._ensure_glide()

    @script(description=_("Pitch wheel: bend the sounding notes down (hold), or tap for vibrato"))
    def script_bendDown(self, gesture):
        self._pitch_target = max(-self.bend_range, getattr(self, "_pitch_target", 0.0) - 0.5)
        self._ensure_glide()

    @script(description=_("Pitch wheel: return to centre (no bend)"))
    def script_bendCenter(self, gesture):
        self._pitch_target = 0.0
        self._ensure_glide()
        self._msg(_("Pitch centre"))

    def _pitch_key_event(self, direction, pressed):
        """Handle a hold/release of a pitch-wheel arrow. On press, start bending
        toward the full range in that direction and note the time. On release,
        decide tap-vs-hold: a quick tap becomes a vibrato pulse, a longer hold
        springs back to centre."""
        import time as _t
        now = _t.perf_counter()
        if pressed:
            # ignore auto-repeat (key already down)
            if self._pitch_dir == direction:
                return
            self._pitch_dir = direction
            self._pitch_press_time = now
            self._pitch_target = direction * self.bend_range
            self._ensure_glide()
            # Announce how far this bend reaches, in semitones — the feedback the
            # player relies on to know the current pitch-wheel amount. Spoken as a
            # signed value so up/down is clear.
            try:
                semis = direction * self.bend_range
                if abs(semis) == int(abs(semis)):
                    amount = "%+d" % int(semis)
                else:
                    amount = "%+.1f" % semis
                self._msg(_("Bend {amount} semitones").format(amount=amount))
            except Exception:
                pass
        else:
            if self._pitch_dir != direction:
                return   # the other arrow has taken over since
            held = now - getattr(self, "_pitch_press_time", now)
            self._pitch_dir = 0
            if held < 0.18:
                # quick tap -> a short vibrato pulse in that direction
                self._pitch_target = 0.0
                self._start_vibrato_pulse(direction)
            else:
                # release after a hold -> spring back to centre
                self._pitch_target = 0.0
            self._ensure_glide()

    def _ensure_glide(self):
        """Start the glide thread if it isn't already running."""
        with self._glide_lock:
            if self._glide_thread is not None and self._glide_thread.is_alive():
                return
            self._glide_stop = False
            self._glide_thread = threading.Thread(target=self._glide_loop, daemon=True)
            self._glide_thread.start()

    def _total_bend(self):
        """Semitones of bend now: the arrow keys plus a MIDI keyboard's wheel,
        whose full travel is the usual two semitones."""
        return self._pitch_bend + 2.0 * self._midi_bend

    def _apply_bend(self, semitones):
        """Send the wheel position to everything that may be sounding."""
        for engine in (self.synth, self.sf_engine, getattr(self, "sfz_engine", None)):
            if engine is not None:
                try:
                    engine.set_pitch_bend(semitones)
                except Exception:
                    pass
        # a plug-in keeps its wheel by itself and lives in another process, so tell
        # it only about changes that matter (a cent), and always about the centre
        vid, bridge = getattr(self, "_vst_loaded", None), getattr(self, "_vst_bridge", None)
        if getattr(self, "_vst_as_instrument", False) and vid is not None and bridge is not None:
            last = getattr(self, "_vst_last_wheel", None)
            if last is None or abs(semitones - last) >= 0.01 or (
                    semitones == 0.0 and last != 0.0):
                self._vst_last_wheel = semitones
                try:
                    bridge.pitch_wheel(vid, semitones)
                except Exception:
                    pass

    def _glide_loop(self):
        """Move the actual bend toward the target smoothly, ~60 times a second.
        Exits once it has settled at the target and there is nothing to do."""
        settled = 0
        while not self._glide_stop:
            vib = self._consume_vibrato()
            diff = self._pitch_target - self._pitch_bend
            # glide speed: a responsive spring. Higher factor = snappier; this
            # reaches the target in ~60 ms and springs back just as quickly.
            if abs(diff) < 0.004:
                self._pitch_bend = self._pitch_target
            else:
                self._pitch_bend += diff * 0.28
            self._apply_bend(self._total_bend() + vib)
            if abs(diff) < 0.004 and abs(vib) < 0.001 and not self._vibrato_active():
                settled += 1
                if settled > 6:
                    # Decide to finish under the lock _ensure_glide takes: a key
                    # pressed between the decision and the end of the thread would
                    # otherwise find it "running" and its bend would never start.
                    with self._glide_lock:
                        if self._pitch_target == self._pitch_bend and not self._vibrato_active():
                            self._glide_thread = None
                            return
                    settled = 0
            else:
                settled = 0
            time.sleep(1.0 / 60.0)

    # ---- vibrato pulse (from a quick tap) ----
    def _start_vibrato_pulse(self, direction):
        import time as _t
        self._vibrato_until = _t.perf_counter() + 0.45   # pulse length
        self._vibrato_dir = direction
        self._ensure_glide()

    def _vibrato_active(self):
        import time as _t
        return _t.perf_counter() < getattr(self, "_vibrato_until", 0.0)

    def _consume_vibrato(self):
        """Return the current vibrato offset in semitones (0 if no pulse active).
        A decaying sine so the ornament swells and fades naturally."""
        import time as _t, math as _m
        until = getattr(self, "_vibrato_until", 0.0)
        now = _t.perf_counter()
        if now >= until:
            return 0.0
        remaining = until - now
        # 6 Hz vibrato, depth a quarter tone, fading out as the pulse ends
        depth = 0.5 * (remaining / 0.45)          # fades from 0.5 to 0
        phase = (0.45 - remaining) * 6.0 * 2.0 * _m.pi
        return depth * 0.5 * _m.sin(phase) * getattr(self, "_vibrato_dir", 1)

    @script(description=_("Panic: stop all sound immediately (clears any stuck notes)"))
    def script_panic(self, gesture):
        self._stop_everything()
        self._msg(_("All sound stopped"))

    @script(description=_("Open the menu bar (File, Play, Instrument, Effects, and more)"))
    def script_openMenu(self, gesture):
        self._open_menu_bar()

    def _open_menu_bar(self):
        """Open the add-on's menu as a classic Windows menu bar in its own small
        window: Left and Right arrows move between the top menus, Up and Down
        move through a menu's items, Right opens a submenu and Left closes it,
        Enter runs an item, and Escape closes. This is a real wx.MenuBar, so the
        navigation is the standard one NVDA users already know."""
        if not (_HAVE_GUI and wx is not None and MENUBAR is not None):
            self._msg(_("The menu needs the graphical interface."))
            return
        # the classic menu-bar window lives in editorwindow; fall back to the
        # popup if that module isn't available for any reason.
        if EDITORWINDOW is None or not hasattr(EDITORWINDOW, "MenuBarWindow"):
            self._open_menu_popup()
            return

        def _open():
            try:
                menus = MENUBAR.build_menu_model(self, v3_enabled=V3_FEATURES_ENABLED)

                def run_command(cb):
                    try:
                        cb()
                    except Exception:
                        pass

                def on_menu_closed():
                    # let the musical-key hook capture keys again once the menu
                    # window is gone
                    self._dialog_open = False

                gui.mainFrame.prePopup()
                # while the menu window is up, the musical-key hook must step
                # aside so the arrow keys navigate the menu (Left/Right between
                # menus) instead of bending the pitch. Setting _dialog_open does
                # exactly that; the window clears it again when it closes.
                self._dialog_open = True
                win = EDITORWINDOW.MenuBarWindow(gui.mainFrame, menus, run_command,
                                                title=_("Maqamusic menu"),
                                                on_close=on_menu_closed)
                win.Show()
                win.open_first_menu()
            except Exception:
                # if the menu-bar window fails, fall back to the popup menu
                self._dialog_open = False
                try:
                    gui.mainFrame.postPopup()
                except Exception:
                    pass
                self._open_menu_popup()

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _open_menu_popup(self):
        """Fallback: present the whole menu as a single popup (top menus as
        submenus). Used only if the classic menu-bar window can't be created."""
        if not (_HAVE_GUI and wx is not None and MENUBAR is not None):
            self._msg(_("The menu needs the graphical interface."))
            return

        def _open():
            try:
                menus = MENUBAR.build_menu_model(self, v3_enabled=V3_FEATURES_ENABLED)
                top = wx.Menu()
                id_cb = {}

                def add_items(wxmenu, items):
                    for it in items:
                        if it.separator:
                            wxmenu.AppendSeparator()
                        elif it.is_submenu():
                            sub = wx.Menu()
                            add_items(sub, it.children)
                            wxmenu.AppendSubMenu(sub, it.label)
                        else:
                            mi = wxmenu.Append(wx.ID_ANY, it.full_label())
                            if it.callback:
                                id_cb[mi.GetId()] = it.callback

                for m in menus:
                    sub = wx.Menu()
                    add_items(sub, m.children)
                    top.AppendSubMenu(sub, m.label)

                frame = gui.mainFrame
                gui.mainFrame.prePopup()

                def on_select(evt):
                    cb = id_cb.get(evt.GetId())
                    if cb:
                        try:
                            cb()
                        except Exception:
                            pass
                frame.Bind(wx.EVT_MENU, on_select)
                frame.PopupMenu(top)
                try:
                    frame.Unbind(wx.EVT_MENU, handler=on_select)
                except Exception:
                    pass
                gui.mainFrame.postPopup()
                top.Destroy()
            except Exception:
                self._msg(_("Could not open the menu."))

        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    @script(description=_("Connect or disconnect a hardware MIDI keyboard (experimental)"))
    def script_toggleMidiInput(self, gesture):
        self._toggle_midi_input()

    def _toggle_midi_input(self):
        if MIDI_IN is None:
            self._msg(_("MIDI keyboard support isn't available in this copy of the add-on."))
            return
        # if already connected, disconnect
        if self.midi_in is not None and self.midi_in.is_open:
            try:
                self.midi_in.close()
            except Exception:
                _log_failure("the MIDI keyboard did not close cleanly")
            self._midi_let_go()
            self._msg(_("MIDI keyboard disconnected"))
            return
        # create the input handler if needed
        if self.midi_in is None:
            self.midi_in = MIDI_IN.MidiInput(
                on_note_on=self._midi_note_on,
                on_note_off=self._midi_note_off,
                on_control=self._midi_control,
                on_pitchbend=self._midi_pitchbend,
                on_program=self._midi_program,
                on_lost=self._midi_lost)
        devices = self.midi_in.list_devices()
        if not devices:
            self._msg(_("No MIDI keyboard was found. Connect one and try again."))
            return
        # If there is more than one device, ASK which one. Silently grabbing
        # device 0 was a real bug: on many machines device 0 is a virtual or
        # software port rather than the user's keyboard, so the connection
        # "succeeded" while no key ever produced a sound.
        if len(devices) == 1 or not (_HAVE_GUI and wx is not None):
            self._connect_midi_device(0, devices)
            return
        items = ["%d. %s" % (i + 1, n) for i, n in enumerate(devices)]
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamInstrumentDialog(
                    parent, _("Choose a MIDI keyboard"), items, 0)

                def _on_done(idx):
                    try:
                        self._connect_midi_device(idx, devices)
                    except Exception:
                        pass
                dlg.on_choose = _on_done
                self._run_tracked_dialog(dlg)
            except Exception:
                # if the picker can't open, fall back to the first device rather
                # than leaving the user with nothing
                self._connect_midi_device(0, devices)
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _connect_midi_device(self, index, devices):
        """Open one MIDI input device and say what happened — including the real
        reason when it fails, rather than a bare 'could not open'."""
        if not (0 <= index < len(devices)):
            return
        if self.midi_in.open(index):
            self._msg(_("MIDI keyboard connected: {name}").format(
                name=devices[index]))
        else:
            why = getattr(self.midi_in, "last_error", "")
            if why:
                self._msg(_("Could not open the MIDI keyboard ({why}).").format(why=REASONS.reason(why)))
            else:
                self._msg(_("Could not open the MIDI keyboard."))

    def _scale_freqs_for_snapping(self):
        """The current maqam across a few octaves as {written pitch: pitch to play}.
        A key is matched to the written, equal quarter tone, so that the same key
        always gives the same degree whatever the intonation."""
        m = MAQ.MAQAMS[self.maqam]
        degs = MAQ.active_degrees(m, self.cur_lower, self.cur_upper, self.cur_join)
        n = len(degs)
        freqs = {}
        # cover columns spanning several octaves (the layout uses col//n octaves)
        for col in range(-n, n * 5):
            try:
                written, played = [
                    MAQ.freq_for(m, col, 0, self.transpose, 0, self.cur_lower, self.cur_upper,
                                 self.cur_join, how) * 2 ** self.octave_shift
                    for how in (None, self.intonation)]
                freqs[round(written, 4)] = round(played, 4)
            except Exception:
                pass
        return freqs

    def _midi_freq(self, note):
        """Turn a MIDI note number into the pitch to play, honoring the
        'snap to maqam' option. The wheel is applied to the sounding voice."""
        base = MIDI_IN.midi_note_to_freq(note) if MIDI_IN else 440.0
        if getattr(self, "midi_snap", True):
            scale = self._scale_freqs_for_snapping()
            written = MIDI_IN.snap_freq_to_scale(base, sorted(scale))
            base = scale.get(written, written)
        return base

    def _midi_note_on(self, note, velocity):
        """A key was pressed on the hardware MIDI keyboard."""
        # Honour the key's VELOCITY. The old code dropped it, so every note from a
        # touch-sensitive keyboard came out at the same loudness, which rather
        # defeats the point of playing on real keys.
        try:
            vel = max(1, min(127, int(velocity)))
        except Exception:
            vel = 100
        self._cur_velocity = vel
        # the same key again without a note-off between (some controllers do this)
        self._release_voice(self._midi_notes.pop(note, None))
        try:
            if self._playing_drum_kit():
                self._capture_drum(note, vel)
                self.synth.play_drum(note, velocity=vel)
                return
            freq = self._midi_freq(note)
            self._capture_note(freq, vel)
            self._midi_notes[note] = self._start_voice(freq, vel)
        except Exception:
            _log_failure("a note from the MIDI keyboard could not be played")

    def _midi_note_off(self, note):
        handle = self._midi_notes.pop(note, None)
        if handle is not None and self._midi_sustain:
            # the pedal is down: hold the note until it lifts
            self._midi_sustained.append(handle)
            return
        self._release_voice(handle)

    def _midi_control(self, controller, value):
        """Handle MIDI control changes: sustain pedal (CC64) is the main one."""
        if controller == 64:  # sustain pedal
            down = value >= 64
            self._midi_sustain = down
            if not down:
                # pedal released: release everything that was being sustained
                held, self._midi_sustained = self._midi_sustained, []
                for h in held:
                    self._release_voice(h)

    def _midi_pitchbend(self, norm):
        """Pitch-bend wheel moved (norm is -1.0..1.0): slide the sounding notes."""
        self._midi_bend = max(-1.0, min(1.0, float(norm)))
        self._apply_bend(self._total_bend())

    def _midi_let_go(self):
        """The MIDI keyboard is gone: its note-off, pedal-up and wheel-centre
        messages will never come now."""
        held = list(self._midi_notes.values()) + self._midi_sustained
        self._midi_notes.clear()
        self._midi_sustained = []
        self._midi_sustain = False
        for h in held:
            self._release_voice(h)
        self._midi_pitchbend(0.0)

    def _midi_lost(self, name=""):
        self._midi_let_go()
        # Translators: the MIDI keyboard was unplugged while in use
        self._msg(_("MIDI keyboard disconnected: {name}").format(name=name))

    def _midi_program(self, program):
        """A program-change message from the controller selects an instrument."""
        if getattr(self, "_sf_active", False):
            self._run_on_main(self._select_instrument, program % 128)
        else:
            self._run_on_main(self._select_instrument, program % len(SYNTH.INSTRUMENTS))

    @script(description=_("Open the enhanced WebAudio engine (experimental; needs a browser engine on the system)"))
    def script_openWebAudio(self, gesture):
        self._open_webaudio_engine()

    @script(description=_("Switch between the built-in, SoundFont, and enhanced WebAudio sound engines"))
    def script_switchEngine(self, gesture):
        order = ["builtin", "soundfont", "webaudio"]
        cur = _cfg("engineMode", "builtin")
        try:
            i = order.index(cur)
        except ValueError:
            i = 0
        new = order[(i + 1) % len(order)]
        self._use_engine(new)

    def _use_engine(self, mode):
        """Switch the active sound engine, announce it, and (for the SoundFont
        engine) load it on demand with graceful fallback."""
        try:
            config.conf[CONFIG_SECTION]["engineMode"] = mode
        except Exception:
            pass
        # stop anything currently sounding so engines don't overlap
        try:
            self._stop_everything()
        except Exception:
            pass
        self._sfz_active = False
        self._vst_as_instrument = False
        if mode == "builtin":
            self._sf_active = False
            self._msg(_("Built-in engine"))
        elif mode == "soundfont":
            if self._ensure_sf_engine():
                self._sf_active = True
                name = NAMES.say(SF_ENGINE.GM_NAMES[_cfg("soundfontProgram", 0)]) if SF_ENGINE else ""
                self._msg(_("SoundFont engine. Instrument: {prog}").format(prog=name))
            else:
                self._sf_active = False
                try:
                    config.conf[CONFIG_SECTION]["engineMode"] = "builtin"
                except Exception:
                    pass
                # _ensure_sf_engine already explained why; fall back quietly
        else:  # webaudio
            # the enhanced engine is a separate embedded-browser window; the
            # keyboard itself keeps using the built-in engine, so leave _sf_active
            # off. _open_webaudio_engine announces success or offers WebView2.
            self._sf_active = False
            self._open_webaudio_engine()

    def _ensure_sf_engine(self):
        """Create the SoundFont engine if needed. Returns True on success.
        Explains and returns False if it can't be loaded."""
        if SF_ENGINE is None:
            self._msg(_("The SoundFont engine isn't available in this copy of the add-on."))
            return False
        # the soundfont the settings currently point at (empty => bundled)
        want_path = _cfg("soundfontPath", "") or _bundled_soundfont_path()
        # if an engine is already loaded but from a DIFFERENT file than the one now
        # selected, drop it so we reload the new one. Without this, changing the
        # SoundFont in settings had no effect until NVDA restarted, because the old
        # engine (with the old font) was kept and reused.
        if self.sf_engine is not None:
            loaded_path = getattr(self, "_sf_engine_path", None)
            if loaded_path is not None and loaded_path != want_path:
                try:
                    self.sf_engine.close()
                except Exception:
                    pass
                self.sf_engine = None
        if self.sf_engine is not None and self.sf_engine.available:
            # keep program in sync
            try:
                self.sf_engine.set_program(_cfg("soundfontProgram", 0))
            except Exception:
                pass
            return True
        # choose the soundfont file: user's choice, else the bundled one
        path = want_path
        if not path or not os.path.isfile(path):
            self._msg(_("No SoundFont file was found. Choose one in the add-on settings, "
                         "or reinstall to restore the bundled SoundFont."))
            return False
        eng = None
        # Prefer the FluidSynth-backed engine when FluidSynth is installed and the
        # user hasn't opted out. It presents the same interface as SFEngine, so
        # every SoundFont feature (play mode, mixer, MIDI files) transparently
        # gains FluidSynth's correct sample looping and instant master volume.
        if (FLUIDENGINE is not None and FLUID is not None and IS_64BIT
                and _cfg("preferFluidSynth", True)):
            try:
                extra = []
                nd = _cfg("nativeDir", "")
                if nd:
                    extra.append(nd)
                fe = FLUIDENGINE.FluidEngine(
                    FLUID, path,
                    gain=float(getattr(self, "master_volume", 0.9)),
                    extra_dirs=extra)
                if getattr(fe, "available", False):
                    eng = fe
                else:
                    # FluidSynth not actually present/loadable: fall through to
                    # the pure-Python engine silently. This is the normal case
                    # for users who simply haven't installed the DLL.
                    try:
                        fe.close()
                    except Exception:
                        pass
            except Exception:
                eng = None
        if eng is None:
            try:
                use_wasapi = bool(_cfg("soundfontWasapi", False))
                try:
                    eng = SF_ENGINE.SFEngine(path, use_wasapi=use_wasapi)
                except TypeError:
                    # older engine without the use_wasapi parameter
                    eng = SF_ENGINE.SFEngine(path)
            except Exception:
                eng = None
        if eng is None or not eng.available:
            reason = getattr(eng, "last_error", "") if eng else "load failed"
            self._msg(_("The SoundFont engine could not start ({why}). Using the built-in engine.").format(why=REASONS.reason(reason)))
            return False
        self.sf_engine = eng
        self._sf_engine_path = path   # remember which file this engine loaded
        try:
            self.sf_engine.set_program(_cfg("soundfontProgram", 0))
            # start the SoundFont at the user's current master volume, not a fixed
            # level, so the volume keys keep their effect after the engine loads.
            self.sf_engine.set_master(getattr(self, "master_volume", 0.9))
            self.sf_engine.set_reverb(getattr(self, "reverb_on", False),
                                      getattr(self, "reverb_amount", 0.25))
        except Exception:
            pass
        # an SFZ instrument and the effects rack play through this engine's output
        attach = getattr(self, "_attach_sound_hooks", None)
        if attach is not None:
            try:
                attach()
            except Exception:
                _log_failure("the effects did not follow to the new SoundFont")
        return True

    @script(description=_("Play the current scale ascending and descending"))
    def script_playScale(self, gesture):
        self._play_scale_demo()

    @script(description=_("Play the tonic as a pitch reference"))
    def script_playTonic(self, gesture):
        f = self._tonic_freq() * 2  # one octave up from the low ison, comfortable
        self.synth.play(self.instrument, f)
        m = MAQ.MAQAMS[self.maqam]
        self._msg(_("Tonic {t}").format(t=m["tonic"]))

    def _octave_keys_allowed(self):
        if _cfg("octaveShiftKeys", True):
            return True
        # Translators: spoken when an octave key is pressed but switched off
        self._msg(_("The octave keys are turned off in the Maqamusic settings."))
        return False

    @script(description=_("Shift the whole keyboard up an octave"))
    def script_octaveUp(self, gesture):
        if not self._octave_keys_allowed():
            return
        self.octave_shift = min(2, self.octave_shift + 1)
        self._msg(_("Octave {n}").format(n=("+%d" % self.octave_shift) if self.octave_shift > 0 else str(self.octave_shift)))

    @script(description=_("Shift the whole keyboard down an octave"))
    def script_octaveDown(self, gesture):
        if not self._octave_keys_allowed():
            return
        self.octave_shift = max(-2, self.octave_shift - 1)
        self._msg(_("Octave {n}").format(n=("+%d" % self.octave_shift) if self.octave_shift > 0 else str(self.octave_shift)))

    def _apply_master_volume(self):
        """Push the current master volume to BOTH engines, so the volume keys work
        whichever engine is selected (before, only the built-in synth changed and
        the SoundFont stayed at its old level)."""
        try:
            self.synth.set_master(self.master_volume)
        except Exception:
            pass
        if getattr(self, "sf_engine", None) is not None:
            try:
                self.sf_engine.set_master(self.master_volume)
            except Exception:
                pass

    @script(description=_("Louder"))
    def script_volumeUp(self, gesture):
        self.master_volume = min(1.0, self.master_volume + 0.1)
        self._apply_master_volume()
        self._msg(_("Volume {n}").format(n=int(round(self.master_volume * 100))))

    @script(description=_("Quieter"))
    def script_volumeDown(self, gesture):
        self.master_volume = max(0.1, self.master_volume - 0.1)
        self._apply_master_volume()
        self._msg(_("Volume {n}").format(n=int(round(self.master_volume * 100))))

    @script(description=_("Start or stop recording your playing"))
    def script_toggleRecord(self, gesture):
        if self.recording:
            self.recording = False
            self._msg(_("Recording stopped, {n} notes").format(n=len(self.recorded)))
        else:
            self.recorded = []
            self.recording = True
            self._rec_start = time.time()
            self._msg(_("Recording started"))

    @script(description=_("Play back your recording"))
    def script_playRecording(self, gesture):
        if not self.recorded:
            self._msg(_("Nothing recorded yet"))
            return
        if self.recording:
            self.recording = False
        self._msg(_("Playing recording, {n} notes").format(n=len(self.recorded)))
        t = threading.Thread(target=self._playback_loop)
        t.daemon = True
        t.start()

    @script(description=_("Clear your recording"))
    def script_clearRecording(self, gesture):
        self.recorded = []
        self.recording = False
        self._msg(_("Recording cleared"))

    @script(description=_("Save the current recording to a file"))
    def script_saveRecording(self, gesture):
        if not self.recorded:
            self._msg(_("Nothing to save"))
            return
        if self.recording:
            self.recording = False
        name = self._save_recording()
        if name:
            self._msg(_("Saved as {name}").format(name=name))
        else:
            self._msg(_("Could not save the recording"))

    @script(description=_("Select the next saved recording"))
    def script_nextSavedRecording(self, gesture):
        self._browse_saved(1)

    @script(description=_("Export the current recording as a MIDI file"))
    def script_exportMidi(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._export_recording_midi()

    # ---------- audio <-> MIDI conversion ----------

    @script(description=_("Convert an audio file (WAV, or MP3 with FFmpeg) to MIDI"))
    def script_audioToMidi(self, gesture):
        if TRANSCRIBE is None or SCORE is None:
            self._msg(_("The audio-to-MIDI feature isn't available in this copy of the add-on."))
            return
        self._dialog_open = True  # suppress the keyboard before any dialog opens
        self._audio_to_midi_dialog()

    @script(description=_("Convert a MIDI file to audio (WAV, or MP3 with FFmpeg) using the current engine's sound"))
    def script_midiToAudio(self, gesture):
        if RENDERAUDIO is None or MIDIFILE is None or SCORE is None:
            self._msg(_("The MIDI-to-audio feature isn't available in this copy of the add-on."))
            return
        self._dialog_open = True  # suppress the keyboard before any dialog opens
        self._midi_to_audio_dialog()

    def _audio_to_midi_dialog(self):
        """Ask for an input audio file, an output MIDI path, and a sensitivity,
        then transcribe with a progress dialog (cancellable). The keyboard is
        suppressed for the whole flow so its keys never intercept the dialogs."""
        import wx as _wx

        def do_it():
            # suppress the musical keyboard for the entire dialog flow
            self._dialog_open = True
            try:
                has_ff = bool(AUDIODSP and AUDIODSP.have_ffmpeg())
                if has_ff:
                    wildcard = _("Audio files|*.wav;*.mp3;*.m4a;*.ogg;*.flac;*.aac|WAV files (*.wav)|*.wav|All files (*.*)|*.*")
                else:
                    wildcard = _("WAV files (*.wav)|*.wav|All files (*.*)|*.*")
                dlg = _wx.FileDialog(gui.mainFrame, _("Choose an audio file to convert to MIDI"),
                                     wildcard=wildcard, style=_wx.FD_OPEN | _wx.FD_FILE_MUST_EXIST)
                if dlg.ShowModal() != _wx.ID_OK:
                    dlg.Destroy(); return
                in_path = dlg.GetPath()
                dlg.Destroy()

                # sensitivity chooser (seeded from the saved setting; the chosen
                # value is remembered for next time)
                sens = self._ask_sensitivity()
                if sens is None:
                    return
                try:
                    config.conf[CONFIG_SECTION]["transcribeSensitivity"] = int(round(sens * 100))
                except Exception:
                    pass

                import os
                base = os.path.splitext(os.path.basename(in_path))[0]
                sdlg = _wx.FileDialog(gui.mainFrame, _("Save the MIDI file as"),
                                      defaultFile=base + ".mid",
                                      wildcard=_("MIDI files (*.mid)|*.mid|All files (*.*)|*.*"),
                                      style=_wx.FD_SAVE | _wx.FD_OVERWRITE_PROMPT)
                if sdlg.ShowModal() != _wx.ID_OK:
                    sdlg.Destroy(); return
                out_path = sdlg.GetPath()
                sdlg.Destroy()
                if not out_path.lower().endswith(".mid"):
                    out_path += ".mid"

                is_compressed = os.path.splitext(in_path)[1].lower() != ".wav"
                maqam_mode = bool(_cfg("transcribeMaqamMode", True))
                detect_tempo = bool(_cfg("transcribeDetectTempo", True))
                min_ms = int(_cfg("transcribeMinMs", 70))

                def worker(report, should_cancel):
                    report(0.0, _("Reading the audio..."))
                    score, info = TRANSCRIBE.transcribe_file(
                        in_path, a4=self._a4(), maqam_mode=maqam_mode, sensitivity=sens,
                        detect_tempo=detect_tempo, min_ms=min_ms,
                        progress=lambda f: report(f, _("Finding notes... {p}%").format(p=int(f * 100))),
                        should_cancel=should_cancel)
                    if should_cancel():
                        return info   # cancelled: leave no half-made file behind
                    report(0.98, _("Writing the MIDI file..."))
                    data = MIDIFILE.write_midi(score)
                    with open(out_path, "wb") as f:
                        f.write(data)
                    return info

                def troubleshoot():
                    return self._conversion_troubleshoot(is_compressed)

                def on_done(result, error, cancelled):
                    self._dialog_open = False
                    if cancelled:
                        self._msg(_("Conversion cancelled."))
                    elif error is not None:
                        self._report_conversion_error(error, is_compressed)
                    else:
                        n = result.get("notes", 0) if result else 0
                        self._msg(_("Done. {n} notes written to the MIDI file.").format(n=n))

                self._run_conversion(_("Converting audio to MIDI"),
                                     _("Starting..."), worker, on_done, troubleshoot)
            finally:
                # if we returned before starting the progress dialog, release now;
                # otherwise on_done releases it.
                if not getattr(self, "_conversion_running", False):
                    self._dialog_open = False

        try:
            _wx.CallAfter(do_it)
        except Exception:
            do_it()

    def _midi_to_audio_dialog(self):
        """Ask for a MIDI file and an output audio path, then render with a
        progress dialog (cancellable), using the SoundFont engine (if active) or
        the built-in sound. Keyboard suppressed for the whole flow."""
        import wx as _wx

        def do_it():
            self._dialog_open = True
            try:
                dlg = _wx.FileDialog(gui.mainFrame, _("Choose a MIDI file to convert to audio"),
                                     wildcard=_("MIDI files (*.mid)|*.mid;*.midi|All files (*.*)|*.*"),
                                     style=_wx.FD_OPEN | _wx.FD_FILE_MUST_EXIST)
                if dlg.ShowModal() != _wx.ID_OK:
                    dlg.Destroy(); return
                in_path = dlg.GetPath()
                dlg.Destroy()
                import os
                base = os.path.splitext(os.path.basename(in_path))[0]
                has_ff = bool(AUDIODSP and AUDIODSP.have_ffmpeg())
                if has_ff:
                    wildcard = _("WAV audio (*.wav)|*.wav|MP3 audio (*.mp3)|*.mp3|M4A audio (*.m4a)|*.m4a|OGG audio (*.ogg)|*.ogg")
                    default = base + ".mp3"
                else:
                    wildcard = _("WAV audio (*.wav)|*.wav")
                    default = base + ".wav"
                sdlg = _wx.FileDialog(gui.mainFrame, _("Save the audio as"),
                                      defaultFile=default, wildcard=wildcard,
                                      style=_wx.FD_SAVE | _wx.FD_OVERWRITE_PROMPT)
                if sdlg.ShowModal() != _wx.ID_OK:
                    sdlg.Destroy(); return
                out_path = sdlg.GetPath()
                sdlg.Destroy()

                backend = "builtin"
                sf_engine = None
                if _cfg("engineMode", "builtin") == "soundfont":
                    if self._ensure_sf_engine():
                        backend = "soundfont"
                        sf_engine = self.sf_engine

                out_is_compressed = os.path.splitext(out_path)[1].lower() != ".wav"
                which = _("SoundFont") if backend == "soundfont" else _("built-in")

                def worker(report, should_cancel):
                    report(0.0, _("Reading the MIDI file..."))
                    score = MIDIFILE.read_midi(in_path)
                    try:
                        score.validate_and_repair()
                    except Exception:
                        pass
                    report(0.05, _("Rendering with the {which} sound...").format(which=which))
                    bitrate = "%dk" % int(_cfg("audioBitrate", 192))
                    tail = int(_cfg("renderTailMs", 1000)) / 1000.0
                    width = bool(_cfg("stereoWidth", True))
                    written, info = RENDERAUDIO.render_score(
                        score, out_path, backend=backend, sf_engine=sf_engine,
                        a4=self._a4(), bitrate=bitrate, tail_seconds=tail,
                        stereo_width=width,
                        progress=lambda f: report(f, _("Rendering... {p}%").format(p=int(f * 100))),
                        should_cancel=should_cancel)
                    return info

                def troubleshoot():
                    return self._conversion_troubleshoot(out_is_compressed)

                def on_done(result, error, cancelled):
                    self._dialog_open = False
                    if cancelled:
                        self._msg(_("Conversion cancelled."))
                    elif error is not None:
                        self._report_conversion_error(error, out_is_compressed)
                    else:
                        self._msg(_("Done. Audio saved ({n} notes, {s:.0f} seconds).").format(
                            n=result.get("notes", 0) if result else 0,
                            s=result.get("duration_seconds", 0) if result else 0))

                self._run_conversion(_("Converting MIDI to audio"),
                                     _("Starting..."), worker, on_done, troubleshoot)
            finally:
                if not getattr(self, "_conversion_running", False):
                    self._dialog_open = False

        try:
            _wx.CallAfter(do_it)
        except Exception:
            do_it()

    def _ask_sensitivity(self):
        """Show a small accessible dialog with a sensitivity slider. Returns a
        0..1 float, or None if cancelled."""
        import wx as _wx
        try:
            dlg = _wx.Dialog(gui.mainFrame, title=_("Transcription sensitivity"))
            panel = _wx.Panel(dlg)
            sizer = _wx.BoxSizer(_wx.VERTICAL)
            lbl = _wx.StaticText(panel, label=_(
                "Sensitivity: higher catches more (quieter, subtler) notes but may "
                "add spurious ones; lower keeps only the clear, strong notes."))
            sizer.Add(lbl, 0, _wx.ALL, 12)
            # slider 0..100, seeded from the saved sensitivity setting
            start_val = int(_cfg("transcribeSensitivity", 50))
            slider = _wx.Slider(panel, value=start_val, minValue=0, maxValue=100,
                                style=_wx.SL_HORIZONTAL | _wx.SL_LABELS)
            slider.SetName(_("Sensitivity"))
            sizer.Add(slider, 0, _wx.ALL | _wx.EXPAND, 12)
            btns = dlg.CreateButtonSizer(_wx.OK | _wx.CANCEL)
            if btns is not None:
                sizer.Add(btns, 0, _wx.ALL | _wx.EXPAND, 8)
            panel.SetSizer(sizer)
            sizer.Fit(dlg)
            try:
                slider.SetFocus()
            except Exception:
                pass
            result = dlg.ShowModal()
            val = slider.GetValue()
            dlg.Destroy()
            if result != _wx.ID_OK:
                return None
            return max(0.0, min(1.0, val / 100.0))
        except Exception:
            return 0.5  # safe default if the slider dialog fails

    def _run_conversion(self, title, status, worker, on_done, troubleshoot):
        """Run a conversion worker with the progress dialog. Sets a running flag
        so the outer flow knows the dialog took over keyboard suppression."""
        self._conversion_running = True

        def wrapped_done(result, error, cancelled):
            self._conversion_running = False
            try:
                on_done(result, error, cancelled)
            except Exception:
                pass
        try:
            import convprogress as _cp
            prog = _cp.ConversionProgress(gui.mainFrame, title, status)
            prog.run(worker, wrapped_done, troubleshoot=troubleshoot)
        except Exception:
            # fallback: run without a progress dialog
            self._conversion_running = False
            import threading

            def bg():
                try:
                    res = worker(lambda *a, **k: None, lambda: False)
                    import wx as _wx
                    _wx.CallAfter(wrapped_done, res, None, False)
                except Exception as e:
                    import wx as _wx
                    _wx.CallAfter(wrapped_done, None, e, False)
            threading.Thread(target=bg, daemon=True).start()

    def _conversion_troubleshoot(self, involves_compressed):
        """A plain-language hint shown when a conversion seems stuck at 0%."""
        if involves_compressed and not (AUDIODSP and AUDIODSP.have_ffmpeg()):
            return _("This is taking a while. It looks like FFmpeg isn't installed, "
                     "which is needed for MP3 and other compressed formats. Try "
                     "using a WAV file instead, or install FFmpeg.")
        return _("This is taking a while. A long or high-quality file can take some "
                 "time; you can keep waiting or press Cancel.")

    def _report_conversion_error(self, error, involves_compressed):
        """Turn an exception into a helpful message, calling out the FFmpeg case."""
        msg = str(error)
        low = msg.lower()
        if "ffmpeg" in low or (involves_compressed and "codec" in low):
            self._msg(_("Couldn't handle that format because FFmpeg wasn't found. "
                         "Use a WAV file, or install FFmpeg to enable MP3 and other "
                         "formats."))
        else:
            self._msg(_("The conversion failed: {err}").format(err=REASONS.reason(msg[:200])))

    # ---------- multi-track overdub (layering) ----------

    @staticmethod
    def _a4():
        """The concert pitch in use, in Hz."""
        try:
            return float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            return 440.0

    def _ensure_session(self):
        if SESSION is None or SCORE is None:
            return False
        if self._session is None:
            try:
                a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
            except Exception:
                a4 = 440.0
            self._session = SESSION.Session(tempo_bpm=float(self.bpm), a4=a4)
        # create the mixing console and automation alongside the session
        if MIXING is not None and self._session_mixer is None:
            self._session_mixer = MIXING.MixerModel()
        if AUTOMATION is not None and self._session_automation is None:
            self._session_automation = AUTOMATION.AutomationData()
        return True

    def _sync_mixer_strips(self):
        """Make sure the mixing console has one channel strip per recorded layer."""
        if self._session_mixer is None or self._session is None:
            return
        try:
            self._session_mixer.ensure_strips_for_score(self._session.score)
        except Exception:
            pass

    def _selected_strip(self):
        """The channel strip for the layer currently selected for mixing, or
        None if there are no layers yet."""
        if self._session_mixer is None or self._session is None:
            return None
        self._sync_mixer_strips()
        strips = self._session_mixer.strips
        if not strips:
            return None
        if self._mix_sel < 0:
            self._mix_sel = 0
        if self._mix_sel >= len(strips):
            self._mix_sel = len(strips) - 1
        return strips[self._mix_sel]

    @script(description=_("Layering: start or finish recording a layer (overdub over existing layers)"))
    def script_toggleLayer(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._toggle_layer()

    def _toggle_layer(self):
        if not self._ensure_session():
            self._msg(_("Layering isn't available in this copy of the add-on."))
            return
        sess = self._session
        # pressed again while counting in: the player changed their mind
        if self._count_in is not None:
            self._count_in.set()
            self._count_in = None
            # Translators: the count-in before recording a layer was called off
            self._msg(_("Layer cancelled."))
            return
        # if we're currently capturing, finish and commit the layer
        if sess.state in (SESSION.RECORDING, SESSION.OVERDUBBING):
            self._stop_session_playback()
            idx = sess.stop()
            if idx is not None:
                sess.score.tracks[idx].sound = self._layer_sound
                if self._layer_is_drums:
                    track = sess.score.tracks[idx]
                    track.is_percussion, track.channel = True, 9
                self._msg(_("Layer {num} saved. {total} layers in all.").format(
                    num=idx + 1, total=sess.layer_count()))
            else:
                self._msg(_("Layer discarded (nothing was played)."))
            return
        # otherwise start a new layer
        if not sess.tempo_locked:
            sess.set_tempo(float(self.bpm))
        if getattr(self, "layer_count_in", True):
            # play a 4-click count-in at the session tempo, then begin. Running
            # on a thread keeps NVDA responsive; capture starts when it ends.
            self._msg(_("Counting in."))
            stop = self._count_in = threading.Event()
            threading.Thread(target=self._layer_count_in_then_start,
                             args=(stop, float(sess.tempo_bpm)), daemon=True).start()
        else:
            self._begin_layer()

    def _layer_count_in_then_start(self, stop, bpm):
        """Play four metronome beats, then start recording the layer in time."""
        beat = 60.0 / max(20.0, bpm)
        due = _time_now()
        for i in range(4):
            accent = (i == 0)
            try:
                if getattr(self, "_sf_active", False) and self.sf_engine is not None:
                    self.sf_engine.play_perc(1320.0 if accent else 990.0, 115,
                                             velocity=110 if accent else 80)
                else:
                    self.synth.play_tone(1320.0 if accent else 880.0,
                                         partials=[1], decay=0.06,
                                         amp=0.25 if accent else 0.18)
            except Exception:
                _log_failure("a count-in click failed")
            # wait for a moment, not for a length of time, or each beat comes a
            # little later than the last
            due += beat
            if stop.wait(max(0.0, due - _time_now())):
                return
        if self._count_in is stop:
            self._count_in = None
            self._begin_layer()

    def _begin_layer(self):
        sess = self._session
        if sess is None:
            return
        # Each layer remembers the instrument chosen when it was recorded, so a
        # multi-layer piece can mix instruments (layer 1 oud, layer 2 ney, ...).
        program = self._current_layer_program()
        inst_name = self._current_instrument_name()
        self._layer_is_drums = self._playing_drum_kit()
        self._layer_sound = self._sfz_path if self._sfz_active else ""
        if sess.layer_count() == 0:
            sess.start_first_layer(name=_("Layer 1"), program=program)
            self._msg(_("Recording the first layer with {inst}. Play, then press again to keep it.").format(inst=inst_name))
        else:
            # Start overdub capture, then start the backing layers, and align the
            # capture clock to the exact instant the backing actually begins, so
            # the new layer lines up with the ones underneath it with no drift.
            sess.start_overdub(program=program)
            self._start_session_playback(sync_session_clock=True)
            self._msg(_("Overdubbing layer {num} with {inst}. The earlier layers are playing. Play along.").format(
                num=sess.layer_count() + 1, inst=inst_name))

    def _playing_drum_kit(self):
        if self._sfz_active:
            return self._sfz_is_kit
        return (self.instrument == getattr(SYNTH, "PERCUSSION_INDEX", None)
                and not getattr(self, "_vst_as_instrument", False))

    def _current_instrument_name(self):
        """The name of the instrument the keys play now."""
        if getattr(self, "_vst_as_instrument", False) and getattr(self, "_vst_loaded_name", ""):
            return self._vst_loaded_name
        if self._sfz_active and self._sfz_name:
            return self._sfz_name
        if (getattr(self, "_sf_active", False) and SF_ENGINE is not None
                and not self._playing_drum_kit()):
            return NAMES.say(SF_ENGINE.GM_NAMES[int(self.sf_program) % 128])
        return NAMES.say(SYNTH.INSTRUMENTS[self.instrument]["n"])

    def _current_layer_program(self):
        """The General MIDI program stored with a layer recorded right now. For a
        built-in instrument, also remember which one it was, so the layer comes
        back with exactly that sound."""
        if getattr(self, "_sf_active", False):
            return int(self.sf_program)
        program = _builtin_to_gm(int(self.instrument))
        self._layer_voices[program] = int(self.instrument)
        return program

    def _start_session_playback(self, sync_session_clock=False):
        """Play the session's existing layers through the active engine.

        When sync_session_clock is set, the session's capture clock is realigned
        to the exact instant this backing playback begins sounding, so the new
        overdub layer lines up with the layers underneath it with no drift."""
        if self._session is None:
            return
        # Overdubbing plays the backing once: a loop would restart the count.
        self._play_loaded_score(
            self._session.score,
            on_started=self._session.set_clock_start if sync_session_clock else None,
            may_loop=not sync_session_clock)

    @script(description=_("Layering: play back all recorded layers together"))
    def script_playLayers(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if not self._ensure_session() or self._session.layer_count() == 0:
            self._msg(_("No layers recorded yet."))
            return
        if self._session.state != SESSION.IDLE:
            self._msg(_("Finish the current layer first."))
            return
        self._start_session_playback()
        self._msg(_("Playing {n} layers.").format(n=self._session.layer_count()))

    @script(description=_("Layering: remove the last recorded layer"))
    def script_undoLayer(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if not self._ensure_session() or self._session.layer_count() == 0:
            self._msg(_("No layers to remove."))
            return
        if self._session.state != SESSION.IDLE:
            self._msg(_("Finish the current layer first."))
            return
        self._session.remove_last_layer()
        self._forget_mixer_strips(self._session.layer_count())
        self._msg(_("Last layer removed. {n} remaining.").format(
            n=self._session.layer_count()))

    @script(description=_("Layering: export all layers as a multi-track MIDI file"))
    def script_exportLayers(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if not self._ensure_session() or self._session.layer_count() == 0:
            self._msg(_("No layers to export."))
            return
        self._export_score_midi(self._session.score, "maqam_layers.mid")

    @script(description=_("Layering: clear all recorded layers and start over"))
    def script_clearLayers(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if not self._ensure_session() or self._session.layer_count() == 0:
            self._msg(_("There are no layers to clear."))
            return
        self._stop_session_playback()
        self._session.clear()
        self._forget_mixer_strips(0)
        self._msg(_("All layers cleared."))

    def _forget_mixer_strips(self, count):
        """Drop the mixer settings and fades of layers from number count on, so a
        new layer does not start out muted, panned or faded like the one it
        replaces."""
        if self._session_mixer is not None:
            self._session_mixer.strips = [
                x for x in self._session_mixer.strips if x.track_index < count]
        if self._session_automation is not None:
            self._session_automation.lanes = [
                x for x in self._session_automation.lanes
                if x.target.get("track", 0) < count]
        self._mix_sel = max(0, min(self._mix_sel, count - 1))

    # ---------- mixer: per-layer volume, pan, mute, solo ----------

    def _have_layers_for_mix(self):
        if not self._ensure_session() or self._session.layer_count() == 0:
            self._msg(_("Record some layers first (NVDA+Alt+L), then you can mix them."))
            return False
        if self._session_mixer is None:
            self._msg(_("The mixer isn't available in this copy of the add-on."))
            return False
        return True

    @script(description=_("Mixer: select the next layer to mix"))
    def script_mixSelectNext(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        self._sync_mixer_strips()
        self._mix_sel = (self._mix_sel + 1) % len(self._session_mixer.strips)
        self._announce_mix_selection()

    @script(description=_("Mixer: select the previous layer to mix"))
    def script_mixSelectPrev(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        self._sync_mixer_strips()
        n = len(self._session_mixer.strips)
        self._mix_sel = (self._mix_sel - 1) % n
        self._announce_mix_selection()

    def _announce_mix_selection(self):
        s = self._selected_strip()
        if s is None:
            return
        # report the layer number, its volume in dB and pan
        pan = s.pan
        if abs(pan) < 0.05:
            pan_txt = _("centre")
        elif pan < 0:
            pan_txt = _("left {pct}%").format(pct=int(round(abs(pan) * 100)))
        else:
            pan_txt = _("right {pct}%").format(pct=int(round(pan * 100)))
        flags = []
        if s.mute:
            flags.append(_("muted"))
        if s.solo:
            flags.append(_("solo"))
        extra = (", " + ", ".join(flags)) if flags else ""
        self._msg(_("Layer {num}: volume {db} dB, pan {pan}{extra}").format(
            num=self._mix_sel + 1, db=round(s.gain_db, 1), pan=pan_txt, extra=extra))

    @script(description=_("Mixer: turn the selected layer up"))
    def script_mixVolumeUp(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.gain_db = min(12.0, s.gain_db + 1.5)
        self._msg(_("Layer {num} volume {db} dB").format(num=self._mix_sel + 1, db=round(s.gain_db, 1)))

    @script(description=_("Mixer: turn the selected layer down"))
    def script_mixVolumeDown(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.gain_db = max(-48.0, s.gain_db - 1.5)
        self._msg(_("Layer {num} volume {db} dB").format(num=self._mix_sel + 1, db=round(s.gain_db, 1)))

    @script(description=_("Mixer: pan the selected layer left"))
    def script_mixPanLeft(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.pan = max(-1.0, s.pan - 0.2)
        self._announce_pan(s)

    @script(description=_("Mixer: pan the selected layer right"))
    def script_mixPanRight(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.pan = min(1.0, s.pan + 0.2)
        self._announce_pan(s)

    def _announce_pan(self, s):
        if abs(s.pan) < 0.05:
            self._msg(_("Layer {num} pan centre").format(num=self._mix_sel + 1))
        elif s.pan < 0:
            self._msg(_("Layer {num} pan left {pct}%").format(num=self._mix_sel + 1, pct=int(round(abs(s.pan) * 100))))
        else:
            self._msg(_("Layer {num} pan right {pct}%").format(num=self._mix_sel + 1, pct=int(round(s.pan * 100))))

    @script(description=_("Mixer: mute or unmute the selected layer"))
    def script_mixToggleMute(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.mute = not s.mute
        self._msg(_("Layer {num} {state}").format(
            num=self._mix_sel + 1, state=_("muted") if s.mute else _("unmuted")))

    @script(description=_("Mixer: solo or unsolo the selected layer"))
    def script_mixToggleSolo(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.solo = not s.solo
        self._msg(_("Layer {num} {state}").format(
            num=self._mix_sel + 1, state=_("solo on") if s.solo else _("solo off")))

    @script(description=_("Mixer: play all layers through the mix (volumes, mutes and solos applied)"))
    def script_mixPlay(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        if self._session.state != SESSION.IDLE:
            self._msg(_("Finish the current layer first."))
            return
        self._sync_mixer_strips()
        # render the mix into a Score whose velocities carry the fader/mute/solo
        try:
            mixed = self._mix_score(self._session.score)
        except Exception:
            _log_failure("could not build the mix")
            self._msg(_("Could not build the mix."))
            return
        if not mixed.tracks or not mixed.all_notes():
            self._msg(_("The mix is silent — check your mutes and solos."))
            return
        self._play_loaded_score(mixed)
        self._msg(_("Playing the mix: {n} layers.").format(n=len(mixed.tracks)))

    def _mix_score(self, score):
        """A copy of score with the mixer and fades worked in. Tracks that end up
        silent are left out."""
        mixed = MIXING.apply_to_score(score, self._session_mixer,
                                      automation=self._session_automation,
                                      score_module=SCORE)
        # say again which parts are drums, or they are played as piano notes
        audible = self._session_mixer.snapshot()["tracks"]
        kept = [t for i, t in enumerate(score.tracks) if i in audible]
        for new, old in zip(mixed.tracks, kept):
            new.channel, new.is_percussion = old.channel, old.is_percussion
            new.sound = old.sound
        return mixed

    @script(description=_("Mixer: reset the selected layer to default volume and pan"))
    def script_mixReset(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        s = self._selected_strip()
        if s is None:
            return
        s.gain_db = 0.0
        s.pan = 0.0
        s.mute = False
        s.solo = False
        self._msg(_("Layer {num} reset to 0 dB, centre.").format(num=self._mix_sel + 1))

    # ---------- automation: volume fades on the selected layer ----------

    def _layer_length_seconds(self):
        """How long the layering session is, in seconds — the span a fade is
        drawn across."""
        try:
            return self._session.score.ticks_to_seconds(self._session.score.length_ticks())
        except Exception:
            return 0.0

    def _volume_lane_for_selected(self, create=True):
        """The automation volume lane for the selected layer, creating it if
        needed."""
        if self._session_automation is None or AUTOMATION is None:
            return None
        ti = self._mix_sel
        lane = self._session_automation.lane_for("volume", track=ti)
        if lane is None and create:
            lane = self._session_automation.add_lane({"what": "volume", "track": ti}, default=1.0)
        return lane

    @script(description=_("Automation: fade the selected layer in (silent to full over its length)"))
    def script_autoFadeIn(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        lane = self._volume_lane_for_selected()
        if lane is None:
            self._msg(_("Automation isn't available in this copy of the add-on."))
            return
        dur = self._layer_length_seconds()
        lane.clear()
        lane.add(0.0, 0.0, AUTOMATION.EASE)
        lane.add(max(0.1, dur), 1.0)
        self._msg(_("Layer {num}: fade in over {secs} seconds.").format(
            num=self._mix_sel + 1, secs=int(round(dur))))

    @script(description=_("Automation: fade the selected layer out (full to silent over its length)"))
    def script_autoFadeOut(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        lane = self._volume_lane_for_selected()
        if lane is None:
            self._msg(_("Automation isn't available in this copy of the add-on."))
            return
        dur = self._layer_length_seconds()
        lane.clear()
        lane.add(0.0, 1.0)
        lane.add(max(0.1, dur), 0.0, AUTOMATION.EASE)
        self._msg(_("Layer {num}: fade out over {secs} seconds.").format(
            num=self._mix_sel + 1, secs=int(round(dur))))

    @script(description=_("Automation: clear the volume automation on the selected layer"))
    def script_autoClear(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        lane = self._volume_lane_for_selected(create=False)
        if lane is None or not lane.points:
            self._msg(_("Layer {num} has no automation.").format(num=self._mix_sel + 1))
            return
        lane.clear()
        self._msg(_("Layer {num} automation cleared.").format(num=self._mix_sel + 1))

    # ---------- arrangement: build a longer piece from your layers ----------

    @script(description=_("Arrangement: play your layers repeated several times as a longer piece"))
    def script_arrangePlay(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        if ARRANGEMENT is None:
            self._msg(_("Arrangement isn't available in this copy of the add-on."))
            return
        reps = self._arrange_reps
        try:
            flat = self._build_arrangement(reps)
        except Exception:
            _log_failure("could not build the arrangement")
            self._msg(_("Could not build the arrangement."))
            return
        if not flat.all_notes():
            self._msg(_("There is nothing to arrange yet."))
            return
        # apply the mixer/automation to the arranged piece too, so balance carries
        try:
            if self._session_mixer is not None:
                self._sync_mixer_strips()
                flat = self._mix_score(flat)
        except Exception:
            _log_failure("the arrangement plays without the mix")
        self._play_score_now(flat)
        self._msg(_("Playing your piece {reps} times through.").format(reps=reps))

    def _build_arrangement(self, reps):
        """The layers as one block, played reps times over, as a Score."""
        source = self._session.score
        arr = ARRANGEMENT.Arrangement(ticks_per_quarter=source.ticks_per_quarter)
        arr.tempo_bpm = source.tempos[0].bpm
        # Repeat whole beats, or the second time round comes in off the beat.
        beat = source.ticks_per_quarter
        block_len = max(beat, -(-source.length_ticks() // beat) * beat)
        for ti, tr in enumerate(source.tracks):
            clip = ARRANGEMENT.Clip(name="layer%d" % ti, length_ticks=block_len)
            for nt in tr.notes:
                clip.add_note(nt.copy())
            arr.add_clip(clip)
            first = arr.place(clip, 0, track_index=ti)
            if reps > 1:
                arr.repeat(first, reps - 1)
        flat = arr.flatten()
        # a clip holds only notes; give each track back its instrument
        for new, old in zip(flat.tracks, source.tracks):
            new.name, new.program, new.pan = old.name, old.program, old.pan
            new.channel, new.is_percussion = old.channel, old.is_percussion
            new.sound = old.sound
        return flat

    @script(description=_("Arrangement: more repeats"))
    def script_arrangeMore(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._arrange_reps = min(16, getattr(self, "_arrange_reps", 2) + 1)
        self._msg(_("Arrangement: {reps} repeats.").format(reps=self._arrange_reps))

    @script(description=_("Arrangement: fewer repeats"))
    def script_arrangeFewer(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._arrange_reps = max(1, getattr(self, "_arrange_reps", 2) - 1)
        self._msg(_("Arrangement: {reps} repeats.").format(reps=self._arrange_reps))

    @script(description=_("Arrangement: export your repeated piece as a MIDI file"))
    def script_arrangeExport(self, gesture):
        if not V3_FEATURES_ENABLED or not self._have_layers_for_mix():
            return
        if ARRANGEMENT is None or MIDIFILE is None:
            self._msg(_("Arrangement export isn't available in this copy of the add-on."))
            return
        try:
            flat = self._build_arrangement(self._arrange_reps)
        except Exception:
            _log_failure("could not build the arrangement")
            self._msg(_("Could not build the arrangement."))
            return
        self._export_score_midi(flat, "maqam_arrangement.mid")

    @script(description=_("Open and play a music file (MIDI, MusicXML or ABC)"))
    def script_playMidiFile(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._open_and_play_midi()

    def _open_and_play_midi(self):
        """Pick a supported file (MIDI, MusicXML or ABC) and load it. Whether it
        starts playing at once depends on the "play a file straight away"
        setting; either way the studio commands then act on the loaded file."""
        if PLAYER is None:
            self._msg(_("Playback isn't available in this copy of the add-on."))
            return

        def _pick_and_load():
            try:
                path = None
                if _HAVE_GUI and wx is not None:
                    dlg = wx.FileDialog(
                        gui.mainFrame, _("Open a music file (MIDI, MusicXML or ABC)"),
                        defaultDir=_recordings_dir(),
                        wildcard=_("All supported files|*.mid;*.midi;*.kar;*.xml;*.musicxml;*.mxl;*.abc|MIDI files (*.mid)|*.mid;*.midi;*.kar|MusicXML (*.xml; *.musicxml; *.mxl)|*.xml;*.musicxml;*.mxl|ABC notation (*.abc)|*.abc|All files (*.*)|*.*"),
                        style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
                    path = self._run_file_dialog(dlg)
                if not path:
                    return
                self._load_any_path(path, announce=True)
            except Exception:
                self._msg(_("Could not open or play that file."))

        try:
            wx.CallAfter(_pick_and_load)
        except Exception:
            _pick_and_load()

    def _load_midi_path(self, path, announce=True):
        """Backwards-compatible name: load any supported file (MIDI, MusicXML,
        ABC) from a path. Kept so existing callers keep working."""
        return self._load_any_path(path, announce=announce)

    # The file types the add-on can open, with the parser for each. A type-0
    # MIDI file packs many channels into one track; the MIDI reader splits them.
    def _read_score_from_path(self, path):
        """Read a Score from a file, choosing the parser by extension. Returns
        (score, kind) where kind is 'midi', 'musicxml' or 'abc', or (None, None)
        if the type isn't supported or the file can't be read."""
        import os
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".mid", ".midi", ".smf", ".kar"):
                if MIDIFILE is None:
                    return (None, None)
                return (MIDIFILE.read_midi(path), "midi")
            if ext in (".xml", ".musicxml", ".mxl"):
                if MUSICXML is None:
                    return (None, None)
                if ext == ".mxl":
                    # compressed MusicXML: a zip containing the .xml
                    import zipfile
                    with zipfile.ZipFile(path) as z:
                        name = None
                        for n in z.namelist():
                            if n.lower().endswith(".xml") and "META-INF" not in n:
                                name = n
                                break
                        if name is None:
                            return (None, None)
                        text = z.read(name).decode("utf-8", "ignore")
                    return (MUSICXML.read_musicxml(text), "musicxml")
                return (MUSICXML.read_musicxml(path), "musicxml")
            if ext in (".abc", ".txt"):
                if ABCNOTATION is None:
                    return (None, None)
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    text = f.read()
                return (ABCNOTATION.read_abc(text), "abc")
        except Exception:
            return (None, None)
        return (None, None)

    def _load_any_path(self, path, announce=True):
        """Load any supported notation/MIDI file into the player and the studio,
        honouring the auto-play setting. Returns True on success. The studio
        commands (analyse, transpose, retune, notation export, the editor) then
        all act on it, whatever format it came from."""
        import os
        score, kind = self._read_score_from_path(path)
        if score is None:
            self._msg(_("That file type isn't supported, or the file could not be read. Supported types are MIDI, MusicXML and ABC."))
            return False
        # make the imported file safe to play, edit and export
        try:
            score.validate_and_repair()
        except Exception:
            pass
        n = len(score.all_notes())
        if n == 0:
            self._msg(_("That file has no notes to play."))
            return False
        # stop anything currently playing first
        self._stop_session_playback()
        # Remember this file as the loaded score, so the studio commands all act
        # on it, and remember its kind so the dedicated-window command can pick
        # the right window.
        self._loaded_score = score
        self._loaded_score_name = os.path.basename(path)
        self._midi_file_path = path
        self._loaded_kind = kind
        summary = self._midi_summary(score)
        if getattr(self, "midi_auto_play", True):
            self._play_loaded_score(score, prefer_soundfont=getattr(self, 'soundfont_for_midi', True))
            if announce:
                self._msg(_("Playing {name}: {summary}. NVDA+Alt+S stops; studio commands work on this file (NVDA+Alt+U for your recording).").format(
                    name=os.path.basename(path), summary=summary))
        else:
            if announce:
                self._msg(_("Loaded {name}: {summary}. NVDA+Alt+Space plays; studio commands work on this file.").format(
                    name=os.path.basename(path), summary=summary))
        return True

    def _make_engine(self):
        """The engine to play a Score through: the SoundFont engine when active,
        otherwise a synth adapter."""
        if getattr(self, "_sf_active", False) and self.sf_engine is not None:
            return self.sf_engine
        return _BuiltinEngine(self.synth, self.instrument, self._layer_voices)

    def _stop_session_playback(self):
        """Stop any in-progress score/MIDI/layer/mix playback and silence its
        voices, so a new performance never overlaps an old one. Safe to call when
        nothing is playing. Also clears any loop so a stopped piece stays stopped."""
        player, self._session_player = self._session_player, None
        self._playing_score = None
        if player is None:
            return
        # a finishing player must neither loop nor tidy up after itself now
        player.on_finished = None
        try:
            player.stop()
        except Exception:
            _log_failure("the player did not stop")
        engine = getattr(player, "engine", None)
        engine = SOUNDLIB.base_engine(engine)
        if engine is self.sf_engine and engine is not None:
            try:
                engine.stop_all()
            except Exception:
                pass
        self._playback_over(engine)

    def _playback_over(self, engine):
        """Give the engine back to the live keyboard: its short, quick queue
        instead of the deep one files use, and the instrument the player chose
        instead of the last one the file used."""
        engine = SOUNDLIB.base_engine(engine)
        if engine is None:
            return
        try:
            if hasattr(engine, "set_file_mode"):
                engine.set_file_mode(False)
            if engine is self.sf_engine:
                engine.set_program(int(self.sf_program))
        except Exception:
            _log_failure("the engine was not handed back")

    def _score_is_multitimbral(self, score):
        """True if the score has more than one distinct instrument, or a drum
        track — i.e. it benefits from the multi-timbral player."""
        try:
            progs = set()
            perc = False
            for tr in score.tracks:
                progs.add(getattr(tr, "program", 0))
                if getattr(tr, "is_percussion", False) or getattr(tr, "channel", None) == 9:
                    perc = True
            return perc or len(progs) > 1
        except Exception:
            return False

    def _play_loaded_score(self, score, pan_map=None, prefer_soundfont=False,
                           on_started=None, may_loop=True):
        """Play any Score (a loaded MIDI, a mix, a transform result) through the
        best available player: multi-timbral when the engine can switch programs
        and the music is multi-instrument, otherwise the plain score player. When
        loop playback is on, the player restarts itself at the end. An optional
        pan_map (program -> pan) places instruments whose track has no pan of its
        own. on_started is called with the moment the music really begins.

        When prefer_soundfont is set (MIDI-file playback), the SoundFont engine is
        used so every part sounds with its exact original General MIDI instrument
        — like a normal MIDI player — rather than the built-in synth's closest
        approximation.

        Any playback already in progress is stopped first, so re-applying an
        effect (or pressing play again) never leaves two performances sounding at
        once over each other."""
        if PLAYER is None:
            return
        # stop and silence whatever is currently playing before starting anew
        self._stop_session_playback()
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            a4 = 440.0
        # For a MIDI file, honour its instruments exactly: load and use the
        # SoundFont engine, which holds all 128 GM programs and picks the precise
        # program per note. Only fall back to the synth if the soundfont can't
        # load (e.g. not on Windows).
        engine = None
        if prefer_soundfont and SF_ENGINE is not None:
            try:
                if self._ensure_sf_engine() and self.sf_engine is not None:
                    engine = self.sf_engine
            except Exception:
                engine = None
        if engine is None:
            engine = self._make_engine()
        # parts that have a sound of their own from a loaded set
        source = score
        score, engine = SOUNDLIB.LayerEngine.dress(score, engine, self._samplers,
                                                   self._copy_score)
        if isinstance(engine, SOUNDLIB.LayerEngine):
            self._ensure_sampler_output()
        # tell the SoundFont engine it is now streaming a file, so it uses its
        # deep, glitch-proof output queue (more latency, but file playback is
        # scheduled ahead so that latency is inaudible). Live keyboard play leaves
        # this off and enjoys the short, low-latency queue.
        try:
            if hasattr(engine, "set_file_mode"):
                engine.set_file_mode(True)
        except Exception:
            pass
        use_mt = (MIDIPLAYER is not None and hasattr(engine, "set_program")
                  and self._score_is_multitimbral(score))
        if use_mt:
            player = MIDIPLAYER.MultiTimbralPlayer(engine, a4=a4)
            if pan_map:
                player.set_pan_map(pan_map)
        else:
            player = PLAYER.ScorePlayer(engine, a4=a4)

        def _finished():
            # Runs on the player's thread when the end is reached, not on a stop.
            # The loop setting is read here, so it can change while playing.
            if self._session_player is not player:
                return
            if may_loop and self._loop_playback:
                player.play(score)
            else:
                self._playing_score = None
                self._playback_over(engine)
        player.on_finished = _finished
        if on_started is not None:
            player.on_started = on_started
        self._playing_score = source
        self._session_player = player
        try:
            player.play(score)
        except Exception:
            _log_failure("playback did not start")
            self._stop_session_playback()

    @script(description=_("MIDI player: turn looping on or off (repeat the file or piece when it ends)"))
    def script_toggleLoop(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._loop_playback = not self._loop_playback
        self._msg(_("Looping on.") if self._loop_playback else _("Looping off."))

    @script(description=_("MIDI player: toggle playing MIDI files through the SoundFont engine (like a normal media player)"))
    def script_toggleSoundfontForMidi(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self.soundfont_for_midi = not getattr(self, "soundfont_for_midi", True)
        try:
            if config is not None:
                config.conf[CONFIG_SECTION]["soundfontForMidi"] = self.soundfont_for_midi
        except Exception:
            pass
        if self.soundfont_for_midi:
            self._msg(_("MIDI files will play through the SoundFont engine, like a media player."))
        else:
            self._msg(_("MIDI files will play through your selected engine."))

    def _midi_summary(self, score):
        """A short spoken summary of a score: note count, track count, and a
        rough length in seconds."""
        try:
            n = len(score.all_notes())
            tracks = len(score.tracks)
            secs = score.ticks_to_seconds(score.length_ticks())
            if tracks > 1:
                return _("{n} notes, {tracks} tracks, about {secs} seconds").format(
                    n=n, tracks=tracks, secs=int(round(secs)))
            return _("{n} notes, about {secs} seconds").format(n=n, secs=int(round(secs)))
        except Exception:
            return _("{n} notes").format(n=len(score.all_notes()))

    def _export_recording_midi(self):
        """Save the current recording as a Standard MIDI File, using the v3 score
        model. A first real use of the MIDI foundation: what you play can leave
        the add-on as a .mid you can open in any music software."""
        if SCORE is None or MIDIFILE is None:
            self._msg(_("MIDI export isn't available in this copy of the add-on."))
            return
        if self._loaded_score is None and not self.recorded:
            self._msg(_("Nothing to export"))
            return
        # like every studio command: the loaded file if there is one
        score = self._current_recording_score()
        if score is None:
            return
        self._export_score_midi(score, "maqam_recording.mid")

    def _export_score_midi(self, score, default_name):
        """Shared helper: ask for a path and write a Score to a MIDI file. Used
        by both single-recording export and multi-track layers export."""
        if SCORE is None or MIDIFILE is None:
            self._msg(_("MIDI export isn't available in this copy of the add-on."))
            return

        def _ask_and_write():
            try:
                import os
                folder = _recordings_dir()
                path = None
                if _HAVE_GUI and wx is not None:
                    dlg = wx.FileDialog(
                        gui.mainFrame, _("Save MIDI file"),
                        defaultDir=folder, defaultFile=default_name,
                        wildcard=_("MIDI files (*.mid)|*.mid"),
                        style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
                    path = self._run_file_dialog(dlg)
                else:
                    path = os.path.join(folder, default_name)
                if not path:
                    return
                if not path.lower().endswith(".mid"):
                    path += ".mid"
                MIDIFILE.write_midi(score, path)
                self._msg(_("Exported to {name}").format(name=os.path.basename(path)))
            except Exception:
                self._msg(_("Could not save the MIDI file"))

        try:
            wx.CallAfter(_ask_and_write)
        except Exception:
            _ask_and_write()

    # ---------- 3.0 studio: a recording as a Score ----------

    def _current_recording_score(self, gm_program=None):
        """Return the Score the studio commands should act on.

        If a MIDI file (or other Score) has been loaded, that is used — so any
        MIDI file can be analysed, transposed, retuned, re-exported and converted
        to notation, not just what you played live. Otherwise the live recording
        buffer is turned into a Score. Returns None (with a spoken note) when
        there is nothing to work with. A fresh copy is returned each time so the
        transforms, which edit in place, never corrupt the stored original."""
        if SCORE is None:
            self._msg(_("This studio feature isn't available in this copy of the add-on."))
            return None
        # prefer a loaded file
        if self._loaded_score is not None:
            return self._copy_score(self._loaded_score)
        # else fall back to the live recording
        if not self.recorded:
            self._msg(_("Record something first (NVDA+Control+E) or open a MIDI file (NVDA+Alt+O), then try again."))
            return None
        if self.recording:
            self.recording = False
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            a4 = 440.0
        try:
            return self._recording_to_score(gm_program, a4)
        except Exception:
            _log_failure("could not turn the recording into a score")
            self._msg(_("Could not prepare the recording."))
            return None

    def _recording_to_score(self, gm_program, a4):
        """The recording as a Score: one track per instrument played, and a drum
        track for hits on the Percussion Kit."""
        score = SCORE.Score()
        score.set_tempo(float(self.bpm))
        parts, drums = {}, []
        for event in sorted(self.recorded, key=lambda e: e[0]):
            if isinstance(event[2], (tuple, list)):
                # a drum's key number travels as a pitch
                drums.append((event[0], event[1], a4 * 2 ** ((event[2][1] - 69) / 12.0)))
            else:
                parts.setdefault(event[1], []).append(event)
        for inst, events in list(parts.items()) + ([(None, drums)] if drums else []):
            if inst is None:
                program = 0
            elif gm_program is not None:
                program = gm_program
            elif getattr(self, "_sf_active", False):
                program = int(self.sf_program)
            else:
                program = _builtin_to_gm(inst)
                self._layer_voices[program] = inst
            track = SCORE.recording_to_score(events, gm_program=program,
                                             tempo_bpm=float(self.bpm), a4=a4).tracks[0]
            score.add_track(track)
            if inst is None:
                track.name, track.is_percussion, track.channel = "Drums", True, 9
            else:
                track.channel = min(len(score.tracks) - 1, 8)
        return score

    def _copy_score(self, score):
        """A full copy of a Score for transforms to edit safely: every tempo, time
        signature, channel, pan and drum part comes along."""
        return copy.deepcopy(score)

    def _ask_save_path(self, default_name, wildcard, ext):
        """Ask the user where to save, returning a path (with the right extension)
        or None. Falls back to the recordings folder when there is no GUI."""
        import os
        folder = _recordings_dir()
        path = None
        if _HAVE_GUI and wx is not None:
            dlg = wx.FileDialog(gui.mainFrame, _("Save file"),
                                defaultDir=folder, defaultFile=default_name,
                                wildcard=wildcard,
                                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
            path = self._run_file_dialog(dlg)
        else:
            path = os.path.join(folder, default_name)
        if not path:
            return None
        if ext and not path.lower().endswith(ext):
            path += ext
        return path

    @script(description=_("Studio: switch the studio commands back to your live recording (forget the loaded MIDI file)"))
    def script_useRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if self._loaded_score is None:
            self._msg(_("Already using your recording."))
            return
        name = self._loaded_score_name or _("the file")
        self._loaded_score = None
        self._loaded_score_name = None
        self._msg(_("Studio commands now use your recording again (was using {name}).").format(name=name))

    @script(description=_("Studio: describe the loaded MIDI file (its tracks, instruments, tempo and length)"))
    def script_describeMidi(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if self._loaded_score is None:
            self._msg(_("No MIDI file is loaded. Open one with NVDA+Alt+O."))
            return
        if MIDIPLAYER is not None and hasattr(MIDIPLAYER, "describe_midi"):
            try:
                desc = MIDIPLAYER.describe_midi(self._loaded_score, NAMES.arabic())
                name = self._loaded_score_name or _("the file")
                self._msg(u"%s: %s" % (name, desc))
                return
            except Exception:
                pass
        # fallback to the short summary
        self._msg(self._midi_summary(self._loaded_score))

    @script(description=_("Studio: describe the musical statistics of the recording or loaded file (range, length, polyphony, microtones)"))
    def script_pieceStatistics(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            st = score.statistics()
        except Exception:
            self._msg(_("Could not analyse the piece."))
            return
        if st["notes"] == 0:
            self._msg(_("There are no notes."))
            return
        parts = []
        parts.append(_("{n} notes across {tracks} tracks, about {secs} seconds.").format(
            n=st["notes"], tracks=st["tracks"], secs=int(round(st["length_seconds"]))))
        if st["lowest"] and st["highest"]:
            parts.append(_("Range: {lo} to {hi}.").format(
                lo=NAMES.note(st["lowest"]), hi=NAMES.note(st["highest"])))
        parts.append(_("Average note about {b} beats.").format(b=round(st["avg_note_beats"], 1)))
        if st["polyphony_max"] > 1:
            parts.append(_("Up to {p} notes at once.").format(p=st["polyphony_max"]))
        if st["microtonal_notes"] > 0:
            parts.append(_("{m} notes use quarter tones.").format(m=st["microtonal_notes"]))
        self._msg(" ".join(parts))

    @script(description=_("Studio: describe each track of the loaded MIDI file (instrument, range, note count)"))
    def script_describeTracks(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if MIDTOOLS is None:
            self._msg(_("The MIDI tools aren't available in this copy of the add-on."))
            return
        if self._loaded_score is None:
            self._msg(_("No MIDI file is loaded. Open one with NVDA+Alt+O."))
            return
        try:
            self._msg(MIDTOOLS.describe_tracks(self._loaded_score, NAMES.arabic()))
        except Exception:
            self._msg(_("Could not describe the tracks."))

    @script(description=_("Studio: stop studio playback (layers, mix, MIDI file)"))
    def script_stopStudio(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        playing = self._session_player is not None and self._session_player.is_playing
        self._stop_session_playback()
        self._msg(_("Stopped.") if playing else _("Nothing is playing."))

    # ---------- dedicated MIDI player (its own play/stop/browse) ----------

    @script(description=_("MIDI player: play or stop the loaded MIDI file"))
    def script_midiPlayPause(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if self._loaded_score is None:
            self._msg(_("No MIDI file is loaded. Open one with NVDA+Alt+O."))
            return
        # if something is playing, stop it; otherwise start the loaded file
        if self._session_player is not None and getattr(self._session_player, "is_playing", False):
            self._stop_session_playback()
            self._msg(_("Stopped."))
        else:
            self._play_loaded_score(self._loaded_score, prefer_soundfont=getattr(self, 'soundfont_for_midi', True))
            self._msg(_("Playing {name}.").format(name=self._loaded_score_name or _("the file")))

    @script(description=_("MIDI player: open the next MIDI file in the same folder"))
    def script_midiNextFile(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._browse_midi_folder(1)

    @script(description=_("MIDI player: open the previous MIDI file in the same folder"))
    def script_midiPrevFile(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._browse_midi_folder(-1)

    def _browse_midi_folder(self, direction):
        """Step to the next/previous .mid file in the folder of the currently
        loaded MIDI file, load it, and (per the auto-play setting) play it. Lets
        the player move through a folder of MIDI files without the file dialog."""
        import os
        if self._midi_file_path is None:
            self._msg(_("Open a MIDI file first with NVDA+Alt+O."))
            return
        folder = os.path.dirname(self._midi_file_path)
        try:
            files = sorted((f for f in os.listdir(folder)
                            if os.path.splitext(f)[1].lower() in self._MUSIC_FILES),
                           key=lambda f: f.lower())
        except Exception:
            files = []
        if not files:
            self._msg(_("No MIDI files in this folder."))
            return
        cur = os.path.basename(self._midi_file_path)
        if cur in files:
            idx = files.index(cur) + direction
        else:   # moved or deleted since: start from the end we are walking from
            idx = 0 if direction > 0 else -1
        path = os.path.join(folder, files[idx % len(files)])
        if not self._load_midi_path(path, announce=True):
            # step onto it all the same, or this one bad file blocks the way
            self._midi_file_path = path

    # what the previous / next file keys stop at: all that _read_score_from_path
    # reads, apart from plain .txt files, which are rarely music
    _MUSIC_FILES = (".mid", ".midi", ".smf", ".kar", ".xml", ".musicxml", ".mxl", ".abc")

    @script(description=_("Studio: export the current recording as a MusicXML score (for notation software)"))
    def script_exportMusicXML(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if MUSICXML is None:
            self._msg(_("MusicXML export isn't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return

        def _do():
            try:
                path = self._ask_save_path("maqam_score.musicxml",
                                           _("MusicXML files (*.musicxml)|*.musicxml"),
                                           ".musicxml")
                if not path:
                    return
                MUSICXML.write_musicxml(score, path)
                import os
                self._msg(_("Exported to {name}").format(name=os.path.basename(path)))
            except Exception:
                self._msg(_("Could not save the MusicXML file."))
        try:
            wx.CallAfter(_do)
        except Exception:
            _do()

    @script(description=_("Studio: export the current recording as an ABC notation file"))
    def script_exportABC(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if ABCNOTATION is None:
            self._msg(_("ABC export isn't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return

        def _do():
            try:
                path = self._ask_save_path("maqam_tune.abc",
                                           _("ABC files (*.abc)|*.abc"), ".abc")
                if not path:
                    return
                ABCNOTATION.write_abc(score, path)
                import os
                self._msg(_("Exported to {name}").format(name=os.path.basename(path)))
            except Exception:
                self._msg(_("Could not save the ABC file."))
        try:
            wx.CallAfter(_do)
        except Exception:
            _do()

    @script(description=_("Studio: analyse the current recording and name the maqam it most resembles"))
    def script_analyzeMaqam(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if MAQAMANALYSIS is None:
            self._msg(_("Maqam analysis isn't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            report = MAQAMANALYSIS.format_report(score, NAMES.arabic())
        except Exception:
            report = None
        if report:
            self._msg(report)
        else:
            self._msg(_("Could not analyse the recording."))

    # ================= Maqam theory (the theory engine) =================

    def _current_maqam_dict(self):
        """The dict for the maqam currently selected on the keyboard."""
        try:
            return MAQ.MAQAMS[self.maqam]
        except Exception:
            return None

    @script(description=_("Theory: describe the current maqam — its family and its lower and upper ajnas"))
    def script_describeMaqam(self, gesture):
        if THEORY is None:
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        try:
            self._msg(THEORY.describe_maqam(m, NAMES.arabic()))
        except Exception:
            self._msg(_("Could not describe this maqam."))

    @script(description=_("Theory: name each interval of the current maqam's scale, step by step"))
    def script_describeIntervals(self, gesture):
        if THEORY is None:
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        try:
            self._msg(THEORY.describe_scale_intervals(m, NAMES.arabic()))
        except Exception:
            self._msg(_("Could not name the intervals."))

    @script(description=_("Theory: suggest maqams you can modulate to from the current one"))
    def script_suggestModulations(self, gesture):
        if THEORY is None:
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        try:
            targets = THEORY.modulation_targets(m["n"], limit=5, arabic=NAMES.arabic())
        except Exception:
            targets = []
        if not targets:
            self._msg(_("No modulation suggestions for this maqam."))
            return
        parts = [_("From {maqam} you might modulate to:").format(maqam=NAMES.say(m["n"]))]
        for t in targets:
            parts.append(_("{maqam} — {reason}.").format(
                maqam=NAMES.say(t["maqam"]), reason=t["reason"]))
        self._msg(" ".join(parts))

    @script(description=_("Theory: compare the current maqam with another, tone by tone"))
    def script_compareMaqam(self, gesture):
        if THEORY is None or not hasattr(THEORY, "compare_maqamat"):
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        cur = self._current_maqam_dict()
        if cur is None:
            return
        names = [mm["n"] for mm in MAQ.MAQAMS if mm["n"] != cur["n"]]
        if not names:
            return
        arabic = self._is_arabic_ui()

        def do_compare(other_name):
            try:
                text = THEORY.compare_maqamat(cur["n"], other_name, arabic=arabic)
            except Exception:
                text = ""
            if text:
                self._msg(text)
            else:
                self._msg(_("Could not compare those maqamat."))

        # offer a searchable picker so the user chooses what to compare with
        if _HAVE_GUI and wx is not None:
            items = ["%d. %s" % (i + 1, NAMES.say(nm)) for i, nm in enumerate(names)]
            title = _("Compare {maqam} with…").format(maqam=NAMES.say(cur["n"]))
            try:
                parent = gui.mainFrame
            except Exception:
                parent = None

            def _open():
                try:
                    dlg = MaqamInstrumentDialog(parent, title, items, 0, names)

                    def _on_done(idx):
                        if 0 <= idx < len(names):
                            do_compare(names[idx])
                    dlg.on_choose = _on_done
                    self._run_tracked_dialog(dlg)
                except Exception:
                    self._msg(_("Could not open the maqam list."))
            try:
                wx.CallAfter(_open)
            except Exception:
                _open()
        else:
            # no GUI: just compare with the next maqam in the list
            do_compare(names[0])

    # ---------- the studio window ----------

    # Translators: input help for the command that opens the studio
    @script(description=_("Opens the Maqamusic studio: a multitrack recorder and plug-in workstation"))
    def script_openStudio(self, gesture):
        self._with_studio(None)

    def _with_studio(self, fn):
        """Open the studio, or bring it forward, and hand its window to fn."""
        def _open(window):
            frame = window.open_studio(
                speak=self._msg, config_dir=os.path.join(_CONFIG_DIR, "maqamKeyboard"),
                play_state=None)
            if fn is not None:
                frame.when_begun(lambda: fn(frame))
        try:
            from .studio import window as studio_window
            wx.CallAfter(_open, studio_window)
        except Exception:
            _log_failure("the studio could not be loaded")
            # Translators: the studio window could not be opened
            self._msg(_("The studio is not available."))

    # ---------- studio: the effects rack ----------

    def _use_effects_preset(self, name):
        """Put a preset (or None for no effects) on the sound. Returns a sentence
        to add when the sound in use cannot take effects, else ""."""
        rack = None
        if name is not None:
            # a new rack each time: the audio thread may be inside the old one
            rack = FX.Rack(44100)
            rack.apply_preset(name)
        self._fx_rack = rack
        self._attach_sound_hooks()
        if (rack is not None and getattr(self, "_sf_active", False)
                and not getattr(self, "_rack_on_soundfont", True)):
            # Translators: added after an effects preset is chosen while FluidSynth
            # plays the SoundFont, because effects cannot reach its sound.
            return _("These effects do not reach SoundFont sounds while FluidSynth "
                     "plays them. They work with the built-in instruments.")
        return ""

    def _attach_sound_hooks(self):
        """Connect the effects rack and a loaded SFZ instrument to the engines in
        use now. Called again whenever a SoundFont engine is created."""
        rack = getattr(self, "_fx_rack", None)
        if rack is not None and not rack.has_any():
            rack = None
        try:
            self.synth.set_master_rack(rack)
        except Exception:
            pass
        eng = self.sf_engine
        self._rack_on_soundfont = False
        if eng is not None:
            try:
                self._rack_on_soundfont = bool(eng.set_master_rack(rack))
            except Exception:
                pass
        out = getattr(self, "_sfz_output", None)
        if out is not None:
            try:
                out.set_master_rack(rack)
            except Exception:
                pass
        if self._samplers_wanted and eng is not None and out is None:
            try:
                eng.set_external_render(self._samplers.render)
            except Exception:
                pass

    def describe_rack(self):
        """A spoken summary of the effect chain — what is on, and set how."""
        r = getattr(self, "_fx_rack", None)
        if r is None or not r.has_any():
            return _("No effects. Press NVDA+Alt+Shift+F to choose some.")
        bits = []
        for name in FX.EFFECT_ORDER + ["limiter"]:
            u = r.units.get(name)
            if u is None or not getattr(u, "enabled", False):
                continue
            label = NAMES.say(FX.EFFECT_NAMES.get(name, name))
            if name == "eq":
                # say the shape of the curve, not raw numbers
                shape = []
                for f, word in ((80.0, _("bass")), (1000.0, _("middle")),
                                (8000.0, _("treble"))):
                    d = u.response_db(f)
                    if d > 1.0:
                        shape.append(_("{band} up {n}").format(band=word, n=int(round(d))))
                    elif d < -1.0:
                        shape.append(_("{band} down {n}").format(band=word, n=int(round(-d))))
                bits.append("%s: %s" % (label, ", ".join(shape) if shape else _("flat")))
            elif name == "compressor":
                bits.append(_("{label}: {ratio} to 1 over {thr} dB").format(
                    label=label, ratio=int(round(u.ratio)),
                    thr=int(round(u.threshold_db))))
            elif name == "delay":
                bits.append(_("{label}: {ms} milliseconds").format(
                    label=label, ms=int(round(u.time_ms))))
            else:
                bits.append(label)
        return _("Effects: ") + "; ".join(bits) + "."

    @script(description=_("Studio: choose an effects preset for the sound"))
    def script_effectsRack(self, gesture):
        """Pick a rack preset from a list, or clear the effects entirely."""
        if FX is None:
            self._msg(_("The effects rack isn't available in this copy of the add-on."))
            return
        names = FX.preset_names()
        items = [_("No effects (dry)")] + [NAMES.say(n) for n in names] + [_("Describe the current effects")]
        if not (_HAVE_GUI and wx is not None):
            # no GUI: cycle through the presets from the keyboard instead
            idx = (getattr(self, "_fx_preset_index", -1) + 1) % (len(names) + 1)
            self._fx_preset_index = idx
            if idx == 0:
                self._use_effects_preset(None)
                self._msg(_("Effects off."))
            else:
                note = self._use_effects_preset(names[idx - 1])
                self._msg((NAMES.say(names[idx - 1]) + ". " + note).strip())
            return
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamInstrumentDialog(parent, _("Effects"), items, 0, [""] + names)

                def _done(i):
                    try:
                        if i == 0:
                            self._use_effects_preset(None)
                            self._msg(_("Effects off."))
                        elif i == len(items) - 1:
                            self._msg(self.describe_rack())
                        else:
                            note = self._use_effects_preset(names[i - 1])
                            self._msg((_("{name}. {chain}").format(
                                name=NAMES.say(names[i - 1]), chain=self.describe_rack())
                                + " " + note).strip())
                    except Exception:
                        pass
                dlg.on_choose = _done
                self._run_tracked_dialog(dlg)
            except Exception:
                self._msg(_("Could not open the effects list."))
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    # ---------- studio: native plug-ins (VST) ----------

    def _native(self):
        return getattr(self, "_native_bridge", None)

    def _native32(self):
        """The 32-bit VST helper. Created lazily the first time a 32-bit plug-in
        is loaded. Three ways to get a 32-bit interpreter, in order:

          1. NVDA itself is 32-bit (NVDA 2025.x): its OWN bundled interpreter is
             32-bit — reuse the normal launcher, nothing to install.
          2. A 32-bit embeddable Python bundled inside the add-on, in the
             "python32" folder. This is what makes 32-bit plug-ins work on
             64-bit NVDA 2026.1+ with NOTHING for the user to install — the
             interpreter is just files sitting in the add-on, like the DLLs.
          3. A 32-bit python.exe the user pointed us at, as a manual override.

        Returns the bridge, or None with self._native32_why set to a reason."""
        with self._native_lock:
            return self._start_native32()

    # one starter at a time: two would each launch a helper and lose one
    _native_lock = threading.Lock()

    # the plug-in instrument the keyboard can play: which helper holds it, its id
    # there, and whether the keys go to it now
    _vst_bridge = None
    _vst_loaded = None
    _vst_loaded_name = ""
    _vst_as_instrument = False
    _vst_last_wheel = None
    _fx_chain = ()

    def _start_native32(self):
        self._native32_why = ""
        br = getattr(self, "_native_bridge32", None)
        if br is not None and br.is_alive():
            return br
        if NATIVE is None:
            self._native32_why = _("Native support isn't available in this copy.")
            return None
        nvda_is_32 = (struct.calcsize("P") * 8) == 32
        override = None
        if not nvda_is_32:
            # 64-bit NVDA: we need a 32-bit interpreter from somewhere.
            override = self._find_bundled_python32() or _cfg("python32", "")
            if not override:
                self._native32_why = _(
                    "This plug-in is 32-bit. To use it on 64-bit NVDA, put a "
                    "32-bit embeddable Python in the add-on's python32 folder "
                    "(see its readme), or set a 32-bit python.exe under Set up "
                    "native libraries. Alternatively run Maqamusic on 32-bit "
                    "NVDA (2025.x).")
                return None
        # else NVDA is 32-bit: override stays None, normal launcher finds NVDA's
        # own 32-bit interpreter.
        br = NATIVE.NativeBridge(python_override=override, label="32-bit",
                                 on_exit=self._native_helper_died)
        extra = []
        p = _cfg("nativeDir", "")
        if p:
            extra.append(p)
        if not br.start(extra_dirs=extra):
            self._native32_why = br.last_error or _(
                "The 32-bit audio helper could not start.")
            return None
        self._native_bridge32 = br
        return br

    def _find_bundled_python32(self):
        """Look for a 32-bit embeddable Python shipped inside the add-on. Returns
        the path to its python.exe (pythonw.exe preferred, to avoid a console
        window), or "" if none is present. We do NOT verify bitness here — the
        folder is documented as the place for a 32-bit build, and a wrong build
        simply fails to load the 32-bit DLLs, which is reported normally."""
        here = os.path.dirname(os.path.abspath(__file__))
        base = os.path.join(here, "python32")
        if not os.path.isdir(base):
            return ""
        # accept either the files directly in python32/ or one level down
        # (some embeddable zips extract into a versioned subfolder)
        cands = []
        for name in ("pythonw.exe", "python.exe"):
            cands.append(os.path.join(base, name))
        try:
            for sub in os.listdir(base):
                d = os.path.join(base, sub)
                if os.path.isdir(d):
                    for name in ("pythonw.exe", "python.exe"):
                        cands.append(os.path.join(d, name))
        except Exception:
            pass
        for c in cands:
            try:
                if os.path.isfile(c):
                    return c
            except Exception:
                pass
        return ""

    def _start_native(self):
        """The helper for plug-ins of NVDA's own bitness, started if need be.
        Slow; for worker threads. Returns the bridge or None."""
        with self._native_lock:
            br = self._native()
            if br is None:
                br = NATIVE.NativeBridge(on_exit=self._native_helper_died)
                self._native_bridge = br
            if br.is_alive():
                return br
            p = _cfg("nativeDir", "")
            return br if br.start(extra_dirs=[p] if p else []) else None

    def _native_running(self):
        """The plug-in players that are up, Maqamusic's own engine first."""
        return [b for b in (getattr(self, "_engine_plugins", None), self._native(),
                            getattr(self, "_native_bridge32", None))
                if b is not None and b.is_alive()]

    def _bridge_for(self, path):
        """Pick the right helper for a plug-in by its bitness. Returns
        (bridge, why): bridge is None when it can't be served, with why set.
        Starts the helper if it is not running yet, so call it off the main
        thread."""
        if path.lower().rstrip("\\/").endswith((".vst3", ".clap")):
            return None, _("VST3 and CLAP plug-ins need Maqamusic's own audio "
                           "engine, and it is not available.")
        bits = NATIVE.dll_bitness(path)
        if bits == 0:
            return None, _("That file is not a plug-in for this kind of computer.")
        if bits == 32:
            b32 = self._native32()
            if b32 is None:
                return None, getattr(self, "_native32_why", "")
            return b32, ""
        if (struct.calcsize("P") * 8) == 32:
            # a 64-bit plug-in on 32-bit NVDA: a 32-bit process cannot load it
            return None, _(
                "This plug-in is 64-bit but NVDA is 32-bit, so it can't be loaded. "
                "Use a 64-bit plug-in, or run Maqamusic on 64-bit NVDA (2026.1+).")
        br = self._start_native()
        if br is None:
            return None, self._native().last_error or _("Native audio isn't running.")
        if br.status.get("bits") == 32:
            return None, _("This plug-in is 64-bit, and the Python found on this "
                           "computer is 32-bit, so it cannot load it.")
        return br, ""

    def _native_helper_died(self, bridge):
        """A helper stopped by itself, usually because a plug-in crashed. Runs on
        a background thread."""
        if bridge is None:
            return
        self._fx_chain = [f for f in getattr(self, "_fx_chain", [])
                          if f.get("bridge") is not bridge]
        if getattr(self, "_vst_bridge", None) is bridge:
            name = getattr(self, "_vst_loaded_name", "") or _("The plug-in")
            self._vst_forget()
            self._vst_crashed = getattr(self, "_vst_last", None)
            # Translators: spoken when a loaded plug-in crashed.
            text = _("{name} stopped working and was closed. The keyboard plays "
                     "the built-in sounds again.").format(name=name)
            if self._vst_crashed:
                # Translators: added when a crashed plug-in can be loaded again.
                text += " " + _("To load it again, press NVDA+Alt+Shift+V and choose Load it again.")
            self._msg(text)

    def _vst_forget(self):
        """No plug-in instrument is loaded any more: keys go to our own sounds."""
        self._vst_as_instrument = False
        self._vst_loaded = None
        self._vst_bridge = None
        self._vst_last_wheel = None
        self._fx_chain = []

    def _silence_plugins(self):
        """Stop every plug-in and SFZ note at once. Never waits."""
        br = getattr(self, "_vst_bridge", None)
        if br is not None and getattr(self, "_vst_loaded", None) is not None:
            try:
                br.all_notes_off(self._vst_loaded)
            except Exception:
                pass
        if self._sounds is not None:
            self._sounds.stop_preview()
        try:
            self._samplers.stop_all()
        except Exception:
            pass

    def _in_background(self, work, failed=None):
        """Run work() on its own thread. If it raises, speak `failed`."""
        def run():
            try:
                work()
            except Exception:
                if failed:
                    self._msg(failed)
        t = threading.Thread(target=run)
        t.daemon = True
        t.start()

    def _on_main(self, fn):
        if wx is not None:
            wx.CallAfter(fn)
        else:
            fn()

    def _choose(self, title, items, pick, failed=None):
        """Show a list and call pick(index) with the choice. Any thread."""
        def _open():
            try:
                d = MaqamInstrumentDialog(gui.mainFrame, title, items, 0)
                d.on_choose = pick
                self._run_tracked_dialog(d)
            except Exception:
                if failed:
                    self._msg(failed)
        self._on_main(_open)

    def _ask_text(self, prompt, title, value=""):
        """A one-line question. The answer, or None. Main thread only."""
        dlg = wx.TextEntryDialog(gui.mainFrame, prompt, title, value)
        self._dialog_open = True
        try:
            return dlg.GetValue() if dlg.ShowModal() == wx.ID_OK else None
        finally:
            self._dialog_open = False
            dlg.Destroy()

    def _ask_folder(self, message, start=""):
        """A folder, or None. Main thread only."""
        return self._run_file_dialog(
            wx.DirDialog(gui.mainFrame, message, defaultPath=start or ""))

    @script(description=_("Studio: VST plug-ins and native audio"))
    def script_nativePlugins(self, gesture):
        """Start native support, report it, scan for plug-ins, or load one.

        Native support is entirely optional. When it cannot start, the second
        press opens the setup menu, which says what is missing."""
        if NATIVE is None:
            self._msg(_("Native plug-in support isn't available in this copy of the add-on."))
            return
        running = self._native_running()
        if running:
            self._native_menu(running[0])
            return
        if getattr(self, "_native_booting", False):
            self._msg(_("Starting native audio support..."))
            return
        if getattr(self, "_native_tried", False):
            self._native_tried = False      # the press after this tries again
            self._native_setup_menu()
            return
        self._native_booting = True
        self._msg(_("Starting native audio support..."))

        def _boot():
            try:
                up = self._start_engine_plugins() or self._start_native()
                # NVDA brings no 64-bit Python, so often only this one can start
                if up is None:
                    up = self._native32()
                if up is None:
                    self._native_tried = True
                    self._msg(_("Native audio is not set up. {why} Press NVDA+Alt+Shift+V "
                                "again for setup instructions.").format(
                                    why=REASONS.reason(self._native().last_error or "")))
                else:
                    self._msg(self._native_description())
            finally:
                self._native_booting = False
        self._in_background(_boot)

    def _start_engine_plugins(self):
        """Maqamusic's own engine as a plug-in player, or None. Worker thread."""
        try:
            from . import enginelink
            if enginelink.engine_path() is None:
                return None
            link = enginelink.get_link()
            if not link.ready:
                done = threading.Event()
                link.ensure_started(lambda ok, message: done.set())
                done.wait(20.0)
            if not link.ready:
                return None
            eng = getattr(self, "_engine_plugins", None)
            if eng is None or eng.link is not link:
                eng = self._engine_plugins = NATIVE.EngineInstrument(link)
                link.add_listener(self._engine_event)
            return eng
        except Exception:
            return None

    def _engine_event(self, name, data):
        if name in ("engine.down", "engine.failed") or (
                name == "fx.crashed"
                and (data or {}).get("fx") == getattr(self, "_vst_loaded", None)):
            self._native_helper_died(getattr(self, "_engine_plugins", None))

    def _native_description(self):
        """What can be loaded right now, in a sentence or two."""
        parts = []
        bits = set()
        for b in self._native_running():
            if b.label == "engine":
                bits.add(64)
                # Translators: Maqamusic's own audio engine is running.
                parts.append(_("Maqamusic's audio engine is ready for VST3, CLAP and "
                               "VST2 plug-ins."))
            else:
                bits.add(b.status.get("bits"))
                parts.append(REASONS.reason(b.describe()))
        if bits == {32}:
            # Translators: added when only 32-bit plug-ins can be loaded.
            parts.append(_("Only 32-bit plug-ins can be loaded."))
        return " ".join(parts) or _("Native audio isn't running.")

    def _start_fluidsynth(self):
        """Bring up FluidSynth and hand it the current soundfont.

        Deliberately non-fatal in every direction: if the DLL isn't there, or the
        audio device won't open, we say so plainly and everything carries on with
        the add-on's own engine."""
        if FLUID is None:
            self._msg(_("FluidSynth support isn't available in this copy of the add-on."))
            return
        if not IS_64BIT:
            self._msg(_("FluidSynth needs 64-bit NVDA, version 2026.1 or later."))
            return
        fs = getattr(self, "_fluid", None)
        if fs is not None and fs.available:
            self._msg(REASONS.reason(fs.describe()))
            return
        self._msg(_("Starting FluidSynth..."))

        def _boot():
            f = FLUID.FluidSynth()
            extra = []
            p = _cfg("nativeDir", "")
            if p:
                extra.append(p)
            sf = getattr(self, "_sf_engine_path", "") or ""
            ok = f.start(soundfont_path=sf or None,
                         gain=float(getattr(self, "master_volume", 0.8)),
                         extra_dirs=extra)
            if ok:
                self._fluid = f
                # give every channel a wide bend range so quarter tones have
                # plenty of resolution (the SF2 default of 2 semitones is coarse)
                for ch in range(16):
                    f.set_bend_range(ch, 2)
                self._msg(REASONS.reason(f.describe()))
            else:
                self._msg(_("FluidSynth did not start: {why}").format(
                    why=REASONS.reason(f.last_error or "")))
        t = threading.Thread(target=_boot)
        t.daemon = True
        t.start()

    def _native_menu(self, br):
        items = [_("What is available"),
                 _("Open a VST plug-in file..."),
                 _("Scan a folder for VST plug-ins"),
                 _("Browse free VST instruments to download"),
                 _("Install VST plug-ins from a folder"),
                 _("Effects chain..."),
                 _("Turn on FluidSynth for SoundFonts"),
                 _("Where to get free SoundFonts"),
                 _("Set up the native libraries (FluidSynth and BASS)"),
                 _("Stop native audio")]
        # contextual entries appear only when relevant
        extra = []
        crashed = getattr(self, "_vst_crashed", None)
        if crashed:
            # Translators: menu item, for a plug-in that crashed.
            items.insert(0, _("Load it again: {name}").format(name=crashed[2]))
        if getattr(self, "_vst_loaded", None):
            extra.append(_("Loaded instrument controls"))
            extra.append(_("Instrument presets"))
            # Translators: menu items for a loaded plug-in instrument.
            extra.append(_("Save this instrument's sound..."))
            extra.append(_("Load a saved sound..."))
            extra.append(_("Reverb and mix..."))
            if getattr(getattr(self, "_vst_bridge", None), "has_bend_range", False):
                # Translators: menu item. Quarter tones are played with pitch bend,
                # so they are only right when this matches the plug-in's setting.
                extra.append(_("Pitch bend range of this instrument..."))
            if getattr(self, "_vst_as_instrument", False):
                extra.append(_("Play the built-in engine instead of the VST"))
            else:
                extra.append(_("Play the loaded VST from the keyboard"))
        for i, lbl in enumerate(extra):
            items.insert((2 if crashed else 1) + i, lbl)
        if not (_HAVE_GUI and wx is not None):
            self._msg(self._native_description())
            return
        try:
            parent = gui.mainFrame
        except Exception:
            parent = None

        def _open():
            try:
                dlg = MaqamInstrumentDialog(parent, _("Native audio"), items, 0)

                def _done(i):
                    label = items[i]
                    if crashed and i == 0:
                        if crashed[3] is None:
                            self._vst_do_load(None, crashed[1])
                        else:
                            self._in_background(lambda: self._vst_reload(crashed))
                    elif label == _("What is available"):
                        self._msg(self._native_description())
                    elif label == _("Save this instrument's sound..."):
                        self._vst_save_sound()
                    elif label == _("Load a saved sound..."):
                        self._vst_load_sound()
                    elif label == _("Pitch bend range of this instrument..."):
                        self._vst_bend_range_menu()
                    elif label == _("Open a VST plug-in file..."):
                        self._vst_browse_file(br)
                    elif label == _("Loaded instrument controls"):
                        self._vst_param_list(br)
                    elif label == _("Instrument presets"):
                        self._vst_presets_menu(br)
                    elif label == _("Reverb and mix..."):
                        self._vst_mix_menu(br)
                    elif label == _("Play the built-in engine instead of the VST"):
                        self._release_all_held()
                        self._vst_as_instrument = False
                        self._sfz_active = False
                        self._msg(_("The keyboard now plays the built-in engine."))
                    elif label == _("Play the loaded VST from the keyboard"):
                        self._release_all_held()
                        self._vst_as_instrument = True
                        self._msg(_("The keyboard now plays the loaded VST "
                                    "instrument."))
                    elif label == _("Effects chain..."):
                        self._vst_effects_menu(br)
                    elif label == _("Browse free VST instruments to download"):
                        self._vst_browse_library()
                    elif label == _("Scan a folder for VST plug-ins"):
                        self._vst_scan(br)
                    elif label == _("Install VST plug-ins from a folder"):
                        self._vst_install_folder()
                    elif label == _("Turn on FluidSynth for SoundFonts"):
                        self._start_fluidsynth()
                    elif label == _("Where to get free SoundFonts"):
                        if FLUID is not None:
                            self._show_help_window(FLUID.sources_text())
                    elif label == _("Set up the native libraries (FluidSynth and BASS)"):
                        self._native_setup_menu()
                    else:
                        self._stop_native_audio()
                        self._msg(_("Native audio stopped."))
                dlg.on_choose = _done
                self._run_tracked_dialog(dlg)
            except Exception:
                self._msg(self._native_description())
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _stop_native_audio(self):
        self._release_all_held()
        self._silence_plugins()
        br, vid = getattr(self, "_vst_bridge", None), getattr(self, "_vst_loaded", None)
        if br is not None and br is getattr(self, "_engine_plugins", None):
            br.free(vid)            # the studio may be using the engine: keep it
        self._vst_forget()
        self._engine_plugins = None
        for b in (self._native(), getattr(self, "_native_bridge32", None)):
            if b is not None:
                b.stop()

    # ---------- native setup / provisioning ----------

    def _native_setup_menu(self):
        """Guide the user through installing FluidSynth and/or BASS: show what's
        installed, open the download pages, and put downloaded DLLs in place."""
        if not (_HAVE_GUI and wx is not None):
            if NATIVEPROVISION is not None:
                self._show_help_window(NATIVEPROVISION.status_lines())
            return
        items = [_("What is installed"),
                 _("Install FluidSynth from my Downloads folder"),
                 _("Install FluidSynth from a folder I choose"),
                 _("Install BASS (64-bit) from my Downloads folder"),
                 _("Install BASS (64-bit) from a folder I choose"),
                 _("Install BASS (32-bit) for 32-bit plug-ins from my Downloads folder"),
                 _("Install BASS (32-bit) for 32-bit plug-ins from a folder I choose"),
                 _("Set the 32-bit Python for 32-bit plug-ins..."),
                 _("Open the FluidSynth download page"),
                 _("Open the BASS download pages"),
                 _("Full setup instructions")]

        def _open():
            try:
                dlg = MaqamInstrumentDialog(gui.mainFrame,
                                            _("Set up native libraries"),
                                            items, 0)

                def _pick(i):
                    label = items[i]
                    if label == _("What is installed"):
                        if NATIVEPROVISION is not None:
                            self._show_help_window(
                                NATIVEPROVISION.status_lines(
                                    extra_dirs=[_cfg("nativeDir", "")]))
                    elif label == _("Install FluidSynth from my Downloads folder"):
                        self._native_auto_install("fluidsynth")
                    elif label == _("Install FluidSynth from a folder I choose"):
                        self._native_install_pick("fluidsynth")
                    elif label == _("Install BASS (64-bit) from my Downloads folder"):
                        self._native_auto_install("bass", subdir="native")
                    elif label == _("Install BASS (64-bit) from a folder I choose"):
                        self._native_install_pick("bass", subdir="native")
                    elif label == _("Install BASS (32-bit) for 32-bit plug-ins from my Downloads folder"):
                        self._native_auto_install("bass", subdir="native32")
                    elif label == _("Install BASS (32-bit) for 32-bit plug-ins from a folder I choose"):
                        self._native_install_pick("bass", subdir="native32")
                    elif label == _("Set the 32-bit Python for 32-bit plug-ins..."):
                        self._pick_python32()
                    elif label == _("Open the FluidSynth download page"):
                        self._open_url(
                            "https://github.com/FluidSynth/fluidsynth/releases")
                    elif label == _("Open the BASS download pages"):
                        for _lbl, url in (NATIVEPROVISION.CAPABILITIES["bass"]
                                          ["pages"] if NATIVEPROVISION else []):
                            self._open_url(url)
                    else:
                        if NATIVE is not None:
                            self._show_help_window(NATIVE.SETUP_HELP.split("\n"))
                dlg.on_choose = _pick
                self._run_tracked_dialog(dlg)
            except Exception:
                if NATIVEPROVISION is not None:
                    self._show_help_window(NATIVEPROVISION.status_lines())
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _pick_python32(self):
        """Let the user point Maqamusic at a 32-bit python.exe, used to run the
        helper for 32-bit VST plug-ins. We verify the chosen interpreter really
        is 32-bit before saving it, so a wrong pick fails loudly, not silently."""
        if not (_HAVE_GUI and wx is not None):
            return

        def _ask():
            try:
                wildcard = _("python.exe|python*.exe|All files (*.*)|*.*")
                dlg = wx.FileDialog(
                    gui.mainFrame, _("Choose a 32-bit python.exe"),
                    wildcard=wildcard,
                    style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
                path = self._run_file_dialog(dlg)
            except Exception:
                return
            if not path:
                return
            self._msg(_("Checking that Python..."))

            def _work():
                bits = self._python_bitness(path)
                if bits == 64:
                    self._msg(_("That Python is 64-bit. For 32-bit plug-ins you "
                                "need a 32-bit Python. Nothing was changed."))
                    return
                if bits == 0:
                    self._msg(_("Maqamusic could not confirm that is a working "
                                "Python. Nothing was changed."))
                    return
                try:
                    config.conf["maqamKeyboard"]["python32"] = path
                except Exception:
                    pass
                # drop any stale 32-bit host so it restarts with the new python
                b = getattr(self, "_native_bridge32", None)
                if b is not None:
                    try:
                        b.stop()
                    except Exception:
                        pass
                    self._native_bridge32 = None
                self._msg(_("Saved. 32-bit plug-ins will now load through this "
                            "Python."))
            t = threading.Thread(target=_work)
            t.daemon = True
            t.start()
        try:
            wx.CallAfter(_ask)
        except Exception:
            _ask()

    @staticmethod
    def _python_bitness(python_exe):
        """Run the interpreter briefly to learn its pointer size: 32, 64, or 0."""
        try:
            import subprocess
            kwargs = dict(stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          universal_newlines=True, timeout=8)
            if os.name == "nt":
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                kwargs["startupinfo"] = si
                kwargs["creationflags"] = 0x08000000
            out = subprocess.check_output(
                [python_exe, "-c",
                 "import struct;print(struct.calcsize('P')*8)"], **kwargs)
            n = int((out or "").strip() or "0")
            return n if n in (32, 64) else 0
        except Exception:
            return 0

    def _native_auto_install(self, want, subdir="native"):
        if NATIVEPROVISION is None:
            self._msg(_("Setup support isn't available in this copy of the add-on."))
            return
        self._msg(_("Looking in your Downloads folder..."))

        def _work():
            try:
                r = NATIVEPROVISION.auto_install(want=want, subdir=subdir)
            except TypeError:
                r = NATIVEPROVISION.auto_install(want=want)
            if r.get("installed"):
                self._msg(_("Installed {n} file(s): {names}. Restart NVDA to use "
                            "them.").format(n=len(r["installed"]),
                                            names=", ".join(r["installed"])))
            else:
                self._msg(REASONS.reason(r.get("error") or "") or _("Nothing was installed."))
        t = threading.Thread(target=_work)
        t.daemon = True
        t.start()

    def _native_install_pick(self, want, subdir="native"):
        if NATIVEPROVISION is None or not (_HAVE_GUI and wx is not None):
            return

        def _ask():
            folder = self._ask_folder(_("Choose the folder with the downloaded "
                                        "files"))
            if not folder:
                return
            self._msg(_("Installing..."))

            def _work():
                try:
                    r = NATIVEPROVISION.install_from(folder, want=want,
                                                     subdir=subdir)
                except TypeError:
                    r = NATIVEPROVISION.install_from(folder, want=want)
                if r.get("installed"):
                    self._msg(_("Installed {n} file(s). Restart NVDA to use "
                                "them.").format(n=len(r["installed"])))
                else:
                    self._msg(REASONS.reason(r.get("error") or "") or _("Nothing was installed."))
            t = threading.Thread(target=_work)
            t.daemon = True
            t.start()
        try:
            wx.CallAfter(_ask)
        except Exception:
            _ask()

    # ---------- VST instrument library (browse + download) ----------

    def _vst_browse_library(self):
        """Show the curated list of free VST instruments; open a chosen one's
        download page in the browser."""
        if VSTLIBRARY is None:
            self._msg(_("The VST library isn't available in this copy of the add-on."))
            return
        if not (_HAVE_GUI and wx is not None):
            self._show_help_window(VSTLIBRARY.library_lines())
            return
        names = VSTLIBRARY.names()

        def _open():
            try:
                dlg = MaqamInstrumentDialog(
                    gui.mainFrame, _("Free VST instruments"), names, 0)

                def _pick(i):
                    ent = VSTLIBRARY.entry(i)
                    if not ent:
                        return
                    name, url, note, _tags = ent
                    # read the description, then open the page
                    self._msg(_("{name}. {note}").format(name=name, note=REASONS.reason(note)))
                    self._open_url(url)
                dlg.on_choose = _pick
                self._run_tracked_dialog(dlg)
            except Exception:
                self._show_help_window(VSTLIBRARY.library_lines())
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _vst_install_folder(self):
        """Copy plug-ins the user downloaded into Maqamusic's own VST folder, so
        they all live in one place the scanner already knows."""
        if VSTLIBRARY is None or not (_HAVE_GUI and wx is not None):
            return

        def _ask():
            folder = self._ask_folder(_("Choose the folder with your downloaded "
                                        "plug-ins"))
            if not folder:
                return
            self._msg(_("Installing plug-ins..."))

            def _work():
                r = VSTLIBRARY.install_plugins_from(folder)
                if r.get("installed"):
                    self._msg(_("Installed {n} plug-in(s) into your Maqamusic "
                                "VST folder: {names}.").format(
                                    n=len(r["installed"]),
                                    names=", ".join(r["installed"])))
                else:
                    self._msg(REASONS.reason(r.get("error") or "") or _("Nothing was installed."))
            t = threading.Thread(target=_work)
            t.daemon = True
            t.start()
        try:
            wx.CallAfter(_ask)
        except Exception:
            _ask()

    @staticmethod
    def _vst_folder():
        if VSTLIBRARY is None:
            return ""
        try:
            return VSTLIBRARY.default_vst_dir(create=True)
        except Exception:
            return ""

    def _vst_browse_file(self, br):
        """Open a file dialog to pick ONE plug-in and load it, deciding for the
        user whether it is an instrument (played from the keyboard) or an effect
        (added to the effects chain)."""
        if not (_HAVE_GUI and wx is not None):
            return

        def _ask():
            path = self._run_file_dialog(wx.FileDialog(
                gui.mainFrame, _("Choose a VST plug-in file"),
                defaultDir=self._vst_folder(),
                wildcard=_("Plug-ins (*.dll;*.vst3;*.clap)|*.dll;*.vst3;*.clap|"
                           "All files (*.*)|*.*"),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST))
            if path:
                self._vst_do_load(br, path)
        self._on_main(_ask)

    def _vst_do_load(self, br, path):
        """Find out what a plug-in is, then load it as an instrument or add it as
        an effect. All of it off the main thread: a large instrument can take many
        seconds, and NVDA must keep talking."""
        name = os.path.basename(path)
        self._msg(_("Examining {name}...").format(name=name))

        def _work():
            why = ""
            info = {}
            use_br = self._start_engine_plugins()
            if use_br is not None:
                info = use_br.probe(path) or {}
                why = info.get("error", "")
            if not info.get("ok"):
                # our engine is missing or cannot use it: the BASS helper next
                use_br, bass_why = self._bridge_for(path)
                if use_br is None:
                    self._msg(why or bass_why or _("That plug-in can't be loaded."))
                    return
                info = use_br.probe(path) or {}
                if not info.get("ok"):
                    self._msg(_("That file is not a usable VST plug-in: {why}").format(
                        why=REASONS.reason(info.get("error") or use_br.last_error or why)))
                    return
            nice = info.get("name") or name
            if info.get("instrument"):
                self._vst_use_instrument(use_br, path, nice, info.get("desc"))
            else:
                self._vst_use_effect(use_br, path, nice, info.get("desc"))
        self._in_background(_work, _("That plug-in can't be loaded."))

    def _vst_reload(self, crashed):
        """Load a plug-in again after it crashed. Worker thread."""
        bridge, path, nice, desc = crashed
        if bridge.label == "engine":
            bridge = self._start_engine_plugins()   # it may have to be started again
        if bridge is None:
            self._msg(_("The audio engine could not be started."))
            return
        self._vst_use_instrument(bridge, path, nice, desc)

    def _vst_use_instrument(self, use_br, path, nice, desc=None):
        self._msg(_("Loading instrument {name}...").format(name=nice))
        old_br = getattr(self, "_vst_bridge", None)
        old = getattr(self, "_vst_loaded", None)
        same = old_br is use_br
        args = {"replace": old if same else None}
        if desc is not None:
            args["desc"] = desc
        r = use_br.load_instrument(path, **args)
        if not r:
            if same and use_br.label == "engine":
                self._vst_forget()      # the engine had to drop the old one first
            self._msg(_("Could not load that instrument: {why}").format(
                why=REASONS.reason(use_br.last_error or "")))
            return
        if old is not None and old_br is not None and not same:
            old_br.free(old)
        self._vst_forget()              # effects belonged to the old instrument
        self._sfz_active = False
        self._vst_loaded = r.get("id")
        self._vst_loaded_name = nice
        self._vst_last, self._vst_crashed = (use_br, path, nice, desc), None
        self._vst_bridge = use_br       # notes go to this helper
        # from now, keyboard notes play on this instrument; the user can switch
        # back to the built-in engine from the native-audio menu
        self._vst_as_instrument = True
        self._msg(_("{name} loaded as a playable instrument: {n} "
                    "controls, {p} presets. Play it from the maqam "
                    "keyboard.").format(name=nice, n=len(r.get("params") or []),
                                        p=len(r.get("programs") or [])))

    def _vst_use_effect(self, use_br, path, nice, desc=None):
        host = getattr(self, "_vst_loaded", None)
        fx_br = getattr(self, "_vst_bridge", None)
        if host is None or fx_br is None:
            # Translators: an effect plug-in was chosen before any instrument.
            self._msg(_("{name} is an effect. Load a plug-in instrument first; the "
                        "effect then works on its sound.").format(name=nice))
            return
        if fx_br is not use_br:
            # Translators: for example a 32-bit effect and a 64-bit instrument.
            self._msg(_("{name} cannot be added: it is a different kind of plug-in "
                        "from the loaded instrument (32-bit and 64-bit plug-ins "
                        "cannot be mixed here).").format(name=nice))
            return
        self._msg(_("Adding effect {name}...").format(name=nice))
        r = fx_br.fx_add(path, host=host, **({"desc": desc} if desc else {}))
        if not r:
            self._msg(_("Could not add that effect: {why}").format(
                why=REASONS.reason(fx_br.last_error or "")))
            return
        self._fx_chain = list(self._fx_chain) + [
            {"id": r.get("id"), "name": nice, "bridge": fx_br}]
        self._msg(_("{name} added to the effects chain ({n} in the "
                    "chain).").format(name=nice, n=len(self._fx_chain)))

    def _vst_effects_menu(self, br):
        """List the effects in the chain; open one's controls, bypass or remove."""
        chain = list(getattr(self, "_fx_chain", []))
        if not chain:
            self._msg(_("The effects chain is empty. Load an effect plug-in to "
                        "add one."))
            return
        if not (_HAVE_GUI and wx is not None):
            self._msg(_("{n} effects in the chain.").format(n=len(chain)))
            return
        self._choose(_("Effects chain"), [fx["name"] for fx in chain],
                     lambda i: self._fx_actions_menu(br, chain[i]),
                     _("Could not show the effects chain."))

    def _fx_actions_menu(self, br, fx):
        br = fx.get("bridge") or br

        def _pick(i):
            if i == 0:
                self._fx_param_list(br, fx)
            elif i == 1:
                st = not fx.get("bypassed", False)
                if br.fx_bypass(fx["id"], st):
                    fx["bypassed"] = st
                    self._msg(_("Bypassed.") if st else _("Active."))
            elif br.fx_remove(fx["id"]):
                self._fx_chain = [x for x in getattr(self, "_fx_chain", [])
                                  if x is not fx]
                self._msg(_("{name} removed.").format(name=fx["name"]))
        self._choose(fx["name"], [_("Edit controls"), _("Bypass on/off"),
                                  _("Remove from chain")], _pick)

    @staticmethod
    def _param_text(p):
        """A control's value the way the plug-in words it, else in percent."""
        shown = (p.get("display") or "").strip()
        if shown:
            unit = (p.get("unit") or "").strip()
            return shown if not unit or shown.endswith(unit) else shown + " " + unit
        return "%d%%" % int(round(100.0 * float(p.get("value", 0.0))))

    def _show_params(self, title, read, change, none, failed):
        """A plug-in's controls as a list of names and values. read() and
        change(index, value) ask the helper, so both run in the background."""
        def _work():
            params = read()
            if not params:
                self._msg(none)
                return
            items = ["%s: %s" % (p.get("name", "?"), self._param_text(p))
                     for p in params]
            self._choose(title, items, lambda i: _edit(params[i]), failed)

        def _edit(p):
            name = p.get("name", _("Control"))
            val = self._ask_text(_("Value, 0 to 100 percent:"), name, str(
                int(round(100.0 * float(p.get("value", 0.0))))))
            if val is None:
                return
            try:
                v = max(0.0, min(100.0, float(val.strip().rstrip("%").replace(",", "."))))
            except Exception:
                self._msg(_("Please type a number from 0 to 100."))
                return

            def _set():
                now = change(p["index"], v / 100.0)
                if now is None:
                    # Translators: a plug-in control could not be changed.
                    self._msg(_("Could not change {name}.").format(name=name))
                elif (now.get("display") or "").strip():
                    self._msg("%s: %s" % (name, self._param_text(now)))
                else:
                    self._msg(_("{name} set to {v} percent").format(name=name, v="%g" % v))
            self._in_background(_set, failed)
        self._in_background(_work, failed)

    def _fx_param_list(self, br, fx):
        br = fx.get("bridge") or br
        self._show_params(
            _("{name} controls").format(name=fx["name"]),
            lambda: br.fx_params(fx["id"]),
            lambda index, value: br.fx_change_param(fx["id"], index, value),
            _("That effect reports no controls."),
            _("Could not show the effect controls."))

    def _vst_current(self):
        """(bridge, id) of the loaded instrument, or (None, None) after saying
        that there is none."""
        br = getattr(self, "_vst_bridge", None)
        vid = getattr(self, "_vst_loaded", None)
        if br is None or vid is None:
            self._msg(_("No instrument is loaded."))
            return None, None
        return br, vid

    def _vst_param_list(self, br):
        """Show a plug-in's parameters as readable text.

        This is the single most useful thing native support can do for a blind
        musician: a VST's own editor is drawn graphics that a screen reader
        cannot read at all. Presented as a list of names and values, the same
        controls become completely usable."""
        br, vid = self._vst_current()
        if br is None:
            return
        self._show_params(
            _("Plug-in controls"), lambda: br.params(vid),
            lambda index, value: br.change_param(vid, index, value),
            _("That plug-in reports no controls."),
            _("Could not show the plug-in controls."))

    def _vst_mix_menu(self, br):
        """Reverb, volume and pan for the loaded VST instrument. Reverb is a real
        reverb on the instrument's output (via BASS), so it works even when the
        plug-in itself has none."""
        br, vid = self._vst_current()
        if br is None or not (_HAVE_GUI and wx is not None):
            return
        # remember what was typed for this instrument, so the box shows it
        if getattr(self, "_vst_mix_for", None) != (br, vid):
            self._vst_mix_for, self._vst_mix = (br, vid), {}
        mix = self._vst_mix

        def _reverb(v):
            def _set():
                if br.set_reverb(vid, v / 100.0).get("ok"):
                    self._msg(_("Reverb {v} percent").format(v=v))
                else:
                    self._msg(_("Could not set reverb."))
            self._in_background(_set, _("Could not set reverb."))

        def _volume(v):
            if br.set_volume(vid, v / 100.0):
                self._msg(_("Volume {v} percent").format(v=v))

        def _pan(v):
            if br.set_pan(vid, v / 100.0):
                self._msg(_("Pan {v}").format(v=v))

        rows = []
        if br.has_reverb:
            rows.append((_("Reverb amount"), _("Reverb amount"), 0, 100, 0, _reverb))
        rows.append((_("Volume"), _("Volume"), 0, 100, 100, _volume))
        rows.append((_("Pan"), _("Pan (left -100 to right 100)"), -100, 100, 0, _pan))

        def _pick(i):
            _label, title, lo, hi, default, apply_fn = rows[i]
            val = self._ask_text(_("Value from {lo} to {hi}:").format(lo=lo, hi=hi),
                                 title, str(mix.get(title, default)))
            if val is None:
                return
            try:
                v = max(lo, min(hi, int(float(val))))
            except Exception:
                self._msg(_("Please type a number."))
                return
            mix[title] = v
            apply_fn(v)
        self._choose(_("Reverb and mix"), [r[0] for r in rows], _pick,
                     _("Could not open the mix controls."))

    def _vst_bend_range_menu(self):
        br, vid = self._vst_current()
        if br is None:
            return
        steps = [2, 12, 24, 48]
        # Translators: a pitch bend range.
        items = [_("{n} semitones").format(n=n) for n in steps]
        # Translators: the pitch bend range that most plug-ins use.
        items[0] = _("{n} semitones (usual)").format(n=2)

        def _pick(i):
            if br.set_bend_range(vid, steps[i]):
                # Translators: spoken after choosing the pitch bend range.
                self._msg(_("Bend range {n} semitones. Set the same range in the "
                            "plug-in, or quarter tones will be out of tune.").format(
                                n=steps[i]))
        # Translators: title of a list of pitch bend ranges.
        self._choose(_("Pitch bend range"), items, _pick)

    def _vst_presets_menu(self, br):
        """Browse and select the loaded instrument's presets (programs). Some
        plug-ins pack many instruments in one file, each as a program, so this is
        also how all of those are reached."""
        br, vid = self._vst_current()
        if br is None:
            return

        def _work():
            progs = br.programs(vid)
            if not progs:
                self._msg(_("This instrument has no selectable presets."))
                return
            if not (_HAVE_GUI and wx is not None):
                self._msg(_("{n} presets.").format(n=len(progs)))
                return

            def _set(i):
                r = br.set_program(vid, i)
                if r and r.get("ok"):
                    self._msg(_("Preset: {name}").format(name=progs[i]))
                else:
                    self._msg(_("Could not select that preset."))
            self._choose(_("Presets"), progs, lambda i: self._in_background(
                lambda: _set(i), _("Could not select that preset.")))
        self._in_background(_work, _("This instrument has no selectable presets."))

    # -- an instrument's whole sound, kept in a file --
    def _vst_sounds_dir(self):
        """Saved sounds are kept per plug-in, by its name."""
        name = getattr(self, "_vst_loaded_name", "") or "plug-in"
        safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip()
        d = os.path.join(_CONFIG_DIR, "maqamKeyboard", "plugin sounds", safe or "plug-in")
        os.makedirs(d, exist_ok=True)
        return d

    def _vst_save_sound(self):
        br, vid = self._vst_current()
        if br is None or not (_HAVE_GUI and wx is not None):
            return

        def _ask():
            # Translators: asks for a name to keep a plug-in's current sound under.
            name = self._ask_text(_("Name for this sound:"), _("Save sound"))
            if name is None:
                return
            safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip()
            if not safe:
                self._msg(_("Please type a name."))
                return

            def _work():
                state = br.get_state(vid)
                if state is None:
                    # Translators: a plug-in's sound could not be saved.
                    self._msg(_("Could not save the sound: {why}").format(
                        why=REASONS.reason(br.last_error or "")))
                    return
                path = os.path.join(self._vst_sounds_dir(), safe + ".json")
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(state, f)
                os.replace(path + ".tmp", path)
                self._msg(_("Saved {name}.").format(name=safe))
            # Translators: a plug-in's sound could not be saved.
            self._in_background(_work, _("Could not save the sound."))
        self._on_main(_ask)

    def _vst_load_sound(self):
        br, vid = self._vst_current()
        if br is None:
            return
        try:
            d = self._vst_sounds_dir()
            names = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json"))
        except Exception:
            names = []
        if not names:
            # Translators: no saved sounds exist for the loaded plug-in.
            self._msg(_("No sounds are saved for this instrument yet."))
            return

        def _load(i):
            with open(os.path.join(d, names[i] + ".json"), encoding="utf-8") as f:
                state = json.load(f)
            if br.set_state(vid, state):
                # Translators: a saved plug-in sound was loaded.
                self._msg(_("Loaded {name}.").format(name=names[i]))
            else:
                # Translators: a saved plug-in sound could not be loaded.
                self._msg(_("Could not load the sound: {why}").format(
                    why=REASONS.reason(br.last_error or "")))
        # Translators: title of the list of saved plug-in sounds.
        self._choose(_("Saved sounds"), names, lambda i: self._in_background(
            lambda: _load(i), _("Could not load the sound.")))

    def _vst_scan(self, br):
        """Ask for a folder, list the plug-ins in it, and load the chosen one."""
        if not (_HAVE_GUI and wx is not None) or VSTLIBRARY is None:
            return

        def _ask():
            # start in Maqamusic's own VST folder, where the "install plug-ins"
            # action puts everything, so the common case is one click
            folder = self._ask_folder(_("Choose your VST plug-in folder"),
                                      self._vst_folder())
            if not folder:
                return
            self._msg(_("Scanning..."))

            def _work():
                plugs = VSTLIBRARY.find_plugins(folder)
                if not plugs:
                    self._msg(_("No plug-ins found in that folder."))
                    return
                self._choose(_("VST plug-ins"), [os.path.basename(p) for p in plugs],
                             lambda i: self._vst_do_load(br, plugs[i]))
            self._in_background(_work, _("No plug-ins found in that folder."))
        self._on_main(_ask)

    @script(description=_("Theory: play a characteristic phrase (sayr) of the current maqam"))
    def script_playSayrPhrase(self, gesture):
        if THEORY is None:
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        try:
            path = THEORY.generate_sayr(m)
        except Exception:
            path = None
        if not path:
            self._msg(_("Could not build a phrase for this maqam."))
            return
        self._msg(_("Playing a characteristic phrase of {maqam}.").format(
            maqam=NAMES.say(m["n"])))
        self._play_degree_path(m, path)

    @script(description=_("Generate and play an algorithmic taqsim outline for the current maqam"))
    def script_generateTaqsim(self, gesture):
        if TAQSIM is None:
            self._msg(_("The taqsim generator isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        try:
            degs = MAQ.active_degrees(m, self.cur_lower, self.cur_upper, self.cur_join)
        except Exception:
            degs = m.get("deg", [0, 200, 350, 500, 700, 900, 1050])
        n = len(degs)
        # the ghammaz is usually the 5th degree (index 4) when it exists
        gh = 4 if n > 4 else max(2, n - 1)
        try:
            steps = TAQSIM.generate(n, seed=None, ghammaz=gh)
        except Exception:
            self._msg(_("Could not generate a taqsim for this maqam."))
            return
        path = [deg for deg, _dur in steps]
        self._msg(_("Improvising a taqsim in {maqam}.").format(
            maqam=NAMES.say(m["n"])))
        # play with slightly varied note lengths from the durations for a freer feel
        self._play_taqsim_steps(m, steps)

    def _play_taqsim_steps(self, maqam, steps):
        """Play (degree, duration) taqsim steps with free-rhythm note lengths."""
        if THEORY is None:
            # fall back to an even phrase
            self._play_degree_path(maqam, [d for d, _ in steps])
            return
        try:
            tonic_midi = self._current_tonic_for_maqam(maqam)
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            tonic_midi, a4 = 60, 440.0

        sounding = MAQ.in_intonation(maqam, self.intonation)

        def freq_for(degree):
            cents = THEORY.degree_to_cents(sounding, degree)
            semis = (tonic_midi - 69) + cents / 100.0
            return a4 * (2.0 ** (semis / 12.0))

        seq = []
        for deg, dur in steps:
            try:
                seq.append((freq_for(deg), max(0.18, 0.28 * float(dur))))
            except Exception:
                pass

        stop = self._new_phrase()

        def run():
            for f, secs in seq:
                if stop.is_set():
                    break
                try:
                    h = None
                    if getattr(self, "_sf_active", False) and self.sf_engine is not None:
                        h = self.sf_engine.note_on(f, velocity=90)
                    else:
                        h = self.synth.play(self.instrument, f, short=False, loop=True)
                    stop.wait(secs)
                    if h is not None:
                        try:
                            if getattr(self, "_sf_active", False) and self.sf_engine is not None:
                                self.sf_engine.note_off(h)
                            else:
                                self.synth.release(h)
                        except Exception:
                            pass
                    time.sleep(0.03)
                except Exception:
                    pass
        t = threading.Thread(target=run)
        t.daemon = True
        t.start()

    # ---------- sampled instruments: SFZ files and other keyboards' sounds ----------

    def _ensure_sampler_output(self):
        """Give the sampled instruments a way out. They share the SoundFont
        engine's output, or get one of their own. Never on the main thread at
        first use: opening an output takes a moment. Raises RuntimeError."""
        with self._sampler_lock:
            first, self._samplers_wanted = not self._samplers_wanted, True
            if self.sf_engine is None and getattr(self, "_sfz_output", None) is None:
                if not first or not self._ensure_sf_engine():
                    out = SFZ_ENGINE.SFZOutput(self._samplers)
                    if not out.start():
                        self._samplers_wanted = False
                        raise RuntimeError(out.last_error or _("unknown error"))
                    out.set_master(getattr(self, "master_volume", 0.8))
                    self._sfz_output = out
            self._attach_sound_hooks()

    def _add_sampler(self, path, engine, also=()):
        """Let a sampled instrument sound, and drop those out of use. also: paths
        about to be used together with it."""
        layers = self._session.score.tracks if self._session is not None else ()
        self._samplers.keep_only([self._sfz_path, self._layer_sound, path] + list(also) +
                                 list(getattr(self._style, "sounds", {}).values()) +
                                 [t.sound for t in layers])
        self._samplers.add(path, engine)
        self._ensure_sampler_output()

    def _use_sampler(self, engine, path, name, kit):
        """Put a sampled instrument on the keyboard."""
        self._add_sampler(path, engine)
        self._release_all_held()
        self.sfz_engine = engine
        self._sfz_path, self._sfz_name, self._sfz_is_kit = path, name, kit
        self._sfz_active = True
        self._sf_active = False
        self._vst_as_instrument = False

    def _give_layer_sound(self, index, path, engine, name):
        track = self._session.score.tracks[index]
        track.sound = path          # first, or it would count as out of use
        self._add_sampler(path, engine)

    def _phrase_for_preview(self):
        """The first five notes of the maqam, as the keys would play them."""
        m = MAQ.MAQAMS[self.maqam]
        return [MAQ.freq_for(m, col, 1, self.transpose, 0, self.cur_lower, self.cur_upper,
                             self.cur_join, self.intonation) for col in range(5)]

    def _style_player(self, style, parts, stop, tempo=None, on_end=None):
        """A keyboard style, tuned to the tonic, on the General MIDI sounds."""
        engine = None
        if self._sf_active or getattr(self, "soundfont_for_midi", True):
            if self._ensure_sf_engine():
                engine = self.sf_engine
        if engine is None:
            engine = _BuiltinEngine(self.synth)
        a4 = MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR
        samplers = {i: self._samplers.get(p) for i, p in getattr(style, "sounds", {}).items()}
        sink = SOUNDLIB.StyleSink(engine, lambda: getattr(self, "rhythm_volume", 0.7), a4,
                                  samplers)
        return SOUNDLIB.StylePlayer(style, sink, tempo or (lambda: self.bpm),
                                    self._style_harmony, parts=parts, on_end=on_end, stop=stop)

    def _style_harmony(self):
        """What a style should play now: (root 0..11, cents, chord, drop the third?)."""
        key, cents = self._freq_to_key_cents(self._tonic_freq())
        chord, drop = SOUNDLIB.chord_of(MAQ.tuned_degrees(
            MAQ.MAQAMS[self.maqam], self.intonation, self.cur_lower, self.cur_upper,
            self.cur_join))
        return key % 12, cents, chord, drop

    def _use_style(self, style, parts):
        """Make a style the rhythm accompaniment and start it."""
        self._style, self._style_parts = style, parts
        if not self._tempo_fixed():
            self.bpm = int(round(max(40, min(240, style.tempo))))
        self.iqa_on = True
        self._start_iqa()

    def _tempo_fixed(self):
        return self._session is not None and self._session.tempo_locked

    @staticmethod
    def _listed(words):
        """Several things in one breath, with the comma of the language."""
        return ("، " if NAMES.arabic() else ", ").join(words)

    def _rhythm_name(self):
        return (self._style.name if self._style is not None
                else NAMES.say(IQ.IQAAT[self.iqa_index]["n"]))

    def _ensure_sounds(self):
        """The library of loaded sound sets, or None if this copy cannot read them."""
        if self._sounds is None:
            try:
                from . import soundsets
                self._sounds = SOUNDLIB.Sounds(
                    self, soundsets, SFZ_ENGINE, os.path.join(_CONFIG_DIR, "maqamKeyboard"),
                    self._on_main, self._msg)
            except Exception:
                _log_failure("the sound sets could not be loaded")
        return self._sounds

    @script(description=_("Load sounds, drum kits and styles from other keyboards (Korg, Yamaha and more)"))
    def script_loadSounds(self, gesture):
        if not (_HAVE_GUI and wx is not None):
            return

        def _open():
            sounds = self._ensure_sounds()
            if sounds is None:
                # Translators: the part that reads other keyboards' sounds is missing
                self._msg(_("Loading sounds is not available in this copy of the add-on."))
                return
            try:
                from . import soundsdialog
                self._run_tracked_dialog(soundsdialog.LoadSoundsDialog(gui.mainFrame, self, sounds))
            except Exception:
                _log_failure("the Load sounds window did not open")
                # Translators: spoken when the window cannot be opened
                self._msg(_("Could not open the sounds window."))
        wx.CallAfter(_open)

    @script(description=_("Style accompaniment: the next variation, with its fill"))
    def script_nextStylePart(self, gesture):
        player = self._style_running
        if player is None or not self.iqa_on:
            # Translators: a command for styles was used while none is playing
            self._msg(_("No style is playing."))
            return
        self._msg(player.next_part().name)

    @script(description=_("Style accompaniment: play the ending and stop"))
    def script_endStyle(self, gesture):
        player = self._style_running
        if player is None or not self.iqa_on:
            self._msg(_("No style is playing."))
        elif player.finish():
            # Translators: the style goes to its ending
            self._msg(_("Ending"))
        else:
            # Translators: the style has no ending, so it stops after this part
            self._msg(_("The style stops after this part."))

    def _style_over(self, player):
        """A style came to its end by itself, or broke. On its own thread."""
        if self._style_running is not player:
            return
        self._style_running = None
        self.iqa_on = False
        if player.error is not None:
            # Translators: a style had to stop; reason is technical
            self._msg(_("The style stopped: {reason}").format(reason=REASONS.reason(player.error)))

    @script(description=_("Load an SFZ multisample instrument to play from the keyboard"))
    def script_loadSFZ(self, gesture):
        if SFZ_ENGINE is None:
            self._msg(_("The SFZ engine isn't available in this copy of the add-on."))
            return
        if not (_HAVE_GUI and wx is not None):
            return

        def _ask():
            try:
                path = self._run_file_dialog(wx.FileDialog(
                    gui.mainFrame, _("Choose an SFZ instrument file"),
                    wildcard=_("Sample instruments (*.sfz;*.dspreset)|*.sfz;*.dspreset|All files (*.*)|*.*"),
                    style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST))
            except Exception:
                return
            if not path:
                return
            self._msg(_("Loading {name}...").format(name=os.path.basename(path)))

            def _work():
                try:
                    eng = SFZ_ENGINE.SFZEngine()
                    if not eng.load(path):
                        self._msg(_("Could not load that SFZ: {why}").format(
                            why=REASONS.reason(eng.error or _("unknown error"))))
                        return
                except Exception as e:
                    self._msg(_("Could not load that SFZ: {why}").format(why=REASONS.reason(e)))
                    return
                try:
                    self._use_sampler(eng, path, eng.inst.name, False)
                except RuntimeError as e:
                    self._msg(_("Could not load that SFZ: {why}").format(why=REASONS.reason(e)))
                    return
                self._msg(_("Loaded SFZ instrument {name} with {n} regions. Play "
                            "it from the maqam keyboard.").format(
                            name=eng.inst.name, n=eng.inst.region_count()))
            t = threading.Thread(target=_work)
            t.daemon = True
            t.start()
        try:
            wx.CallAfter(_ask)
        except Exception:
            _ask()

    @script(description=_("Export the current maqam as Scala tuning files (.scl and .kbm)"))
    def script_exportScala(self, gesture):
        if SCALA is None:
            self._msg(_("Scala export isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        try:
            degs = MAQ.tuned_degrees(m, self.intonation, self.cur_lower, self.cur_upper,
                                     self.cur_join)
        except Exception:
            degs = m.get("deg", [0, 200, 350, 500, 700, 900, 1050])
        # the tonic frequency in a comfortable register (same base as freq_for)
        try:
            tonic_hz = MAQ.NOTE_FREQ.get(m["tonic"], 261.63) * MAQ._TUNING_FACTOR
            tonic_hz *= 2 ** (MAQ.tonic_offset(m, self.intonation) / 1200.0)
        except Exception:
            tonic_hz = 261.63
        name = m["n"]
        safe = "".join(c for c in name if c.isalnum() or c in " -_").strip() or "maqam"
        outdir = os.path.join(_CONFIG_DIR, "maqamKeyboard", "scala")
        try:
            os.makedirs(outdir, exist_ok=True)
        except Exception:
            pass
        scl = os.path.join(outdir, safe + ".scl")
        kbm = os.path.join(outdir, safe + ".kbm")
        ok, err = SCALA.export_maqam(scl, kbm, name, degs, tonic_hz,
                                     tonic_midi=60,
                                     description="Maqam %s - Maqamusic" % name)
        if ok:
            self._msg(_("Exported {name} as Scala tuning to {folder}.").format(
                name=NAMES.say(name), folder=outdir))
        else:
            self._msg(_("Could not export the tuning: {why}").format(why=REASONS.reason(err)))

    @script(description=_("Theory: the traditional mood and character of the current maqam"))
    def script_maqamCharacter(self, gesture):
        if THEORY is None:
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        name = m["n"]
        mood = None
        fam = None
        try:
            mood = THEORY.maqam_mood(name, NAMES.arabic())
            fam = THEORY.maqam_family(name)
        except Exception:
            pass
        parts = []
        if fam:
            parts.append(_("{maqam} is in the {family} family.").format(
                maqam=NAMES.say(name), family=NAMES.say(fam)))
        if mood:
            parts.append(_("It is traditionally associated with {mood}.").format(mood=mood))
        else:
            parts.append(_("No traditional mood is recorded for {maqam}.").format(
                maqam=NAMES.say(name)))
        parts.append(_("These associations are conventions and are felt differently by different listeners."))
        self._msg(" ".join(parts))

    @script(description=_("Theory: list the maqams in the same family as the current one"))
    def script_maqamFamily(self, gesture):
        if THEORY is None:
            self._msg(_("The theory guide isn't available in this copy of the add-on."))
            return
        m = self._current_maqam_dict()
        if m is None:
            return
        name = m["n"]
        try:
            fam = THEORY.maqam_family(name)
            members = THEORY.family_members(fam) if fam else []
        except Exception:
            fam, members = None, []
        if not fam:
            self._msg(_("The family of {maqam} isn't recorded.").format(
                maqam=NAMES.say(name)))
            return
        others = [x for x in members if x != name]
        if others:
            self._msg(_("The {family} family includes: {members}.").format(
                family=NAMES.say(fam), members=self._listed(NAMES.say(x) for x in members)))
        else:
            self._msg(_("{maqam} is the {family} family.").format(
                maqam=NAMES.say(name), family=NAMES.say(fam)))

    def _play_degree_path(self, maqam, path, note_seconds=0.32):
        """Play a sequence of scale-degree indices of a maqam as a melodic line.
        Delegates to _play_freq_sequence so it respects the instrument: a sustained
        instrument (ney, strings) holds each note for its full length and sings,
        while a plucked one decays naturally — instead of every note sounding like
        a chopped piano note. Notes always play one after another."""
        if THEORY is None:
            return
        try:
            tonic_midi = self._current_tonic_for_maqam(maqam)
        except Exception:
            tonic_midi = 60
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            a4 = 440.0

        sounding = MAQ.in_intonation(maqam, self.intonation)

        def freq_for(degree):
            cents = THEORY.degree_to_cents(sounding, degree)
            semis = (tonic_midi - 69) + cents / 100.0
            return a4 * (2.0 ** (semis / 12.0))

        freqs = []
        for deg in path:
            try:
                freqs.append(freq_for(deg))
            except Exception:
                pass
        if freqs:
            self._play_freq_sequence(freqs, note_seconds=note_seconds, gap=0.02)

    def _current_tonic_for_maqam(self, maqam):
        """The maqam's tonic as the keyboard plays it now, as a MIDI number that
        may have a fraction: Sikah stands on E half-flat, 63.5. Follows the
        transposition and the octave shift."""
        tonic_name = maqam.get("tonic", "C")
        base = {"C": 60, "C#": 61, "Db": 61, "D": 62, "D#": 63, "Eb": 63,
                "E": 64, "F": 65, "F#": 66, "Gb": 66, "G": 67, "G#": 68,
                "Ab": 68, "A": 69, "A#": 70, "Bb": 70, "B": 71}.get(tonic_name, 60)
        return (base + MAQ.tonic_offset(maqam, self.intonation) / 100.0
                + getattr(self, "transpose", 0)
                + 12 * getattr(self, "octave_shift", 0))

    def _new_phrase(self):
        """The stop signal for a phrase that is about to start. Setting the last
        one first ends whatever phrase was still playing, so two never overlap."""
        old = getattr(self, "_phrase_stop", None)
        if old is not None:
            old.set()
        self._phrase_stop = threading.Event()
        return self._phrase_stop

    def _play_freq_sequence(self, freqs, note_seconds=0.34, gap=0.02):
        """Play a list of frequencies as a short melodic phrase on a background
        thread, through whichever engine is active. Used by the practice trainer,
        the per-maqam example phrase, and anything else that plays a phrase.

        Notes play strictly one after another (each held for its own duration,
        never all at once). Sustained instruments (ney and other winds/bowed
        sounds) are held for the note's length and then released, so they sing for
        the full duration instead of being chopped into a piano-like pluck;
        plucked/percussive instruments decay naturally as before."""
        try:
            seq = [float(f) for f in freqs]
        except Exception:
            return
        sf = getattr(self, "_sf_active", False) and self.sf_engine is not None
        # is the current built-in instrument a sustained (continuous) one?
        try:
            inst = SYNTH.INSTRUMENTS[self.instrument]
            sustained = bool(inst.get("sustain", False)) and not self.no_sustain
        except Exception:
            sustained = False

        def run():
            for f in seq:
                if stop.is_set():
                    break
                hold = max(0.05, note_seconds)
                handle = None
                try:
                    if sf:
                        # a real sample voice we release at the end of the note, so
                        # sustained sounds ring for the whole duration and plucked
                        # ones still decay on their own after release.
                        handle = self.sf_engine.note_on(f, velocity=92)
                    elif sustained:
                        # a held, looping tone for the note's duration
                        handle = self.synth.play(self.instrument, f,
                                                 short=False, loop=True)
                    else:
                        # plucked / percussive: a single decaying note
                        self.synth.play(self.instrument, f, short=True)
                except Exception:
                    handle = None
                # wait out the note's duration, checking for a stop request
                stop.wait(hold)
                # end this note before the next one starts, so notes never pile up
                if handle is not None:
                    try:
                        if sf:
                            self.sf_engine.note_off(handle)
                        else:
                            self.synth.release(handle)
                    except Exception:
                        pass
                if gap:
                    time.sleep(gap)

        stop = self._new_phrase()
        th = threading.Thread(target=run)
        th.daemon = True
        th.start()

    def _ensure_trainer(self):
        """Create the practice trainer if needed, matching the current language
        and tuning."""
        if TRAINER is None:
            return None
        if self._trainer is None:
            try:
                a4 = float(MAQ.NOTE_FREQ.get("A", 440.0))
                tf = float(getattr(MAQ, "_TUNING_FACTOR", 1.0))
            except Exception:
                a4, tf = 440.0, 1.0
            self._trainer = TRAINER.Trainer(MAQ.MAQAMS, theory=THEORY,
                                            tuning_factor=tf)
        # the concert pitch and the language can change between sessions
        try:
            self._trainer.arabic = self._is_arabic_ui()
            self._trainer.intonation = self.intonation
            self._trainer._a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            pass
        return self._trainer

    def _is_arabic_ui(self):
        """True if NVDA is running in Arabic, so the trainer speaks Arabic."""
        try:
            import languageHandler
            lang = languageHandler.getLanguage() or ""
            return lang.lower().startswith("ar")
        except Exception:
            return False

    @script(description=_("Open the interactive practice and ear-training window (maqam, interval, scale-degree, jins and tuning games)"))
    def script_openPractice(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRAINER is None or EDITORWINDOW is None or not _HAVE_GUI:
            self._msg(_("The practice window isn't available in this copy of the add-on."))
            return
        if self._ensure_trainer() is None:
            self._msg(_("The practice trainer could not start."))
            return
        host = _PracticeHost(self)

        def _open():
            try:
                dlg = EDITORWINDOW.PracticeWindow(gui.mainFrame, host)
                gui.mainFrame.prePopup()
                dlg.Show()
            except Exception:
                self._msg(_("Could not open the practice window."))
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    @script(description=_("Open the layer editor: view a MIDI or Maqamusic (.mqm) file as editable layers, hear each on its own, and edit notes as text"))
    def script_openLayerEditor(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if EDITORWINDOW is None or MQM is None or SCORE is None or not _HAVE_GUI:
            self._msg(_("The layer editor isn't available in this copy of the add-on."))
            return
        if not hasattr(EDITORWINDOW, "MqmEditorWindow"):
            self._msg(_("The layer editor isn't available in this copy of the add-on."))
            return
        open_win = getattr(getattr(self, "_mqm_editor_host", None), "window", None)
        try:
            if open_win:            # false once wx has destroyed the window
                open_win.Raise()
                open_win.SetFocus()
                return
        except Exception:
            pass
        # start from whatever is already loaded (a MIDI file or the current
        # recording), else an empty piece.
        start_score = None
        try:
            if getattr(self, "_loaded_score", None) is not None:
                start_score = self._loaded_score
            else:
                start_score = self._current_recording_score()
        except Exception:
            start_score = None
        host = _MqmEditorHost(self, score=start_score,
                              source_name=getattr(self, "_loaded_score_name", "") or "")
        self._mqm_editor_host = host
        # While the editor window is open, the musical-key hook must step aside so
        # the letter keys type into the text field instead of playing notes.
        self._dialog_open = True

        def _open():
            try:
                win = EDITORWINDOW.MqmEditorWindow(gui.mainFrame, host)
                host.window = win
                gui.mainFrame.prePopup()
                win.Show()
            except Exception:
                self._dialog_open = False
                self._msg(_("Could not open the layer editor."))
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _build_backing_score(self, bars=8):
        """Build a looping backing track to improvise over: the current rhythm
        (iqa') on a percussion track plus a held drone on the tonic and fifth, in
        the current maqam and tempo. Returns a Score, or None."""
        if SCORE is None:
            return None
        try:
            maqam = self._current_maqam_dict()
            tonic = self._current_tonic_for_maqam(maqam) if maqam else 60
        except Exception:
            tonic = 60
        bpm = float(getattr(self, "bpm", 120) or 120)
        score = SCORE.Score()
        score.set_tempo(bpm)
        tpq = score.ticks_per_quarter
        # --- rhythm track (percussion, channel 9) ---
        rhythm = None
        try:
            rhythm = IQ.IQAAT[self.iqa_index] if hasattr(self, "iqa_index") else None
        except Exception:
            rhythm = None
        perc = score.new_track(program=0, channel=9)
        perc.is_percussion = True
        perc.name = "Rhythm"
        if rhythm is not None:
            pat = rhythm.get("pat", [])
            res = rhythm.get("res", 16)  # pattern cells per whole note
            # ticks per cell = (4 quarters * tpq) / res
            cell = max(1, int((4 * tpq) / res))
            # Voice the rhythm with a realistic Arabic percussion palette (bass
            # drum, tabla, hi-hat and tambourine), ornamented, instead of a bare
            # kick+snare — this is what makes the loop sound like a real recording.
            try:
                import ornaments as _ORN
            except Exception:
                from . import ornaments as _ORN
            voiced = None
            if _ORN is not None:
                try:
                    voiced = _ORN.voiced_percussion(rhythm, ornamented=True,
                                                    texture=True)
                except Exception:
                    voiced = None
            for bar in range(bars):
                base = bar * len(pat) * cell
                if voiced:
                    for (i, drum, vel) in voiced:
                        perc.add(SCORE.Note(drum, base + i * cell,
                                            max(1, cell // 2), vel, 0.0, 9))
                else:
                    # fallback: the old plain kick/snare voicing
                    DUM, TAK = 36, 38
                    for i, sym in enumerate(pat):
                        if sym in ("D", "d"):
                            perc.add(SCORE.Note(DUM, base + i * cell, cell, 100, 0.0, 9))
                        elif sym in ("T", "t"):
                            perc.add(SCORE.Note(TAK, base + i * cell, cell, 85, 0.0, 9))
            bar_ticks = len(pat) * cell
        else:
            # no rhythm selected: a simple quarter-note click
            bar_ticks = 4 * tpq
            for bar in range(bars):
                for b in range(4):
                    perc.add(SCORE.Note(36 if b == 0 else 38,
                                        bar * bar_ticks + b * tpq, tpq // 2,
                                        100 if b == 0 else 80, 0.0, 9))
        total = bars * bar_ticks
        # --- drone track (tonic + fifth), held under the whole loop ---
        drone = score.new_track(program=48, channel=0)  # string ensemble
        drone.name = "Drone"
        for pitch, vel in ((tonic, 50), (tonic + 7, 42)):
            key = int(round(pitch))
            drone.add(SCORE.Note(max(0, min(127, key)), 0, total, vel,
                                 (pitch - key) * 100.0))
        return score

    @script(description=_("Jam along: loop the current rhythm and a drone in this maqam so you can improvise over it (press again to stop)"))
    def script_toggleJamAlong(self, gesture):
        if not V3_FEATURES_ENABLED or PLAYER is None:
            return
        # toggle off if already jamming
        jam = getattr(self, "_jamming", None)
        self._jamming = None
        if jam is not None:
            player, loop_before = jam
            # give back the looping choice the user made for their own files
            self._loop_playback = loop_before
            # something else may have replaced the jam, or silenced it
            if player is self._session_player and getattr(player, "is_playing", True):
                self._stop_session_playback()
                self._msg(_("Jam stopped."))
                return
        score = self._build_backing_score(bars=8)
        if score is None or not score.all_notes():
            self._msg(_("Could not build a backing track."))
            return
        # loop it so the user can keep playing over it
        prev_loop = getattr(self, "_loop_playback", False)
        self._loop_playback = True
        self._play_loaded_score(score, prefer_soundfont=getattr(self, 'soundfont_for_midi', True))
        self._jamming = (self._session_player, prev_loop)
        try:
            maqam = self._current_maqam_dict()
            name = NAMES.say(maqam.get("n")) if maqam else _("the maqam")
        except Exception:
            name = _("the maqam")
        self._msg(_("Jamming in {maqam}. Play over the rhythm and drone. Press the same command again to stop.").format(maqam=name))

    @script(description=_("Studio: transpose the current recording by a number of semitones and play it"))
    def script_transposeRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        # ask for an interval in semitones
        if _HAVE_GUI and wx is not None:
            def _ask():
                try:
                    dlg = wx.TextEntryDialog(
                        gui.mainFrame,
                        _("Transpose by how many semitones? (negative for down)"),
                        _("Transpose recording"), "0")
                    val = None
                    self._dialog_open = True
                    try:
                        if dlg.ShowModal() == wx.ID_OK:
                            val = dlg.GetValue()
                    finally:
                        self._dialog_open = False
                        dlg.Destroy()
                    if val is None:
                        return
                    try:
                        semis = int(val.strip())
                    except Exception:
                        self._msg(_("Please type a whole number of semitones."))
                        return
                    self._apply_transpose_and_play(score, semis)
                except Exception:
                    self._msg(_("Could not transpose."))
            try:
                wx.CallAfter(_ask)
            except Exception:
                _ask()
        else:
            self._apply_transpose_and_play(score, 2)

    def _apply_transpose_and_play(self, score, semis):
        try:
            out = TRANSFORMS.transpose(score, semis)
        except Exception:
            self._msg(_("Could not transpose."))
            return
        self._persist_edit(out)
        self._play_score_now(out)
        if self._loaded_score is not None:
            self._msg(_("Transposed {name} by {n} semitones.").format(
                name=self._loaded_score_name or _("the file"), n=semis))
        else:
            self._msg(_("Transposed by {n} semitones.").format(n=semis))

    def _persist_edit(self, score):
        """When a MIDI file is loaded, transforms edit it for real: the result
        becomes the new loaded score, so further edits build on it and the file
        the studio is working with reflects the change. (When working on the live
        recording instead, there is nothing to persist — the recording buffer is
        left intact and only the played/exported result carries the change.)"""
        if self._loaded_score is not None:
            self._loaded_score = score

    @script(description=_("Studio: retune the current recording to the current maqam (snap to quarter tones) and play it"))
    def script_retuneRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        # Snap the recording onto the current maqam's degrees, with the maqam's
        # tonic taken as the add-on's current tonic note. retune_to_maqam edits
        # the score in place and returns how many notes it moved.
        try:
            maqam_name = MAQ.MAQAMS[self.maqam]["n"]
            tonic_midi = self._current_tonic_midi(score)
        except Exception:
            maqam_name, tonic_midi = None, 60
        try:
            if maqam_name is not None:
                TRANSFORMS.retune_to_maqam(score, maqam_name, tonic_midi,
                                           intonation=self.intonation)
        except Exception:
            self._msg(_("Could not retune."))
            return
        self._persist_edit(score)
        self._play_score_now(score)
        self._msg(_("Retuned to {name}.").format(name=NAMES.say(MAQ.MAQAMS[self.maqam]["n"])))

    @script(description=_("Studio: quantize the recording (snap notes to the beat) and play it"))
    def script_quantizeRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            # snap to a sixteenth-note grid (a quarter of a beat)
            grid = max(1, int(score.ticks_per_quarter // 4))
            TRANSFORMS.quantize(score, grid, strength=1.0)
        except Exception:
            self._msg(_("Could not quantize."))
            return
        self._persist_edit(score)
        self._play_score_now(score)
        self._msg(_("Quantized to the beat."))

    @script(description=_("Studio: add a swing feel to the recording and play it"))
    def script_swingRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            grid = max(1, int(score.ticks_per_quarter // 2))   # eighth-note swing
            TRANSFORMS.swing(score, grid, amount=0.33)
        except Exception:
            self._msg(_("Could not add swing."))
            return
        self._persist_edit(score)
        self._play_score_now(score)
        self._msg(_("Added a swing feel."))

    @script(description=_("Studio: humanize the recording (subtle timing and loudness variation) and play it"))
    def script_humanizeRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            TRANSFORMS.humanize(score, time_ticks=10, velocity=6)
        except Exception:
            self._msg(_("Could not humanize."))
            return
        self._persist_edit(score)
        self._play_score_now(score)
        self._msg(_("Humanized the timing and loudness."))

    @script(description=_("Studio: add a held drone (ison) on the tonic under the recording and play it"))
    def script_addDroneToRecording(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            tonic = self._current_tonic_midi(score)
            TRANSFORMS.add_drone(score, tonic, also_fifth=True, velocity=50)
        except Exception:
            self._msg(_("Could not add a drone."))
            return
        self._persist_edit(score)
        self._play_score_now(score)
        self._msg(_("Added a drone on the tonic."))

    def _apply_transform_and_play(self, fn, success_msg, error_msg):
        """Shared helper: get the working score, run a transform on it, persist
        and play. fn takes the score and edits it in place."""
        if not V3_FEATURES_ENABLED:
            return
        if TRANSFORMS is None:
            self._msg(_("Transforms aren't available in this copy of the add-on."))
            return
        score = self._current_recording_score()
        if score is None:
            return
        try:
            fn(score)
            if hasattr(TRANSFORMS, "clamp_all"):
                TRANSFORMS.clamp_all(score)
        except Exception:
            self._msg(error_msg)
            return
        self._persist_edit(score)
        self._play_score_now(score)
        self._msg(success_msg)

    @script(description=_("Studio: make the recording smooth and connected (legato) and play it"))
    def script_legatoRecording(self, gesture):
        self._apply_transform_and_play(
            lambda s: TRANSFORMS.legato(s),
            _("Smoothed to legato."), _("Could not apply legato."))

    @script(description=_("Studio: make the recording short and detached (staccato) and play it"))
    def script_staccatoRecording(self, gesture):
        self._apply_transform_and_play(
            lambda s: TRANSFORMS.staccato(s, 0.5),
            _("Shortened to staccato."), _("Could not apply staccato."))

    @script(description=_("Studio: reverse the recording in time (retrograde) and play it"))
    def script_reverseRecording(self, gesture):
        self._apply_transform_and_play(
            lambda s: TRANSFORMS.reverse(s),
            _("Reversed."), _("Could not reverse."))

    @script(description=_("Studio: apply a crescendo (grow louder) across the recording and play it"))
    def script_crescendoRecording(self, gesture):
        self._apply_transform_and_play(
            lambda s: TRANSFORMS.crescendo(s, 40, 110),
            _("Added a crescendo."), _("Could not apply a crescendo."))

    @script(description=_("Studio: apply a diminuendo (grow softer) across the recording and play it"))
    def script_diminuendoRecording(self, gesture):
        self._apply_transform_and_play(
            lambda s: TRANSFORMS.crescendo(s, 110, 40),
            _("Added a diminuendo."), _("Could not apply a diminuendo."))

    @script(description=_("Studio: even out the loud and soft notes (compress dynamics) and play it"))
    def script_compressRecording(self, gesture):
        self._apply_transform_and_play(
            lambda s: TRANSFORMS.compress_dynamics(s, 0.5, 80),
            _("Evened out the dynamics."), _("Could not compress the dynamics."))

    @script(description=_("Studio: mirror the melody upside-down around its centre (melodic inversion) and play it"))
    def script_invertRecording(self, gesture):
        def fn(s):
            notes = s.all_notes()
            if not notes:
                return
            axis = sum(n.pitch_midi for n in notes) // max(1, len(notes))
            TRANSFORMS.invert(s, axis)
        self._apply_transform_and_play(
            fn, _("Inverted the melody."), _("Could not invert the melody."))

    @script(description=_("Studio: add a parallel harmony a third above the recording and play it"))
    def script_harmonizeRecording(self, gesture):
        def fn(s):
            # a third in the current maqam is roughly 3-4 semitones; use 4 (major
            # third) as a simple, pleasant parallel harmony
            TRANSFORMS.harmonize_parallel(s, 4, track_index=0, velocity_scale=0.75)
        self._apply_transform_and_play(
            fn, _("Added a harmony a third above."), _("Could not add a harmony."))

    @script(description=_("Studio: add a fading echo to the recording and play it"))
    def script_echoRecording(self, gesture):
        def fn(s):
            tpq = getattr(s, "ticks_per_quarter", 480)
            TRANSFORMS.echo_track(s, 0, delay_ticks=tpq // 2, repeats=3, decay=0.55)
        self._apply_transform_and_play(
            fn, _("Added an echo."), _("Could not add an echo."))

    @script(description=_("Studio: change the recording's tempo (asks for a new beats-per-minute) and play it"))
    def script_changeTempo(self, gesture):
        if not V3_FEATURES_ENABLED or TRANSFORMS is None:
            return
        score = self._current_recording_score()
        if score is None:
            return
        cur = int(score.tempos[0].bpm) if getattr(score, "tempos", None) else int(self.bpm)

        def _apply(bpm):
            try:
                TRANSFORMS.stretch_to_tempo(score, cur, bpm)
                if hasattr(TRANSFORMS, "clamp_all"):
                    TRANSFORMS.clamp_all(score)
                self._persist_edit(score)
                self._play_score_now(score)
                self._msg(_("Tempo changed to {bpm} beats per minute.").format(bpm=bpm))
            except Exception:
                self._msg(_("Could not change the tempo."))

        if _HAVE_GUI and wx is not None:
            def _ask():
                dlg = wx.TextEntryDialog(
                    gui.mainFrame,
                    _("New tempo in beats per minute (20 to 300):"),
                    _("Change tempo"), str(cur))
                val = None
                self._dialog_open = True
                try:
                    if dlg.ShowModal() == wx.ID_OK:
                        val = dlg.GetValue()
                finally:
                    self._dialog_open = False
                    dlg.Destroy()
                if val is None:
                    return
                try:
                    bpm = max(20, min(300, int(val.strip())))
                except Exception:
                    self._msg(_("Please type a whole number for the tempo."))
                    return
                _apply(bpm)
            try:
                wx.CallAfter(_ask)
            except Exception:
                _apply(cur)
        else:
            _apply(cur)

    # ================= Note editor (the ScoreEditor backbone) =================
    # A spoken, keyboard-driven note editor: move through the notes of the
    # current recording or loaded MIDI file, hear each one, and change its pitch,
    # tuning (including quarter tones), timing, length, loudness — or delete it —
    # all with undo. This turns the editing backbone into a usable feature.

    def _ensure_editor(self):
        """Create or refresh the note editor over the current working score (the
        loaded MIDI file if one is open, else the recording)."""
        if EDITOR is None:
            self._msg(_("The note editor isn't available in this copy of the add-on."))
            return None
        score = self._editor_source_score()
        # deleting the only note must leave Undo within reach
        bound = (self._editor is not None and score is not None
                 and getattr(self._editor, "score", None) is score)
        if score is None or not (bound or score.all_notes()):
            self._msg(_("There are no notes to edit yet. Record something or open a MIDI file."))
            return None
        # rebuild the editor if it isn't bound to the current score
        if self._editor is None or getattr(self._editor, "score", None) is not score:
            try:
                self._editor = EDITOR.ScoreEditor(score)
            except Exception:
                self._msg(_("Could not open the note editor."))
                return None
        return self._editor

    def _editor_source_score(self):
        """The score the editor edits in place: the loaded MIDI file if present,
        otherwise a Score built once from the recording (kept as the loaded score
        so edits persist and can be played and exported)."""
        if self._loaded_score is not None:
            return self._loaded_score
        if SCORE is None:
            return None
        if not getattr(self, "recorded", None):
            return None
        if self.recording:
            self.recording = False
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            a4 = 440.0
        try:
            score = SCORE.recording_to_score(self.recorded, gm_program=int(self.instrument),
                                             tempo_bpm=float(self.bpm), a4=a4)
        except Exception:
            return None
        if score is not None and score.all_notes():
            # keep it as the working score so edits persist and can be played
            self._loaded_score = score
            self._loaded_score_name = _("your recording")
            return score
        return None

    def _speak_note(self, note):
        """Speak a note via the editor's description (name, length, beat)."""
        ed = self._editor
        if ed is None:
            return
        try:
            self._msg(ed.describe(note))
        except Exception:
            self._msg(_("note"))

    @script(description=_("Note editor: move to the next note and read it"))
    def script_editNextNote(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        note = ed.move(1)
        if note is None:
            self._msg(_("No notes."))
            return
        self._preview_and_speak(note)

    @script(description=_("Note editor: move to the previous note and read it"))
    def script_editPrevNote(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        note = ed.move(-1)
        if note is None:
            self._msg(_("No notes."))
            return
        self._preview_and_speak(note)

    @script(description=_("Note editor: go to the first note"))
    def script_editFirstNote(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        self._preview_and_speak(ed.first())

    @script(description=_("Note editor: go to the last note"))
    def script_editLastNote(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        self._preview_and_speak(ed.last())

    def _preview_and_speak(self, note):
        """Play the note briefly (so the user hears the pitch) and speak it."""
        if note is None:
            self._msg(_("No notes."))
            return
        self._sound_note(note)
        self._speak_note(note)

    def _sound_note(self, note):
        """Let a note sound for a moment, then end it."""
        try:
            freq = self._note_to_freq(note)
            if freq:
                self._play_freq_sequence([freq], note_seconds=0.5, gap=0.0)
        except Exception:
            pass

    def _note_to_freq(self, note):
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
            semis = (note.pitch_midi - 69) + (note.cents / 100.0)
            return a4 * (2.0 ** (semis / 12.0))
        except Exception:
            return None

    @script(description=_("Note editor: raise the current note by a semitone"))
    def script_editPitchUp(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.transpose(1)
        self._persist_edit(ed.score)
        self._preview_and_speak(ed.current())

    @script(description=_("Note editor: lower the current note by a semitone"))
    def script_editPitchDown(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.transpose(-1)
        self._persist_edit(ed.score)
        self._preview_and_speak(ed.current())

    @script(description=_("Note editor: make the current note a quarter-tone flat (maqam half-flat)"))
    def script_editQuarterFlat(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.set_cents(-50.0)
        self._persist_edit(ed.score)
        self._msg(_("Quarter flat."))
        self._preview_and_speak(ed.current())

    @script(description=_("Note editor: make the current note a quarter-tone sharp"))
    def script_editQuarterSharp(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.set_cents(50.0)
        self._persist_edit(ed.score)
        self._msg(_("Quarter sharp."))
        self._preview_and_speak(ed.current())

    @script(description=_("Note editor: clear the current note's microtonal tuning (natural)"))
    def script_editNatural(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.set_cents(0.0)
        self._persist_edit(ed.score)
        self._msg(_("Natural."))
        self._preview_and_speak(ed.current())

    @script(description=_("Note editor: make the current note longer (double its length)"))
    def script_editLonger(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.scale_length(2.0)
        self._persist_edit(ed.score)
        self._msg(_("Longer."))
        self._speak_note(ed.current())

    @script(description=_("Note editor: make the current note shorter (halve its length)"))
    def script_editShorter(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.scale_length(0.5)
        self._persist_edit(ed.score)
        self._msg(_("Shorter."))
        self._speak_note(ed.current())

    @script(description=_("Note editor: louder current note"))
    def script_editLouder(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        cur = ed.current()
        if cur is None:
            self._msg(_("No notes."))
            return
        ed.select_current()
        ed.set_velocity(min(127, cur.velocity + 12))
        self._persist_edit(ed.score)
        self._msg(_("Velocity {v}.").format(v=ed.current().velocity))

    @script(description=_("Note editor: quieter current note"))
    def script_editQuieter(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        cur = ed.current()
        if cur is None:
            self._msg(_("No notes."))
            return
        ed.select_current()
        ed.set_velocity(max(1, cur.velocity - 12))
        self._persist_edit(ed.score)
        self._msg(_("Velocity {v}.").format(v=ed.current().velocity))

    @script(description=_("Note editor: nudge the current note slightly earlier"))
    def script_editNudgeEarlier(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.nudge_time(-self._edit_grid_ticks())
        self._persist_edit(ed.score)
        self._msg(_("Earlier."))
        self._speak_note(ed.current())

    @script(description=_("Note editor: nudge the current note slightly later"))
    def script_editNudgeLater(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        ed.select_current()
        ed.nudge_time(self._edit_grid_ticks())
        self._persist_edit(ed.score)
        self._msg(_("Later."))
        self._speak_note(ed.current())

    def _edit_grid_ticks(self):
        """The nudge/insert grid in ticks, from the chosen grid setting."""
        grids = _EDIT_GRIDS
        idx = max(0, min(len(grids) - 1, getattr(self, "_editor_grid_index", 2)))
        frac = grids[idx][1]
        tpq = 480
        if self._editor is not None and getattr(self._editor, "tpq", None):
            tpq = self._editor.tpq
        return max(1, int(round(tpq * 4 * frac)))

    @script(description=_("Note editor: cycle the editing grid (whole, half, quarter, eighth, sixteenth)"))
    def script_editCycleGrid(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        self._editor_grid_index = (getattr(self, "_editor_grid_index", 2) + 1) % len(_EDIT_GRIDS)
        self._msg(_("Grid: {name}.").format(name=_EDIT_GRIDS[self._editor_grid_index][0]))

    @script(description=_("Note editor: delete the current note"))
    def script_editDeleteNote(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        if ed.current() is None:
            self._msg(_("No notes."))
            return
        ed.select_current()
        ed.delete_selected()
        self._persist_edit(ed.score)
        self._msg(_("Deleted."))
        cur = ed.current()
        if cur is not None:
            self._speak_note(cur)

    @script(description=_("Note editor: insert a note at the current note's position using the current maqam tonic"))
    def script_editInsertNote(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        cur = ed.current()
        start = cur.start if cur is not None else 0
        dur = self._edit_grid_ticks()
        pitch = self._current_tonic_midi(ed.score)
        try:
            ed.insert_note(pitch, start, dur, velocity=90)
        except Exception:
            self._msg(_("Could not insert a note."))
            return
        self._persist_edit(ed.score)
        self._msg(_("Inserted."))
        self._preview_and_speak(ed.current())

    @script(description=_("Note editor: undo the last edit"))
    def script_editUndo(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        if ed.undo():
            self._persist_edit(ed.score)
            self._msg(_("Undone."))
            self._speak_note(ed.current())
        else:
            self._msg(_("Nothing to undo."))

    @script(description=_("Note editor: redo the last undone edit"))
    def script_editRedo(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        if ed.redo():
            self._persist_edit(ed.score)
            self._msg(_("Redone."))
            self._speak_note(ed.current())
        else:
            self._msg(_("Nothing to redo."))

    @script(description=_("Note editor: say where you are (note number out of how many) and the note"))
    def script_editWhereAmI(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        ed = self._ensure_editor()
        if ed is None:
            return
        notes = ed.notes()
        if not notes:
            self._msg(_("No notes."))
            return
        pos = ed.cursor + 1
        total = len(notes)
        desc = ""
        try:
            desc = ed.describe(ed.current())
        except Exception:
            pass
        self._msg(_("Note {pos} of {total}: {desc}").format(pos=pos, total=total, desc=desc))

    # ============== sub-windows with their own isolated keymaps ==============
    # These open the heavier tools in a dedicated window. While the window has
    # focus it owns the keyboard, so it uses plain single keys (no NVDA chords),
    # which keeps the main add-on's shortcut space uncrowded.

    @script(description=_("Open the note editor in its own window (single-key editing, Escape to close)"))
    def script_openNoteEditorWindow(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if EDITORWINDOW is None or not _HAVE_GUI:
            self._msg(_("The note editor window isn't available in this copy of the add-on."))
            return
        ed = self._ensure_editor()
        if ed is None:
            return

        host = _NoteEditorHost(self)

        def _open():
            try:
                dlg = EDITORWINDOW.NoteEditorWindow(gui.mainFrame, ed, host)
                gui.mainFrame.prePopup()
                dlg.Show()
            except Exception:
                self._msg(_("Could not open the note editor window."))
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    @script(description=_("Open the right window for the loaded file: MIDI tools for a MIDI file, the note editor for MusicXML or ABC (single-key controls, Escape to close)"))
    def script_openMidiToolsWindow(self, gesture):
        if not V3_FEATURES_ENABLED:
            return
        if EDITORWINDOW is None or not _HAVE_GUI:
            self._msg(_("The tool windows aren't available in this copy of the add-on."))
            return
        if self._loaded_score is None:
            self._msg(_("Open a file first with NVDA+Alt+O."))
            return
        # Choose the window by what was loaded: a MIDI file opens the MIDI tools
        # window (transpose, retune, per-track operations, file browsing); a
        # notation file (MusicXML or ABC) opens the note editor, which is the
        # natural place to edit notated music note by note.
        kind = getattr(self, "_loaded_kind", "midi")
        if kind in ("musicxml", "abc"):
            self.script_openNoteEditorWindow(gesture)
            return

        host = _MidiToolsHost(self)

        def _open():
            try:
                dlg = EDITORWINDOW.MidiToolsWindow(gui.mainFrame, host)
                gui.mainFrame.prePopup()
                dlg.Show()
            except Exception:
                self._msg(_("Could not open the MIDI tools window."))
        try:
            wx.CallAfter(_open)
        except Exception:
            _open()

    def _current_tonic_midi(self, score=None):
        """The MIDI note number to treat as the maqam's tonic for transforms.
        The recording already carries absolute pitches, so we take the lowest
        note of the recording as the tonic root (maqam scales are built upward
        from the tonic); failing that, middle C."""
        try:
            if score is not None:
                lowest = None
                for tr in score.tracks:
                    if getattr(tr, "is_percussion", False):
                        continue        # drum numbers are not pitches
                    for n in tr.notes:
                        if lowest is None or n.pitch_midi < lowest:
                            lowest = n.pitch_midi
                if lowest is not None:
                    return int(lowest)
        except Exception:
            pass
        return 60

    def _play_score_now(self, score):
        """Play a Score through whichever engine is active (used by the transform
        and mix commands so the result is heard immediately). Multi-instrument
        scores play multi-timbrally."""
        if PLAYER is None:
            return
        self._play_loaded_score(score)

    @script(description=_("Select the previous saved recording"))
    def script_prevSavedRecording(self, gesture):
        self._browse_saved(-1)

    @script(description=_("Load the selected saved recording"))
    def script_loadRecording(self, gesture):
        self._load_selected_recording()

    @script(description=_("Delete the selected saved recording"))
    def script_deleteSavedRecording(self, gesture):
        self._delete_selected_recording()

    @script(description=_("Reset transpose to zero"))
    def script_resetTranspose(self, gesture):
        self.transpose = 0
        self._msg(_("Transpose zero"))

    @script(description=_("Announce the current jins (lower and upper)"))
    def script_announceJins(self, gesture):
        m = MAQ.MAQAMS[self.maqam]
        if "lower" not in m:
            self._msg(_("{name} has fixed jins").format(name=NAMES.say(m["n"])))
            return
        self._announce_jins()

    @script(description=_("Announce the current instrument"))
    def script_announceInstrument(self, gesture):
        self._msg(self._current_instrument_name())

    @script(description=_("Announce the current rhythm"))
    def script_announceRhythm(self, gesture):
        state = _("on") if self.iqa_on else _("off")
        self._msg(_("Rhythm {n}, {state}").format(n=self._rhythm_name(), state=state))

    @script(description=_("Jump to the first maqam (Rast)"))
    def script_firstMaqam(self, gesture):
        self._select_maqam(0)

    @script(description=_("Reset everything to defaults"))
    def script_resetAll(self, gesture):
        self._stop_everything()
        self.maqam = 0
        self.instrument = 0
        self.transpose = 0
        self.octave_shift = 0
        self.cur_lower = self.cur_upper = self.cur_join = None
        self.no_sustain = False
        self.hold_pedal = False
        self.bpm = 100
        self.iqa_index = 0
        self._style = None
        self._sfz_active = False
        self._use_intonation("24tet", say=False)
        self._msg(_("Reset to Rast, Qanun, defaults"))

    @script(description=_("Save the current setup (maqam, jins, instrument, tempo) as preset 1"))
    def script_savePreset1(self, gesture):
        self._save_preset(1)

    @script(description=_("Save the current setup as preset 2"))
    def script_savePreset2(self, gesture):
        self._save_preset(2)

    @script(description=_("Save the current setup as preset 3"))
    def script_savePreset3(self, gesture):
        self._save_preset(3)

    @script(description=_("Recall preset 1"))
    def script_loadPreset1(self, gesture):
        self._load_preset(1)

    @script(description=_("Recall preset 2"))
    def script_loadPreset2(self, gesture):
        self._load_preset(2)

    @script(description=_("Recall preset 3"))
    def script_loadPreset3(self, gesture):
        self._load_preset(3)

    def _save_preset(self, slot):
        """Store the current musical setup in a numbered slot, so a favourite
        maqam/jins/instrument/tempo can be brought back in one keypress. Handy
        for teaching, where the same setups recur."""
        import json
        data = {
            "maqam": self.maqam,
            "instrument": self.instrument,
            "sf_program": getattr(self, "sf_program", 0),
            "transpose": self.transpose,
            "lower": self.cur_lower, "upper": self.cur_upper, "join": self.cur_join,
            "bpm": self.bpm, "iqa": self.iqa_index,
        }
        try:
            config.conf[CONFIG_SECTION]["preset%d" % slot] = json.dumps(data)
            name = MAQ.MAQAMS[self.maqam]["n"]
            self._msg(_("Saved preset {n}: {maqam}").format(n=slot, maqam=NAMES.say(name)))
        except Exception:
            self._msg(_("Could not save the preset"))

    def _load_preset(self, slot):
        import json
        raw = config.conf[CONFIG_SECTION].get("preset%d" % slot, "")
        if not raw:
            self._msg(_("Preset {n} is empty").format(n=slot))
            return
        try:
            data = dict(json.loads(raw))
        except Exception:
            self._msg(_("Preset {n} is empty").format(n=slot))
            return
        def number(key, default, lo, hi):
            try:
                return max(lo, min(hi, int(data.get(key, default))))
            except (TypeError, ValueError):
                return default
        self._stop_everything()
        self.maqam = number("maqam", 0, 0, len(MAQ.MAQAMS) - 1)
        self.transpose = number("transpose", 0, -24, 24)
        self.cur_lower = data.get("lower")
        self.cur_upper = data.get("upper")
        self.cur_join = data.get("join")
        self.bpm = number("bpm", 100, 40, 240)
        self.iqa_index = number("iqa", 0, 0, len(IQ.IQAAT) - 1)
        # instrument depends on engine
        if getattr(self, "_sf_active", False):
            self.sf_program = number("sf_program", 0, 0, 127)
            try:
                self.sf_engine.set_program(self.sf_program)
            except Exception:
                pass
        else:
            self.instrument = number("instrument", 0, 0, len(SYNTH.INSTRUMENTS) - 1)
        name = MAQ.MAQAMS[self.maqam]["n"]
        self._msg(_("Preset {n}: {maqam}").format(n=slot, maqam=NAMES.say(name)))

    @script(description=_("Speak the keyboard help summary"))
    def script_help(self, gesture):
        self._msg(_(
            "Maqam keyboard. NVDA shift P toggles play. "
            "Letter rows play; shift is flat, alt is half-flat. "
            "Number keys pick maqam. "
            "NVDA shift arrows change maqam and instrument. "
            "NVDA control arrows build jins. "
            "Space stops sound, escape exits. "
            "Find all commands in NVDA Input Gestures, Maqamusic category."))

    @script(description=_("Test the sound and report which audio engine is active"))
    def script_testSound(self, gesture):
        # report which audio path is in use, then play a clear test note
        engine = _("real-time mixer") if getattr(self.synth, "_use_mixer", False) \
            else _("simple player")
        has_winmm = getattr(self.synth, "_winmm", None) is not None
        if not has_winmm and not getattr(self.synth, "_use_mixer", False):
            self._msg(_("No audio output is available on this system."))
            return
        self._msg(_("Playing a test note using the {engine}.").format(engine=engine))
        try:
            # a clear middle-register note on the current instrument
            self.synth.play(self.instrument, 330.0)
        except Exception:
            self._msg(_("The test note could not be played."))

    # ---------- selection helpers ----------

    def _release_all_held(self):
        """Stop any continuous looping tones currently held (e.g. before a
        maqam/instrument change) so nothing gets stuck ringing."""
        for sc, handle in list(self._active_voices.items()):
            if handle is None:
                continue
            tag = handle[0] if isinstance(handle, tuple) and handle else None
            try:
                if tag == "vst":
                    handle[3].note_off(handle[1], handle[2],
                                       voice=handle[4] if len(handle) > 4 else None)
                elif tag == "sfz":
                    if handle[1] is not None and self.sfz_engine is not None:
                        self.sfz_engine.note_off(handle[1])
                elif tag == "sf":
                    if handle[1] is not None and self.sf_engine is not None:
                        self.sf_engine.note_off(handle[1])
                else:
                    self.synth.release(handle)
            except Exception:
                pass
        self._active_voices.clear()

    def _select_maqam(self, i):
        self._release_all_held()
        n = len(MAQ.MAQAMS)
        if getattr(self, "wrap_selection", True):
            self.maqam = i % n
        else:
            self.maqam = max(0, min(n - 1, i))
        self.cur_lower = None
        self.cur_upper = None
        self.cur_join = None
        if self.drone_on:          # retune the ison to the new tonic
            self._start_drone()
        m = MAQ.MAQAMS[self.maqam]
        # optional short confirming beep when the maqam changes
        if _cfg("beepOnMaqamChange", False):
            try:
                import tones
                tones.beep(660, 60)
            except Exception:
                pass
        # terser read-out just names the maqam; the fuller one adds the tonic
        if _cfg("highContrastReadout", False):
            self._msg(NAMES.say(m["n"]))
        else:
            q = _(", quarter tone") if m.get("q") else ""
            self._msg(_("{name}, tonic {tonic}{q}").format(
                name=NAMES.say(m["n"]), tonic=NAMES.note(m["tonic"]), q=q))

    def _announce_instrument(self, text):
        """Speak an instrument name, optionally interrupting any speech in
        progress. Interrupting makes rapid cycling through instruments feel
        snappy — each new name replaces the last instead of queueing."""
        try:
            if getattr(self, "instrument_speech_interrupt", True):
                import speech
                speech.cancelSpeech()
        except Exception:
            pass
        self._msg(text)

    def _select_instrument(self, i):
        self._release_all_held()
        # choosing one of our instruments means playing it: a loaded SFZ or VST
        # would otherwise keep the keys while another name is announced
        self._sfz_active = False
        self._vst_as_instrument = False
        if getattr(self, "_sf_active", False) and self.sf_engine is not None and SF_ENGINE is not None:
            # SoundFont engine: cycle all 128 General MIDI instruments.
            prog = i % 128
            self.sf_program = prog
            try:
                self.sf_engine.set_program(prog)
                config.conf[CONFIG_SECTION]["soundfontProgram"] = prog
            except Exception:
                pass
            self._announce_instrument(NAMES.say(SF_ENGINE.GM_NAMES[prog]))
            f = MAQ.freq_for(MAQ.MAQAMS[self.maqam], 0, 1, self.transpose, 0, self.cur_lower,
                             self.cur_upper, self.cur_join, self.intonation)
            h = self.sf_engine.note_on(f)
            # let the preview note ring briefly then release
            if h is not None:
                def _rel():
                    time.sleep(0.5)
                    try:
                        self.sf_engine.note_off(h)
                    except Exception:
                        pass
                threading.Thread(target=_rel, daemon=True).start()
            return
        n = len(SYNTH.INSTRUMENTS)
        if getattr(self, "wrap_selection", True):
            self.instrument = i % n
        else:
            self.instrument = max(0, min(n - 1, i))
        inst = SYNTH.INSTRUMENTS[self.instrument]
        self._announce_instrument(NAMES.say(inst["n"]))
        f = MAQ.freq_for(MAQ.MAQAMS[self.maqam], 0, 1, self.transpose, 0, self.cur_lower,
                         self.cur_upper, self.cur_join, self.intonation)
        self.synth.play(self.instrument, f)

    def _cycle_upper(self, direction):
        m = MAQ.MAQAMS[self.maqam]
        if "upper" not in m:
            self._msg(_("This maqam's jins are fixed"))
            return
        join = self.cur_join if self.cur_join is not None else m["join"]
        # the Sikah family joins at its 3rd degree (350) and cycles a special
        # set of upper pentachords that change it to Sikah/Huzam/Iraq/Bastanigar.
        if join == 350:
            choices = MAQ.UPPER_CHOICES_SIKAH
        elif join >= 700:
            choices = MAQ.UPPER_CHOICES_5
        else:
            choices = MAQ.UPPER_CHOICES_4
        cur = self.cur_upper or m["upper"]
        idx = choices.index(cur) if cur in choices else 0
        idx = (idx + direction) % len(choices)
        self.cur_upper = choices[idx]
        self._announce_jins()

    def _cycle_lower(self, direction):
        m = MAQ.MAQAMS[self.maqam]
        if "lower" not in m:
            self._msg(_("This maqam's jins are fixed"))
            return
        join = self.cur_join if self.cur_join is not None else m["join"]
        # the Sikah family keeps its Sikah trichord fixed; only the upper jins
        # changes the maqam, so the lower is not cycled here.
        if join == 350 or (self.cur_lower or m["lower"]) == "SikahTri":
            self._msg(_("In the Sikah family, change the upper jins to switch maqam"))
            return
        choices = MAQ.LOWER_CHOICES_5 if join >= 700 else MAQ.LOWER_CHOICES_4
        cur = self.cur_lower or m["lower"]
        idx = choices.index(cur) if cur in choices else 0
        idx = (idx + direction) % len(choices)
        self.cur_lower = choices[idx]
        self._announce_jins()

    def _announce_jins(self):
        m = MAQ.MAQAMS[self.maqam]
        name = MAQ.active_name(m, self.cur_lower, self.cur_upper, self.cur_join)
        lname = self.cur_lower or m.get("lower", "")
        uname = (self.cur_upper or m.get("upper", "")).replace("Tri", "")
        self._msg(_("{name}: {lower} plus {upper}").format(
            name=NAMES.say(name), lower=NAMES.say(lname), upper=NAMES.say(uname)))

    def _announce_state(self):
        m = MAQ.MAQAMS[self.maqam]
        name = MAQ.active_name(m, self.cur_lower, self.cur_upper, self.cur_join)
        parts = [NAMES.say(name), _("tonic {t}").format(t=NAMES.note(m["tonic"])),
                 NAMES.say(SYNTH.INSTRUMENTS[self.instrument]["n"])]
        if self.transpose:
            n = ("+%d" % self.transpose) if self.transpose > 0 else str(self.transpose)
            parts.append(_("transpose {n}").format(n=n))
        if self.intonation != "24tet":
            # Translators: part of "where am I": whose quarter tones are played
            parts.append(_("intonation {name}").format(name=MAQ.intonation_name(self.intonation)))
        if self.iqa_on:
            parts.append(_("rhythm {r}").format(r=self._rhythm_name()))
        self._msg(self._listed(parts))

    # ---------- rhythm engine ----------

    def _select_iqa(self, i):
        self.iqa_index = i % len(IQ.IQAAT)
        self._style = None          # choosing a rhythm puts the style away
        self._msg(_("Rhythm {n}").format(n=NAMES.say(IQ.IQAAT[self.iqa_index]["n"])))
        if self.iqa_on:
            self._restart_iqa()

    def _toggle_iqa(self):
        self.iqa_on = not self.iqa_on
        if self.iqa_on:
            self._start_iqa()
            self._msg(_("Rhythm {n} on").format(n=self._rhythm_name()))
        else:
            self.iqa_stop.set()
            self._msg(_("Rhythm off"))

    @staticmethod
    def _wait_beat(stop, due, interval):
        """Wait until `due` (time.perf_counter), or until stop. Returns when the
        next beat is due. Counting from the plan and not from now is what keeps
        the tempo: the time spent playing a hit must not lengthen the beat."""
        while not stop.is_set():
            left = due - time.perf_counter()
            if left <= 0:
                break
            if left > 0.03:
                stop.wait(left - 0.02)
            else:
                time.sleep(min(left, 0.002))
        now = time.perf_counter()
        # after a long pause (the computer slept) start afresh instead of racing
        return due + interval if now - due < interval else now + interval

    def _start_iqa(self):
        # each thread gets its own stop signal, so an old one can never be
        # brought back to life by the new one's start
        self.iqa_stop.set()
        self.iqa_stop = stop = threading.Event()
        self._style_running = None
        if self._style is not None:
            style, parts = self._style, self._style_parts

            def begin():
                # On a thread: the SoundFont may have to be loaded first.
                player = self._style_player(style, parts, stop, on_end=self._style_over)
                if self.iqa_stop is stop and not stop.is_set():
                    self._style_running = player
                    if not player.start():
                        self._style_over(player)
            self._in_background(begin, _("Could not play that style."))
            return
        self.iqa_thread = threading.Thread(target=self._iqa_loop, args=(stop,))
        self.iqa_thread.daemon = True
        self.iqa_thread.start()

    def _restart_iqa(self):
        self._start_iqa()

    def _iqa_loop(self, stop):
        step = 0
        due = time.perf_counter()
        # GM percussion KEYS for the Dum (deep bass drum) and the Tak (a crisp
        # rim/woodblock). On the SoundFont engine these play the real drum kit
        # (bank 128) via play_drum; on the built-in engine they use the same
        # synthesised one-shot drums (player._DRUM_SYNTH) that MIDI files use, so
        # the rhythm sounds like a real hand drum, not a plain beep.
        DUM_KEY = 36   # GM Bass Drum 1 (the "dum")
        TAK_KEY = 37   # GM Side Stick / rim (the "tak")
        TAK_SOFT_KEY = 37
        # built-in synth fallback when the real GM kit isn't present
        drum = PLAYER._DRUM_SYNTH if PLAYER is not None else {}
        ddef = PLAYER._DRUM_SYNTH_DEFAULT if PLAYER is not None else (250.0, [1], 0.12, 0.6, 0.6)

        def hit_builtin(key, gain):
            freq, partials, decay, noise, amp = drum.get(key, ddef)
            try:
                self.synth.play_tone(freq, partials=list(partials), decay=decay,
                                     sustain=False, amp=amp * gain, loop=False,
                                     attack=0.001)
            except Exception:
                pass

        while not stop.is_set():
            iq = IQ.IQAAT[self.iqa_index]
            # use the ornamented (filled) pattern when the user has turned
            # ornaments on; it keeps every Dum and Tak but adds soft taps, so the
            # rhythm sounds like a real player decorating the wazn.
            if getattr(self, "rhythm_ornaments", False) and ORNAMENTS is not None:
                pat = ORNAMENTS.ornamented_pattern(iq)
            else:
                pat = iq["pat"]
            tok = pat[step % len(pat)]
            rv = getattr(self, "rhythm_volume", 0.7)
            use_sf = getattr(self, "_sf_active", False) and self.sf_engine is not None
            if tok == "D":
                if use_sf:
                    if self.sf_engine.play_drum(DUM_KEY, velocity=int(100 * rv) + 20) is None:
                        self.sf_engine.play_perc(IQ.DUM_FREQ, 116, velocity=int(90 * rv) + 20)
                else:
                    hit_builtin(DUM_KEY, rv * 1.0)
            elif tok == "T":
                if use_sf:
                    if self.sf_engine.play_drum(TAK_KEY, velocity=int(95 * rv) + 20) is None:
                        self.sf_engine.play_perc(IQ.TAK_FREQ, 115, velocity=int(85 * rv) + 20)
                else:
                    hit_builtin(TAK_KEY, rv * 1.0)
            elif tok == "t":
                if use_sf:
                    if self.sf_engine.play_drum(TAK_SOFT_KEY, velocity=int(60 * rv) + 15) is None:
                        self.sf_engine.play_perc(IQ.TAK_FREQ, 115, velocity=int(55 * rv) + 15)
                else:
                    hit_builtin(TAK_SOFT_KEY, rv * 0.6)
            step += 1
            # One beat = one quarter note. "res" is the number of pattern cells
            # per WHOLE note, so cells per beat = res/4: res:4 -> 1 (quarter
            # pulses), res:8 -> 2 (eighths), res:16 -> 4 (sixteenths). The old
            # code only recognised 8 and 16, so any rhythm written with one token
            # per beat played at DOUBLE speed — half its proper cycle — which is
            # what made the 9/8, 10/8 and similar cycles come out wrong.
            res = iq.get("res", 8)
            per_beat = max(1, int(res) // 4)
            interval = (60.0 / max(40, self.bpm)) / per_beat
            if step == 1:
                due += interval
            due = self._wait_beat(stop, due, interval)

    # ---------- drone (ison) ----------

    def _tonic_freq(self):
        m = MAQ.MAQAMS[self.maqam]
        base = MAQ.NOTE_FREQ.get(m["tonic"], 261.63) * MAQ._TUNING_FACTOR
        base *= 2 ** (self.transpose / 12.0)
        base *= 2 ** (MAQ.tonic_offset(m, self.intonation) / 1200.0)  # half-flat tonics
        base /= 4.0  # low ison, two octaves below
        return base

    def _toggle_drone(self):
        self.drone_on = not self.drone_on
        if self.drone_on:
            self._start_drone()
            self._msg(_("Drone on"))
        else:
            self._stop_drone()
            self._msg(_("Drone off"))

    def _start_drone(self):
        # Continuous looping voice(s) that play until the drone is turned off — a
        # true sustained ison, not re-struck. Which notes sound (tonic, fifth, or
        # both) follows the "what the drone plays" setting.
        self._stop_drone()  # clear any previous
        f = self._tonic_freq()
        dv = getattr(self, "drone_volume", 0.7)
        mode = _cfg("droneNote", "tonic")
        want_tonic = mode in ("tonic", "tonic+fifth")
        want_fifth = mode in ("fifth", "tonic+fifth")
        if getattr(self, "_sf_active", False) and self.sf_engine is not None:
            # SoundFont drone: hold the chosen notes as sustained SF notes using
            # the current instrument, so the drone matches the engine.
            hs = []
            if want_tonic:
                hs.append(self.sf_engine.note_on(f, velocity=int(80 * dv) + 20))
            if want_fifth:
                hs.append(self.sf_engine.note_on(f * 1.5, velocity=int(60 * dv) + 15))
            self._drone_voices = [("sf", h) for h in hs if h is not None]
            # the drone must NOT move when the pitch wheel bends a played note, so
            # flag its voices to ignore pitch bend.
            for h in hs:
                if h is not None:
                    try:
                        self.sf_engine.set_handle_no_bend(h)
                    except Exception:
                        pass
            if self._drone_voices:
                return
        hs = []
        if want_tonic:
            hs.append(self.synth.play_tone(f, partials=[1, 0.5, 0.33, 0.2], decay=2.2,
                                           sustain=True, amp=0.16 * dv * 1.43, loop=True,
                                           attack=0.20, breath=True))
        if want_fifth:
            hs.append(self.synth.play_tone(f * 1.5, partials=[1, 0.4, 0.2], decay=2.2,
                                           sustain=True, amp=0.10 * dv * 1.43, loop=True,
                                           attack=0.20, breath=True))
        self._drone_voices = [h for h in hs if h is not None]
        # flag the built-in drone voices so the pitch wheel leaves them alone
        for h in self._drone_voices:
            try:
                h.no_bend = True
            except Exception:
                pass
        # if the mixer isn't available (fallback player), fall back to the old
        # re-strike thread so the drone still sounds
        if not self._drone_voices:
            self.drone_stop = stop = threading.Event()
            self.drone_thread = threading.Thread(target=self._drone_loop, args=(stop,))
            self.drone_thread.daemon = True
            self.drone_thread.start()

    def _stop_drone(self):
        # release continuous voices (built-in handles, or SF-tagged tuples)
        for h in getattr(self, "_drone_voices", []):
            try:
                if isinstance(h, tuple) and len(h) == 2 and h[0] == "sf":
                    if h[1] is not None and self.sf_engine is not None:
                        self.sf_engine.note_off(h[1])
                else:
                    self.synth.release(h)
            except Exception:
                pass
        self._drone_voices = []
        # stop the fallback thread if it was used
        self.drone_stop.set()

    def _drone_loop(self, stop):
        # fallback only (no mixer): re-strike a long sustained tonic so it
        # sounds roughly continuous.
        while not stop.is_set():
            f = self._tonic_freq()
            self.synth.play_tone(f, partials=[1, 0.5, 0.33, 0.2], decay=2.2,
                                 sustain=True, amp=0.16)
            self.synth.play_tone(f * 1.5, partials=[1, 0.4, 0.2], decay=2.2,
                                 sustain=True, amp=0.10)
            stop.wait(1.8)

    # ---------- metronome ----------

    def _toggle_metro(self):
        self.metro_on = not self.metro_on
        if self.metro_on:
            self.metro_stop.set()
            self.metro_stop = stop = threading.Event()
            self.metro_thread = threading.Thread(target=self._metro_loop, args=(stop,))
            self.metro_thread.daemon = True
            self.metro_thread.start()
            self._msg(_("Metronome on"))
        else:
            self.metro_stop.set()
            self._msg(_("Metronome off"))

    def _metro_loop(self, stop):
        beat = 0
        due = time.perf_counter()
        GM_CLICK = 115  # Woodblock for the metronome through the SoundFont engine
        while not stop.is_set():
            cvol = int(_cfg("clickVolume", 60)) / 100.0
            use_sf = getattr(self, "_sf_active", False) and self.sf_engine is not None
            accent = (beat % 4 == 0)
            if cvol <= 0.0:
                pass  # click muted
            elif use_sf:
                # higher note + harder hit on the accented beat, scaled by volume
                self.sf_engine.play_perc(1320.0 if accent else 990.0, GM_CLICK,
                                         velocity=int((110 if accent else 80) * cvol))
            else:
                if accent:
                    self.synth.play_tone(1320.0, partials=[1], decay=0.06, amp=0.25 * cvol)
                else:
                    self.synth.play_tone(880.0, partials=[1], decay=0.05, amp=0.18 * cvol)
            beat += 1
            interval = 60.0 / max(40, self.bpm)
            if beat == 1:
                due += interval
            due = self._wait_beat(stop, due, interval)

    # ---------- scale announcer ----------

    def _announce_scale(self):
        m = MAQ.MAQAMS[self.maqam]
        degs = MAQ.active_degrees(m, self.cur_lower, self.cur_upper, self.cur_join)
        names = []
        for step in range(len(degs)):
            names.append(MAQ.spoken_note(m, step, self.transpose, 0,
                                         self.cur_lower, self.cur_upper, self.cur_join))
        self._msg(self._listed(names))

    def _scale_freq(self, step):
        """Frequency of a scale degree (0-based) in a comfortable register."""
        m = MAQ.MAQAMS[self.maqam]
        degs = MAQ.tuned_degrees(m, self.intonation, self.cur_lower, self.cur_upper,
                                 self.cur_join)
        n = len(degs)
        octave = step // n
        deg = step % n
        base = MAQ.NOTE_FREQ.get(m["tonic"], 261.63) * MAQ._TUNING_FACTOR
        base *= 2 ** (self.transpose / 12.0)
        base *= 2 ** (MAQ.tonic_offset(m, self.intonation) / 1200.0)
        cents = degs[deg] + octave * 1200
        return base * (2 ** (cents / 1200.0))

    def _play_scale_demo(self):
        """Play the maqam ascending then descending, as a learning aid."""
        self._msg(_("Scale"))
        t = threading.Thread(target=self._scale_demo_loop)
        t.daemon = True
        t.start()

    def _scale_demo_loop(self):
        m = MAQ.MAQAMS[self.maqam]
        degs = MAQ.active_degrees(m, self.cur_lower, self.cur_upper, self.cur_join)
        n = len(degs)
        seq = list(range(n + 1)) + list(range(n - 1, -1, -1))  # up an octave then down
        step_time = 60.0 / max(40, self.bpm) / 2.0
        speak = getattr(self, "scale_speak", True)
        for s in seq:
            if not self.play_mode:
                break
            self.synth.play(self.instrument, self._scale_freq(s))
            if speak:
                # announce the degree name (without interrupting the tone)
                spoken = MAQ.spoken_note(m, s % n, self.transpose, 0,
                                         self.cur_lower, self.cur_upper, self.cur_join)
                self._msg(spoken.split(",")[0])
            time.sleep(step_time)

    def _sayr_demo_loop(self):
        """Play a short characteristic phrase (sayr) that traces the typical
        melodic path of the maqam: settle on the tonic, rise through the lower
        jins, lean on the dominant (the join degree), reach toward the octave,
        then fall back and resolve to the tonic. This conveys the maqam's
        character far better than a plain scale."""
        m = MAQ.MAQAMS[self.maqam]
        degs = MAQ.active_degrees(m, self.cur_lower, self.cur_upper, self.cur_join)
        n = len(degs)
        # a musical contour expressed as scale-degree indices (0 = tonic)
        # rooted phrases differ slightly for 7-note scales; clamp to range.
        contour = [0, 1, 0, 1, 2, 1, 2, 3, 2, 3, 4, 3, 4, 5, 4, 6, n, 6, 5, 4, 2, 1, 0]
        contour = [d for d in contour if d <= n]
        beat = 60.0 / max(40, self.bpm) / 2.0
        # give the phrase a little rhythmic life: lengthen the resting points
        self._msg(_("Phrase for {name}").format(name=NAMES.say(m["n"])))
        for i, d in enumerate(contour):
            if not self.play_mode:
                break
            self.synth.play(self.instrument, self._scale_freq(d))
            # hold the tonic, dominant and final a touch longer
            dur = beat * (1.8 if d in (0, 4) and (i == 0 or i == len(contour) - 1) else 1.0)
            time.sleep(dur)

    def _playback_loop(self):
        """Replay recorded notes with their original timing."""
        rec = list(self.recorded)
        last = 0.0
        for (t_off, inst, freq) in rec:
            if not self.play_mode:
                break
            wait = t_off - last
            if wait > 0:
                time.sleep(min(wait, 5.0))
            last = t_off
            if isinstance(freq, (tuple, list)):     # a Percussion Kit hit
                self.synth.play_drum(freq[1])
            else:
                self.synth.play(inst, freq)
        # done

    # ---------- saved recordings ----------

    def _save_recording(self):
        """Write the current recording to a numbered JSON file. Returns the
        display name, or None on failure."""
        d = _recordings_dir()
        # find the next free slot number
        existing = self._list_saved()
        nums = []
        for fn in existing:
            base = os.path.splitext(fn)[0]
            if base.startswith("rec"):
                try:
                    nums.append(int(base[3:]))
                except ValueError:
                    pass
        num = (max(nums) + 1) if nums else 1
        fname = "rec%d.json" % num
        path = os.path.join(d, fname)
        data = {
            "maqam": MAQ.MAQAMS[self.maqam]["n"],
            # a Percussion Kit hit is ("drum", key) where a note has a frequency
            "notes": [[round(t, 3), i,
                       list(f) if isinstance(f, (tuple, list)) else round(f, 3)]
                      for (t, i, f) in self.recorded],
        }
        try:
            with open(path + ".tmp", "w") as fp:
                json.dump(data, fp)
            os.replace(path + ".tmp", path)
        except Exception:
            return None
        # refresh browse list and point at the new file
        self._saved_files = self._list_saved()
        try:
            self._saved_index = self._saved_files.index(fname)
        except ValueError:
            self._saved_index = 0
        return "recording %d" % num

    def _list_saved(self):
        d = _recordings_dir()
        try:
            files = [f for f in os.listdir(d) if f.endswith(".json")]
        except Exception:
            files = []

        def order(fn):
            # recording 10 comes after recording 9, not after recording 1
            digits = "".join(c for c in fn if c.isdigit())
            return (int(digits) if digits else 0, fn)
        files.sort(key=order)
        return files

    def _browse_saved(self, direction):
        self._saved_files = self._list_saved()
        if not self._saved_files:
            self._msg(_("No saved recordings"))
            return
        self._saved_index = (self._saved_index + direction) % len(self._saved_files)
        fname = self._saved_files[self._saved_index]
        num = os.path.splitext(fname)[0].replace("rec", "")
        # announce name and how many notes / which maqam, if readable
        info = ""
        try:
            with open(os.path.join(_recordings_dir(), fname)) as fp:
                data = json.load(fp)
            info = _(", {n} notes, {maqam}").format(
                n=len(data.get("notes", [])), maqam=data.get("maqam", ""))
        except Exception:
            pass
        self._msg(_("Recording {num}{info}").format(num=num, info=info))

    def _load_selected_recording(self):
        self._saved_files = self._list_saved()
        if not self._saved_files:
            self._msg(_("No saved recordings"))
            return
        if self._saved_index >= len(self._saved_files):
            self._saved_index = 0
        fname = self._saved_files[self._saved_index]
        try:
            with open(os.path.join(_recordings_dir(), fname)) as fp:
                data = json.load(fp)
            self.recorded = [
                (float(t), int(i),
                 ("drum", int(f[1])) if isinstance(f, list) else float(f))
                for (t, i, f) in data.get("notes", [])]
        except Exception:
            self._msg(_("Could not load the recording"))
            return
        num = os.path.splitext(fname)[0].replace("rec", "")
        self._msg(_("Loaded recording {num}, {n} notes. Press play to hear it.").format(
            num=num, n=len(self.recorded)))

    def _delete_selected_recording(self):
        self._saved_files = self._list_saved()
        if not self._saved_files:
            self._msg(_("No saved recordings"))
            return
        if self._saved_index >= len(self._saved_files):
            self._saved_index = 0
        fname = self._saved_files[self._saved_index]
        num = os.path.splitext(fname)[0].replace("rec", "")
        try:
            os.remove(os.path.join(_recordings_dir(), fname))
        except Exception:
            self._msg(_("Could not delete the recording"))
            return
        self._saved_files = self._list_saved()
        self._saved_index = 0
        self._msg(_("Deleted recording {num}").format(num=num))


# ============================================================
# Host adapters for the sub-windows. The windows (in editorwindow.py) call back
# into these tiny adapters, which forward to the running GlobalPlugin. Keeping
# them here means the window module never has to know about NVDA internals.
# ============================================================

class _NoteEditorHost(object):
    """Bridge the NoteEditorWindow to the plugin: preview a note, persist edits,
    and play the whole piece."""

    def __init__(self, plugin):
        self._p = plugin

    def preview(self, note):
        # only the sound: the window says the note itself
        try:
            self._p._sound_note(note)
        except Exception:
            pass

    def persist(self, score):
        try:
            self._p._persist_edit(score)
        except Exception:
            pass

    def play_piece(self, score):
        try:
            self._p._play_score_now(score)
        except Exception:
            pass


class _MidiToolsHost(object):
    """Bridge the MidiToolsWindow to the plugin: run the MIDI player and the
    common transforms on the loaded file."""

    def __init__(self, plugin):
        self._p = plugin

    def midi_name(self):
        return self._p._loaded_score_name

    def play_pause(self):
        gest = None
        try:
            self._p.script_midiPlayPause(gest)
        except Exception:
            pass

    def browse(self, direction):
        try:
            self._p._browse_midi_folder(direction)
        except Exception:
            pass

    def toggle_loop(self):
        # read again each time a piece ends, so it applies to what is playing
        self._p._loop_playback = not self._p._loop_playback
        return self._p._loop_playback

    def _score(self):
        return self._p._current_recording_score()

    def _run(self, fn):
        """Change the loaded music and play it. False if that did not work, so the
        window never claims a change that was not made."""
        if TRANSFORMS is None:
            return False
        score = self._score()
        if score is None:
            return False
        try:
            fn(score)
            if hasattr(TRANSFORMS, "clamp_all"):
                TRANSFORMS.clamp_all(score)
            self._p._persist_edit(score)
            self._p._play_score_now(score)
            return True
        except Exception:
            return False

    def transpose(self):
        # in the window, transpose up a fifth by default (a quick, common move);
        # the chord-driven command still offers the ask-for-amount dialog.
        return self._run(lambda s: TRANSFORMS.transpose(s, 7))

    def retune(self):
        def fn(s):
            name = MAQ.MAQAMS[self._p.maqam]["n"]
            tonic = self._p._current_tonic_midi(s)
            TRANSFORMS.retune_to_maqam(s, name, tonic,
                                       intonation=self._p.intonation)
        return self._run(fn)

    def quantize(self):
        return self._run(lambda s: TRANSFORMS.quantize(
            s, max(1, int(s.ticks_per_quarter // 4)), 1.0))

    def swing(self):
        return self._run(lambda s: TRANSFORMS.swing(
            s, max(1, int(s.ticks_per_quarter // 2)), 0.33))

    def humanize(self):
        return self._run(lambda s: TRANSFORMS.humanize(s, 10, 6))

    def drone(self):
        # toggle: if a drone is already present, remove it; otherwise add one.
        def fn(s):
            if any(getattr(t, "name", "") == "Drone" for t in s.tracks):
                TRANSFORMS._remove_tracks_named(s, "Drone")
            else:
                TRANSFORMS.add_drone(s, self._p._current_tonic_midi(s), True, 50)
        return self._run(fn)

    def reverse(self):
        return self._run(lambda s: TRANSFORMS.reverse(s))

    def export_midi(self):
        score = self._score()
        if score is None:
            return False
        try:
            self._p._export_score_midi(score, "maqam_export.mid")
            return True
        except Exception:
            return False

    def describe(self):
        score = self._score()
        if score is None:
            return ""
        # prefer the rich multi-track MIDI report when available
        if MIDTOOLS is not None:
            try:
                return MIDTOOLS.full_report(score, NAMES.arabic())
            except Exception:
                pass
        try:
            st = score.statistics()
            return _("{n} notes, {tracks} tracks, range {lo} to {hi}, about {secs} seconds.").format(
                n=st["notes"], tracks=st["tracks"],
                lo=NAMES.note(st["lowest"]), hi=NAMES.note(st["highest"]),
                secs=int(round(st["length_seconds"])))
        except Exception:
            return ""

    def isolate_track(self, index):
        """Solo one track: play ONLY that track, without destroying the others, so
        the user can isolate any track (not just one), switch to another, or return
        to the full mix. The loaded score is left intact; we play a temporary
        single-track copy. Works for every track — melodic and percussion alike."""
        score = self._p._loaded_score
        if score is None or MIDTOOLS is None:
            return False
        if not (0 <= index < len(score.tracks)):
            return False
        if self._solo_index == index and self._solo_of is score:
            # second press on the same track: back to the whole piece
            return self.play_all_tracks()
        try:
            solo = MIDTOOLS.isolate_track(score, index)   # a NEW single-track score
            # DO NOT overwrite _loaded_score — keep the full piece for next time
            self._p._play_loaded_score(
                solo, prefer_soundfont=getattr(self._p, "soundfont_for_midi", True))
        except Exception:
            return False
        self._solo_index, self._solo_of = index, score
        return True

    # which track is soloed, of which piece: opening another file ends a solo
    _solo_index = None
    _solo_of = None

    def play_all_tracks(self):
        """Play the whole loaded piece again (undo any solo)."""
        score = self._p._loaded_score
        if score is None:
            return False
        self._solo_index = self._solo_of = None
        try:
            self._p._play_loaded_score(
                score, prefer_soundfont=getattr(self._p, "soundfont_for_midi", True))
            return True
        except Exception:
            return False

    def split_channels(self):
        return self._replace(lambda s: MIDTOOLS.split_by_channel(s))

    def merge_all(self):
        return self._replace(lambda s: MIDTOOLS.merge_tracks(s))

    def _replace(self, fn):
        score = self._p._loaded_score
        if score is None or MIDTOOLS is None:
            return False
        try:
            self._p._loaded_score = fn(score)
            return True
        except Exception:
            return False


class _PracticeHost(object):
    """Bridge the PracticeWindow to the plugin: play practice phrases, supply the
    maqam context, and capture notes played on the music keyboard for the
    call-and-response mode."""

    def __init__(self, plugin):
        self._p = plugin
        self._capturing = False
        self._captured_degrees = []

    @property
    def trainer(self):
        return self._p._trainer

    def practice_context(self):
        """The maqam (dict) and tonic MIDI the degree/jins/call-response modes
        work within: the maqam the user currently has selected."""
        m = None
        try:
            m = self._p._current_maqam_dict()
        except Exception:
            m = None
        tonic = 60
        try:
            tonic = self._p._current_tonic_for_maqam(m) if m else 60
        except Exception:
            tonic = 60
        return m, tonic

    def play_phrase(self, freqs, note_seconds, gap):
        """Play a list of frequencies as a short melodic phrase, without blocking
        the window. Reuses the plugin's engine."""
        self._p._play_freq_sequence(list(freqs), note_seconds, gap)

    def is_music_char(self, ch):
        """True if this character maps to a music key (used by the practice window
        to decide whether to route it as a note)."""
        try:
            return (ch or "").lower() in CHAR_TO_SCAN
        except Exception:
            return False

    def play_degree(self, degree):
        """Play a scale degree (0 = tonic, 7 = the octave) of the practice maqam and
        feed it to the call-and-response capture. Used by the number-row keys 1..8
        so the game can be answered without the letter keys clashing with S and R."""
        m, tonic = self.practice_context()
        if m is None or THEORY is None:
            return
        m = MAQ.in_intonation(m, self._p.intonation)
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            a4 = 440.0
        # cents above the tonic for this degree (wrap the octave to +1200)
        try:
            degs = [THEORY.degree_to_cents(m, i)
                    for i in range(len(m.get("deg", [])) + 1)]
        except Exception:
            degs = list(m.get("deg", []))
        if not degs:
            return
        if degree < 0:
            degree = 0
        if degree >= len(degs):
            degree = len(degs) - 1
        cents = degs[degree]
        # tonic MIDI -> frequency, then add the degree's cents
        tonic_freq = a4 * (2.0 ** ((tonic - 69) / 12.0))
        freq = tonic_freq * (2.0 ** (cents / 1200.0))
        # play through the plugin's phrase engine as a single held note so a
        # sustained instrument (ney) sings, then capture it for grading.
        try:
            self._p._play_freq_sequence([freq], note_seconds=0.5, gap=0.0)
        except Exception:
            pass
        cap = getattr(self._p, "_practice_capture", None)
        if cap is not None:
            try:
                cap.note_played(freq)
            except Exception:
                pass

    def play_music_char(self, ch, shift=False, alt=False):
        """Let the practice window play a music key from within its own window, so
        the user answers call-and-response without alt-tabbing out. Routes to the
        plugin's ordinary note path (which also feeds capture)."""
        try:
            return self._p.play_music_char(ch, shift=shift, alt=alt)
        except Exception:
            return False

    def release_music_char(self, ch):
        try:
            return self._p.release_music_char(ch)
        except Exception:
            return False

    def begin_capture(self):
        """Start remembering notes the user plays (as scale degrees of the
        practice maqam) for call-and-response grading."""
        self._capturing = True
        self._captured_degrees = []
        self._p._practice_capture = self

    def end_capture(self):
        self._capturing = False
        self._p._practice_capture = None
        return list(self._captured_degrees)

    def note_played(self, freq):
        """Called by the plugin when a music key is pressed during capture. Snaps
        the played frequency to the nearest scale degree of the practice maqam."""
        if not self._capturing:
            return
        m, tonic = self.practice_context()
        if m is None or THEORY is None:
            return
        m = MAQ.in_intonation(m, self._p.intonation)
        try:
            a4 = float(MAQ.NOTE_FREQ.get("A", 440.0) * MAQ._TUNING_FACTOR)
        except Exception:
            a4 = 440.0
        # frequency -> cents above the tonic
        import math
        semis = 12.0 * math.log(max(1e-6, freq / a4), 2.0)
        cents = (semis - (tonic - 69)) * 100.0
        # nearest scale degree. The degree list spans one octave, 0..1200 cents,
        # where the last entry (1200) is the octave — the SAME pitch class as the
        # tonic (0). To avoid the played tonic being mis-snapped to the octave (or
        # vice versa), we match against the degrees WITHOUT that duplicate octave,
        # and we measure distance around the 1200-cent circle so a note just under
        # the octave maps to the nearest real degree, not wrongly to the tonic.
        try:
            degs = [THEORY.degree_to_cents(m, i)
                    for i in range(len(m.get("deg", [])) + 1)]
        except Exception:
            degs = list(m.get("deg", []))
        if not degs:
            return
        # drop a trailing octave (1200) so the tonic class appears once
        match_degs = degs[:-1] if len(degs) > 1 and degs[-1] >= 1200 else degs
        oct_cents = cents % 1200.0

        def circ(a, b):
            d = abs(a - b) % 1200.0
            return min(d, 1200.0 - d)

        best = min(range(len(match_degs)),
                   key=lambda i: circ(match_degs[i] % 1200.0, oct_cents))
        self._captured_degrees.append(best)

    def practice_closed(self):
        self._p._practice_capture = None


class _MqmEditorHost(object):
    """Backing logic for the layer editor window. Holds the piece being edited (a
    Score), a per-layer mute/solo/volume/pan model, and the file operations. All
    the musical work lives here; the window is only its accessible face.

    A layer maps one-to-one to a Score track. Muting/soloing/volume/pan are stored
    here and applied when playing (they don't destroy the notes), so the user can
    freely audition. Editing a layer's text re-parses just that track."""

    def __init__(self, plugin, score=None, source_name=""):
        self._p = plugin
        self.score = score if score is not None else self._empty_score()
        self.source_name = source_name
        # per-layer state, indexed the same as score.tracks
        self._muted = {}       # index -> bool
        self._soloed = {}      # index -> bool
        self._volume = {}      # index -> 0..100 (percent); default 100
        self.window = None

    def _empty_score(self):
        try:
            s = SCORE.Score()
            s.new_track(name="Layer 1", program=0)
            return s
        except Exception:
            return None

    # -- layer listing ----------------------------------------------------
    def layer_names(self):
        out = []
        for i, tr in enumerate(self.score.tracks):
            tag = ""
            if self._soloed.get(i):
                tag = ", " + _("soloed")
            elif self._muted.get(i):
                tag = ", " + _("muted")
            name = NAMES.say(tr.name or ("Track %d" % (i + 1)))
            out.append("%d. %s%s" % (i + 1, name, tag))
        return out

    def layer_name(self, index):
        if 0 <= index < len(self.score.tracks):
            return self.score.tracks[index].name or ""
        return ""

    def layer_text(self, index):
        if not (0 <= index < len(self.score.tracks)):
            return ""
        text = MQM.track_to_text(self.score.tracks[index], index)
        if NAMES.arabic():
            # Only the remarks: the format itself is the same in every language.
            text = re.sub("# instrument: (.+)", lambda m: "# الآلة: " + NAMES.say(m.group(1)), text)
            text = text.replace("# start  dur  pitch  vel  [options]",
                                "# البداية  المدّة  النغمة  الشدّة  [خيارات]")
        return text

    def layer_summary(self, index):
        if not (0 <= index < len(self.score.tracks)):
            return ""
        tr = self.score.tracks[index]
        n = len(tr.notes)
        vol = self._volume.get(index, 100)
        pan = getattr(tr, "pan", 0.0)
        where = _("centre")
        if pan < -0.05:
            where = _("left {p}%").format(p=int(-pan * 100))
        elif pan > 0.05:
            where = _("right {p}%").format(p=int(pan * 100))
        kind = _("percussion") if getattr(tr, "is_percussion", False) else _("melodic")
        state = ""
        if self._soloed.get(index):
            state = ", " + _("soloed")
        elif self._muted.get(index):
            state = ", " + _("muted")
        return _("Layer {i}: {name}, {kind}, {n} notes, volume {v}%, {pan}{state}.").format(
            i=index + 1, name=NAMES.say(tr.name) or _("unnamed"), kind=kind, n=n,
            v=vol, pan=where, state=state)

    # -- editing ----------------------------------------------------------
    def apply_layer_text(self, index, text):
        if not (0 <= index < len(self.score.tracks)):
            return False, _("No layer selected.")
        try:
            new_track = MQM.parse_layer(text)
        except Exception as e:
            # report the error with its line so the user can fix it
            return False, _("Could not apply: {err}").format(err=REASONS.reason(str(e)))
        # typed numbers can be anything; the players need sane ones
        for n in new_track.notes:
            n.clamp()
        self.score.tracks[index] = new_track
        return True, _("Applied {n} notes to layer {i}.").format(
            n=len(new_track.notes), i=index + 1)

    def set_layer_name(self, index, name):
        if 0 <= index < len(self.score.tracks):
            # a double quote or a line break would end the name in the text format
            name = " ".join(name.replace('"', "'").split())
            self.score.tracks[index].name = name
            return _("Renamed to {name}.").format(name=name or _("unnamed"))
        return ""

    def delete_layer(self, index):
        if 0 <= index < len(self.score.tracks):
            del self.score.tracks[index]
            self._reindex_after_delete(index)
            return _("Layer deleted.")
        return ""

    def _reindex_after_delete(self, removed):
        # shift the per-layer dicts down past the removed index
        for d in (self._muted, self._soloed, self._volume):
            newd = {}
            for k, v in d.items():
                if k < removed:
                    newd[k] = v
                elif k > removed:
                    newd[k - 1] = v
            d.clear(); d.update(newd)

    def add_layer(self):
        try:
            self.score.new_track(name=_("New layer"), program=0)
            return _("Added a new empty layer.")
        except Exception:
            return _("Could not add a layer.")

    # -- mute / solo / volume / pan --------------------------------------
    def toggle_mute(self, index):
        self._muted[index] = not self._muted.get(index, False)
        return (_("Layer {i} muted.") if self._muted[index]
                else _("Layer {i} unmuted.")).format(i=index + 1)

    def toggle_solo(self, index):
        self._soloed[index] = not self._soloed.get(index, False)
        return (_("Layer {i} soloed.") if self._soloed[index]
                else _("Layer {i} unsoloed.")).format(i=index + 1)

    def layer_volume(self, index):
        return self._volume.get(index, 100)

    def set_layer_volume(self, index, val):
        self._volume[index] = max(0, min(100, int(val)))
        return _("Layer {i} volume set to {v}%.").format(i=index + 1, v=self._volume[index])

    def layer_pan(self, index):
        if 0 <= index < len(self.score.tracks):
            return int(getattr(self.score.tracks[index], "pan", 0.0) * 100)
        return 0

    def set_layer_pan(self, index, val):
        if 0 <= index < len(self.score.tracks):
            self.score.tracks[index].pan = max(-1.0, min(1.0, val / 100.0))
            where = _("centre")
            if val < -5:
                where = _("left {p}%").format(p=-val)
            elif val > 5:
                where = _("right {p}%").format(p=val)
            return _("Layer {i} placed {pan}.").format(i=index + 1, pan=where)
        return ""

    # -- note-level helpers for the editor --------------------------------
    def layer_is_percussion(self, index):
        if 0 <= index < len(self.score.tracks):
            return bool(getattr(self.score.tracks[index], "is_percussion", False))
        return False

    def layer_next_start(self, index):
        """A sensible default start tick for a new note in this layer: just after
        the last note ends, so notes added from the dialog fall in sequence."""
        if not (0 <= index < len(self.score.tracks)):
            return 0
        end = 0
        for n in self.score.tracks[index].notes:
            e = n.start + n.duration
            if e > end:
                end = e
        return end

    def play_note_lines(self, index, lines):
        """Play the note(s) described by one or more .mqm note lines (the ones the
        cursor is on or the user selected in the editor). Parses them with the
        layer's header so pitches, microtones and drums resolve correctly, then
        plays them through the plugin with the layer's instrument."""
        if MQM is None or not (0 <= index < len(self.score.tracks)):
            return _("Nothing to play.")
        tr = self.score.tracks[index]
        header = MQM.track_to_text(tr, index).split("\n")[0]
        body = "\n".join(l for l in lines if l is not None)
        try:
            parsed = MQM.parse_layer(header + "\n" + body)
        except Exception:
            parsed = None
        if parsed is None or not parsed.notes:
            return _("No note here to play.")
        # build a tiny score of just these notes, normalised to start at 0 so it
        # plays immediately, and audition it with the layer's instrument.
        try:
            first = min(n.start for n in parsed.notes)
            sc = SCORE.Score(ticks_per_quarter=self.score.ticks_per_quarter)
            sc.tempos = list(self.score.tempos)
            sc.time_signatures = list(self.score.time_signatures)
            nt = sc.new_track(name=tr.name, program=tr.program, channel=tr.channel)
            nt.is_percussion = getattr(tr, "is_percussion", False)
            nt.pan = getattr(tr, "pan", 0.0)
            for n in parsed.notes:
                c = n.copy()
                c.start = n.start - first
                nt.add(c)
        except Exception:
            return _("Could not play that note.")
        try:
            self._p._play_loaded_score(
                sc, prefer_soundfont=getattr(self._p, "soundfont_for_midi", True))
        except Exception:
            pass
        n = len(parsed.notes)
        if n == 1:
            return _("Playing 1 note.")
        return _("Playing {n} notes.").format(n=n)

    def describe_note_line(self, line):
        """Speak a single note line in words, so the user knows what the cursor is
        on without decoding the numbers."""
        if not line or not line.strip() or line.strip().startswith("#"):
            return _("No note on this line.")
        if line.strip().startswith("[track") or line.strip().startswith("@"):
            return _("This line is a heading, not a note.")
        # not a plain split at "#": C#4 is a note, not a C and a comment
        toks = MQM._strip_comment(line).split()
        if len(toks) < 3:
            return _("This line is not a note.")
        start, dur, pitch = toks[0], toks[1], toks[2]
        vel = toks[3] if len(toks) > 3 and toks[3].isdigit() else "100"
        extra = ""
        low = line.lower()
        if "cents=-50" in low:
            extra = ", " + _("half-flat")
        elif "cents=+50" in low or "cents=50" in low:
            extra = ", " + _("half-sharp")
        elif "cents=" in low:
            extra = ", " + _("microtonal")
        if "tied" in low:
            extra += ", " + _("tied")
        return _("Note {pitch}, starts at {start}, lasts {dur}, velocity {vel}{extra}.").format(
            pitch=pitch, start=start, dur=dur, vel=vel, extra=extra)

    # -- playback ---------------------------------------------------------
    def _score_for_play(self, only_index=None):
        """Build a Score to play, honouring mute/solo/volume/pan. If only_index is
        given, play just that layer. Volumes scale note velocities; pan is on the
        track already."""
        try:
            out = SCORE.Score(ticks_per_quarter=self.score.ticks_per_quarter)
            out.tempos = list(self.score.tempos)
            out.time_signatures = list(self.score.time_signatures)
        except Exception:
            return None
        any_solo = any(self._soloed.get(i) for i in range(len(self.score.tracks)))
        for i, tr in enumerate(self.score.tracks):
            if only_index is not None and i != only_index:
                continue
            if only_index is None:
                if any_solo and not self._soloed.get(i):
                    continue
                if self._muted.get(i) and not self._soloed.get(i):
                    continue
                if self._volume.get(i, 100) == 0:
                    continue        # the quietest note is still a note
            nt = out.new_track(name=tr.name, program=tr.program, channel=tr.channel)
            nt.is_percussion = getattr(tr, "is_percussion", False)
            nt.pan = getattr(tr, "pan", 0.0)
            vol = self._volume.get(i, 100) / 100.0
            for n in tr.notes:
                c = n.copy()
                if vol != 1.0:
                    c.velocity = max(1, min(127, int(round(c.velocity * vol))))
                nt.add(c)
        return out

    def _score_for_file(self):
        """The whole piece as it should be saved: every layer, muted ones too,
        with the volumes set here worked into the notes, since a file has no other
        place for them."""
        if all(v == 100 for v in self._volume.values()):
            return self.score
        import copy
        out = copy.copy(self.score)
        out.tracks = copy.deepcopy(self.score.tracks)
        for i, tr in enumerate(out.tracks):
            vol = self._volume.get(i, 100) / 100.0
            for n in tr.notes:
                n.velocity = max(1, min(127, int(round(n.velocity * vol))))
        return out

    @staticmethod
    def _write_safely(path, write):
        """write(temporary path), then put it in place, so a failure half way
        leaves the user's old file whole."""
        tmp = path + ".tmp"
        try:
            write(tmp)
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def play_layer(self, index):
        sc = self._score_for_play(only_index=index)
        if sc is None or not sc.all_notes():
            return _("This layer has no notes to play.")
        self._p._play_loaded_score(sc, prefer_soundfont=getattr(self._p, "soundfont_for_midi", True))
        return _("Playing layer {i}.").format(i=index + 1)

    def play_all(self):
        sc = self._score_for_play()
        if sc is None or not sc.all_notes():
            return _("Nothing to play.")
        self._p._play_loaded_score(sc, prefer_soundfont=getattr(self._p, "soundfont_for_midi", True))
        return _("Playing the whole piece.")

    def stop_playback(self):
        try:
            self._p._stop_session_playback()
        except Exception:
            pass
        return _("Stopped.")

    # -- files ------------------------------------------------------------
    def load_midi(self, path):
        try:
            sc = MIDIFILE.read_midi(path)
            sc.validate_and_repair()
        except Exception as e:
            return _("Could not open that MIDI file: {err}").format(err=REASONS.reason(str(e)))
        self.score = sc
        self._muted.clear(); self._soloed.clear(); self._volume.clear()
        self.source_name = os.path.basename(path)
        return _("Opened {name}: {n} layers.").format(
            name=self.source_name, n=len(sc.tracks))

    def load_mqm(self, path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
            sc = MQM.loads(text)
        except Exception as e:
            return _("Could not open that Maqamusic file: {err}").format(err=REASONS.reason(str(e)))
        self.score = sc
        self._muted.clear(); self._soloed.clear(); self._volume.clear()
        self.source_name = os.path.basename(path)
        return _("Opened {name}: {n} layers.").format(
            name=self.source_name, n=len(sc.tracks))

    def save_mqm(self, path):
        try:
            text = MQM.dumps(self._score_for_file())

            def write(tmp):
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
            self._write_safely(path, write)
        except Exception as e:
            return _("Could not save: {err}").format(err=REASONS.reason(str(e)))
        return _("Saved {name}.").format(name=os.path.basename(path))

    def export_midi(self, path):
        try:
            score = self._score_for_file()
            self._write_safely(path, lambda tmp: MIDIFILE.write_midi(score, tmp))
        except Exception as e:
            return _("Could not export: {err}").format(err=REASONS.reason(str(e)))
        return _("Exported {name}.").format(name=os.path.basename(path))

    def editor_closed(self):
        try:
            self._p._mqm_editor_host = None
        except Exception:
            pass
        # hand the keyboard back to the musical-key hook
        try:
            self._p._dialog_open = False
        except Exception:
            pass


# ============================================================
# NVDA Settings panel and the add-on's wx dialogs — a dedicated category in
# NVDA's Settings dialog, the instrument/help/list dialogs, the WebAudio window,
# and the single-key tool windows.
# ============================================================
if _HAVE_GUI:

    class MaqamWebAudioDialog(wx.Dialog):
        """Hosts the full WebAudio simulator inside an embedded browser engine
        (wx.html2.WebView / Edge WebView2) — no external browser window. This is
        the optional "enhanced" engine. It needs the WebView2 runtime present on
        the system; if it isn't, opening fails gracefully and the user is told to
        use the built-in engine instead.

        Important: while focus is inside the embedded web view, NVDA still
        intercepts NVDA+... chords, so the page uses Ctrl-family shortcuts with
        the same keys and mnemonics as the in-NVDA engine (e.g. Ctrl+D for drone
        where the built-in engine uses NVDA+Ctrl+D)."""

        def __init__(self, parent, html_path, lang="en"):
            super(MaqamWebAudioDialog, self).__init__(
                parent, title=_("Maqamusic — Enhanced (WebAudio) engine"),
                style=wx.DEFAULT_FRAME_STYLE)
            self.SetSize((1100, 760))
            sizer = wx.BoxSizer(wx.VERTICAL)
            from wx import html2
            self.web = html2.WebView.New(self)
            sizer.Add(self.web, proportion=1, flag=wx.EXPAND)
            self.SetSizer(sizer)
            # set the page language so it speaks Arabic note names when needed
            try:
                self._set_lang_and_load(html_path, lang)
            except Exception:
                self.web.LoadURL(_path_to_url(html_path))
            self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)

        def _set_lang_and_load(self, html_path, lang):
            # read the file, set <html lang=...>, write a temp copy, load that,
            # so the page's Arabic detection matches NVDA's language
            try:
                with open(html_path, "r", encoding="utf-8") as fp:
                    html = fp.read()
                if lang.lower().startswith("ar"):
                    html = html.replace('<html lang="en">', '<html lang="ar">', 1)
                os.makedirs(os.path.join(_CONFIG_DIR, "maqamKeyboard"), exist_ok=True)
                tmp = os.path.join(_CONFIG_DIR, "maqamKeyboard", "_maqam_run.html")
                with open(tmp, "w", encoding="utf-8") as fp:
                    fp.write(html)
                self.web.LoadURL(_path_to_url(tmp))
            except Exception:
                self.web.LoadURL(_path_to_url(html_path))

        def onCharHook(self, evt):
            # Escape closes the enhanced-engine window
            if evt.GetKeyCode() == wx.WXK_ESCAPE:
                self.Close()
            else:
                evt.Skip()


    class MaqamInstrumentDialog(wx.Dialog):
        """A list dialog for picking an instrument. The list box gives natural
        Up/Down navigation (each item announced) and built-in first-character
        typing: pressing a number or letter jumps to the next item starting with
        it, so "7" jumps among items beginning with 7 and "f" among Flute,
        French Horn, etc. Enter or the Choose button applies the selection;
        Escape cancels."""

        def __init__(self, parent, title, items, current, others=None):
            super(MaqamInstrumentDialog, self).__init__(
                parent, title=title,
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
            self.on_choose = None
            self._items = items
            # The same names in Latin letters, so that typing finds them too when
            # the list is in Arabic and the keyboard is not.
            self._others = [n.lower() for n in others or ()]
            mainSizer = wx.BoxSizer(wx.VERTICAL)
            # NVDA names a list after the text created just before it
            mainSizer.Add(wx.StaticText(self, label=title), flag=wx.LEFT | wx.TOP,
                          border=8)
            self.listBox = wx.ListBox(self, choices=items, style=wx.LB_SINGLE)
            self.listBox.SetMinSize((520, 460))
            if 0 <= current < len(items):
                self.listBox.SetSelection(current)
            elif items:
                self.listBox.SetSelection(0)
            mainSizer.Add(self.listBox, proportion=1, flag=wx.EXPAND | wx.ALL, border=8)

            btnSizer = wx.BoxSizer(wx.HORIZONTAL)
            self.okButton = wx.Button(self, wx.ID_OK, label=_("&Choose"))
            self.cancelButton = wx.Button(self, wx.ID_CANCEL, label=_("Cancel"))
            btnSizer.Add(self.okButton, flag=wx.RIGHT, border=8)
            btnSizer.Add(self.cancelButton)
            mainSizer.Add(btnSizer, proportion=0, flag=wx.ALIGN_RIGHT | wx.ALL, border=8)
            self.SetSizerAndFit(mainSizer)

            self.okButton.SetDefault()
            self.okButton.Bind(wx.EVT_BUTTON, self.onOk)
            self.cancelButton.Bind(wx.EVT_BUTTON, self.onCancel)
            # double-clicking or pressing Enter in the list chooses immediately
            self.listBox.Bind(wx.EVT_LISTBOX_DCLICK, self.onOk)
            self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)
            if NAMES.arabic():
                self.listBox.Bind(wx.EVT_CHAR, self.onLetter)
            self.listBox.SetFocus()

        def onLetter(self, evt):
            """Go to the next name that begins with the letter, in either script.
            The rows begin with their number, so the list itself finds digits only."""
            letter = chr(evt.GetUnicodeKey() or 0).lower()
            if letter.isalpha() and not evt.HasModifiers():
                rows = [re.sub(r"^\d+\. ", "", x) for x in self._items]
                n, now = len(rows), self.listBox.GetSelection()
                for step in range(1, n + 1):
                    i = (now + step) % n
                    if rows[i].lower().startswith(letter) or (
                            i < len(self._others) and self._others[i].startswith(letter)):
                        self.listBox.SetSelection(i)
                        return
            evt.Skip()

        def onOk(self, evt):
            idx = self.listBox.GetSelection()
            if idx != wx.NOT_FOUND and self.on_choose:
                try:
                    self.on_choose(idx)
                except Exception:
                    pass
            self.EndModal(wx.ID_OK)

        def onCancel(self, evt):
            self.EndModal(wx.ID_CANCEL)

        def onCharHook(self, evt):
            key = evt.GetKeyCode()
            if key == wx.WXK_ESCAPE:
                self.EndModal(wx.ID_CANCEL)
            elif key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) \
                    and not self.cancelButton.HasFocus():
                self.onOk(evt)
            else:
                evt.Skip()


    class MaqamIntonationDialog(wx.Dialog):
        """Choose whose quarter tones the keyboard plays, and hear them first."""

        def __init__(self, parent, plugin):
            # Translators: title of the window
            super(MaqamIntonationDialog, self).__init__(
                parent, title=_("Intonation"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
            self._plugin = plugin
            sizer = wx.BoxSizer(wx.VERTICAL)
            # Translators: label of the list of intonations
            sizer.Add(wx.StaticText(self, label=_("&Intonation:")), flag=wx.LEFT | wx.TOP, border=8)
            self.listBox = wx.ListBox(self, style=wx.LB_SINGLE, choices=[
                plugin._intonation_line(k) for k in MAQ.INTONATION_ORDER])
            self.listBox.SetMinSize((520, 130))
            self.listBox.SetSelection(MAQ.INTONATION_ORDER.index(plugin.intonation))
            sizer.Add(self.listBox, proportion=1, flag=wx.EXPAND | wx.ALL, border=8)
            # Translators: label of a read-only text about the chosen intonation
            sizer.Add(wx.StaticText(self, label=_("&About it:")), flag=wx.LEFT, border=8)
            self.about = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY)
            self.about.SetMinSize((520, 60))
            sizer.Add(self.about, flag=wx.EXPAND | wx.ALL, border=8)
            row = wx.BoxSizer(wx.HORIZONTAL)
            for label, act in (
                    # Translators: buttons of the intonation window
                    (_("Hear the &third of Rast"), lambda: plugin._hear_third(self.key())),
                    (_("Hear the current maqam's &scale"), lambda: plugin._hear_scale(self.key())),
                    (_("&Compare all of them, one after another"), plugin._hear_all_thirds)):
                button = wx.Button(self, label=label)
                button.Bind(wx.EVT_BUTTON, lambda evt, act=act: act())
                row.Add(button, flag=wx.RIGHT, border=8)
            sizer.Add(row, flag=wx.LEFT | wx.RIGHT, border=8)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.okButton = wx.Button(self, wx.ID_OK, label=_("Ch&oose"))
            self.cancelButton = wx.Button(self, wx.ID_CANCEL, label=_("Cancel"))
            row.Add(self.okButton, flag=wx.RIGHT, border=8)
            row.Add(self.cancelButton)
            sizer.Add(row, flag=wx.ALIGN_RIGHT | wx.ALL, border=8)
            self.SetSizerAndFit(sizer)
            self.okButton.SetDefault()
            self.okButton.Bind(wx.EVT_BUTTON, self.onOk)
            self.cancelButton.Bind(wx.EVT_BUTTON, lambda evt: self.finish(wx.ID_CANCEL))
            self.listBox.Bind(wx.EVT_LISTBOX, self.onSelect)
            self.listBox.Bind(wx.EVT_LISTBOX_DCLICK, self.onOk)
            self.onSelect(None)
            self.listBox.SetFocus()

        def key(self):
            return MAQ.INTONATION_ORDER[max(0, self.listBox.GetSelection())]

        def onSelect(self, evt):
            self.about.SetValue(self._plugin._intonation_note(self.key()))

        def onOk(self, evt):
            self._plugin._use_intonation(self.key())
            self.finish(wx.ID_OK)

        def finish(self, result):
            self._plugin._new_phrase().set()    # end what is being demonstrated
            self.EndModal(result)


    class MaqamHelpDialog(wx.Dialog):
        """A reference window listing every command, one per line. The lines are
        shown in a list box: the user moves through them with the Up and Down
        arrows (the screen reader reads each line), Tab moves between the list,
        the Copy button and the Close button, and Escape (or the Close button)
        closes the window."""

        def __init__(self, parent, lines, full_text):
            super(MaqamHelpDialog, self).__init__(
                parent, title=_("Maqamusic — Command Reference"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
            self._text = full_text
            mainSizer = wx.BoxSizer(wx.VERTICAL)

            # A list box gives natural line-by-line Up/Down navigation with each
            # line announced, and (unlike a multiline read-only text field) it
            # never traps the Tab key.
            self.listBox = wx.ListBox(self, choices=lines, style=wx.LB_SINGLE)
            self.listBox.SetMinSize((660, 440))
            if lines:
                self.listBox.SetSelection(0)
            mainSizer.Add(self.listBox, proportion=1, flag=wx.EXPAND | wx.ALL,
                          border=8)

            # Buttons: Copy first, then Close.
            btnSizer = wx.BoxSizer(wx.HORIZONTAL)
            self.copyButton = wx.Button(self, label=_("&Copy to clipboard"))
            self.closeButton = wx.Button(self, wx.ID_CLOSE, label=_("C&lose"))
            btnSizer.Add(self.copyButton, flag=wx.RIGHT, border=8)
            btnSizer.Add(self.closeButton)
            mainSizer.Add(btnSizer, proportion=0,
                          flag=wx.ALIGN_RIGHT | wx.ALL, border=8)

            self.SetSizerAndFit(mainSizer)

            self.copyButton.Bind(wx.EVT_BUTTON, self.onCopy)
            self.closeButton.Bind(wx.EVT_BUTTON, self.onClose)
            self.Bind(wx.EVT_CLOSE, self.onCloseEvent)
            # Escape closes from anywhere in the dialog.
            self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)
            # Make the Close button the default escape action too.
            self.SetEscapeId(wx.ID_CLOSE)
            self.closeButton.SetId(wx.ID_CLOSE)

            self.listBox.SetFocus()

        def onCopy(self, evt):
            try:
                if wx.TheClipboard.Open():
                    wx.TheClipboard.SetData(wx.TextDataObject(self._text))
                    wx.TheClipboard.Close()
                    try:
                        import ui as _ui
                        _ui.message(_("Reference copied to clipboard"))
                    except Exception:
                        pass
            except Exception:
                pass

        def onClose(self, evt):
            self._dismiss()

        def onCloseEvent(self, evt):
            self._dismiss()

        def onCharHook(self, evt):
            # Escape always closes, regardless of which control has focus.
            if evt.GetKeyCode() == wx.WXK_ESCAPE:
                self._dismiss()
            else:
                evt.Skip()

        def _dismiss(self):
            # End modal if shown modally, then destroy the window so it can't be
            # reopened in a stuck state.
            try:
                if self.IsModal():
                    self.EndModal(wx.ID_CLOSE)
                else:
                    self.Destroy()
            except Exception:
                try:
                    self.Destroy()
                except Exception:
                    pass


    class MaqamSettingsPanel(settingsDialogs.SettingsPanel):
        # Shown as the category title in NVDA's Settings dialog
        title = _("Maqamusic")

        def makeSettings(self, settingsSizer):
            helper = gui.guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
            conf = config.conf[CONFIG_SECTION]
            self._chosen_sf_path = None  # set when the user picks a SoundFont
            self._sf_list_str = None     # working copy of the library list

            # Sound engine choice: built-in (reliable, pure Python), SoundFont
            # (sample playback, all 128 GM instruments), or the enhanced WebAudio
            # engine (richer, runs in an embedded browser view; at your own risk).
            self._engineModes = ["builtin", "soundfont", "webaudio"]
            engineLabels = [_("Built-in (recommended)"),
                            _("SoundFont — sample playback, 128 instruments"),
                            _("Enhanced WebAudio (experimental, use at your own risk)")]
            self.engineChoice = helper.addLabeledControl(
                _("Sound &engine:"), wx.Choice, choices=engineLabels)
            try:
                self.engineChoice.SetSelection(
                    self._engineModes.index(conf["engineMode"]))
            except Exception:
                self.engineChoice.SetSelection(0)

            # SoundFont instrument (General MIDI program 0..127)
            if SF_ENGINE is not None:
                gmNames = ["%d. %s" % (i, NAMES.say(n)) for i, n in enumerate(SF_ENGINE.GM_NAMES)]
                self.sfProgramChoice = helper.addLabeledControl(
                    _("SoundFont &instrument (General MIDI):"), wx.Choice, choices=gmNames)
                self.sfProgramChoice.SetSelection(min(conf["soundfontProgram"], 127))

                # --- SoundFont library: a list the user can add to and choose
                # from, remembered across sessions. The bundled default is always
                # first and can't be removed. ---
                helper.addItem(wx.StaticText(self, label=_("SoundFont library:")))
                self.sfList = helper.addItem(
                    wx.ListBox(self, size=(360, 110), style=wx.LB_SINGLE))
                self._rebuild_sf_list(select_current=True)
                self.sfList.Bind(wx.EVT_LISTBOX_DCLICK, self.onUseSelectedSf)

                sfBtns = wx.BoxSizer(wx.HORIZONTAL)
                self.sfUseBtn = wx.Button(self, label=_("&Use selected"))
                self.sfUseBtn.Bind(wx.EVT_BUTTON, self.onUseSelectedSf)
                sfBtns.Add(self.sfUseBtn, 0, wx.RIGHT, 4)
                self.sfAddBtn = wx.Button(self, label=_("&Add .sf2 file..."))
                self.sfAddBtn.Bind(wx.EVT_BUTTON, self.onChooseSf)
                sfBtns.Add(self.sfAddBtn, 0, wx.RIGHT, 4)
                self.sfRemoveBtn = wx.Button(self, label=_("&Remove from list"))
                self.sfRemoveBtn.Bind(wx.EVT_BUTTON, self.onRemoveSf)
                sfBtns.Add(self.sfRemoveBtn, 0, wx.RIGHT, 4)
                helper.addItem(sfBtns)

                cur_sf = conf["soundfontPath"] or _("bundled General MIDI SoundFont")
                self.sfPathLabel = helper.addItem(
                    wx.StaticText(self, label=_("In use: {p}").format(p=cur_sf)))

                # --- Download catalogue: well-known free soundfonts. We don't
                # download automatically; the user copies a link and opens it in
                # their browser (the reliable, expected way). ---
                helper.addItem(wx.StaticText(self, label=_(
                    "Download more SoundFonts (opens/copies a link for your browser):")))
                self.sfCatalog = helper.addItem(
                    wx.ListBox(self, size=(360, 90), style=wx.LB_SINGLE))
                try:
                    import soundfontlib as _sfl
                    self._sf_catalog = _sfl.catalog_entries()
                except Exception:
                    self._sf_catalog = []
                for e in self._sf_catalog:
                    self.sfCatalog.Append("%s  (%s)" % (e["name"], e["size"]))
                if self._sf_catalog:
                    self.sfCatalog.SetSelection(0)
                self.sfCatalog.Bind(wx.EVT_LISTBOX, self.onCatalogSelect)
                self.sfCatalogDesc = helper.addItem(
                    wx.StaticText(self, label=""))
                self.onCatalogSelect(None)

                catBtns = wx.BoxSizer(wx.HORIZONTAL)
                self.sfCopyBtn = wx.Button(self, label=_("&Copy download link"))
                self.sfCopyBtn.Bind(wx.EVT_BUTTON, self.onCopyCatalogLink)
                catBtns.Add(self.sfCopyBtn, 0, wx.RIGHT, 4)
                self.sfOpenBtn = wx.Button(self, label=_("&Open link in browser (experimental)"))
                self.sfOpenBtn.Bind(wx.EVT_BUTTON, self.onOpenCatalogLink)
                catBtns.Add(self.sfOpenBtn, 0, wx.RIGHT, 4)
                helper.addItem(catBtns)

            self.openWebBtn = helper.addItem(
                wx.Button(self, label=_("Open the enhanced WebAudio engine now")))
            self.openWebBtn.Bind(wx.EVT_BUTTON, self.onOpenWeb)

            # MIDI keyboard (experimental)
            if MIDI_IN is not None:
                self.midiBtn = helper.addItem(
                    wx.Button(self, label=_("Connect or disconnect a MIDI keyboard")))
                self.midiBtn.Bind(wx.EVT_BUTTON, self.onToggleMidi)
                self.midiSnapCheck = helper.addItem(
                    wx.CheckBox(self, label=_("Snap MIDI keyboard notes to the current maqam")))
                self.midiSnapCheck.SetValue(conf["midiSnapToMaqam"])

            # Default maqam
            maqamNames = [NAMES.say(m["n"]) for m in MAQ.MAQAMS]
            self.maqamCombo = helper.addLabeledControl(
                _("Default &maqam:"), wx.Choice, choices=maqamNames)
            self.maqamCombo.SetSelection(min(conf["defaultMaqam"], len(maqamNames) - 1))

            # Translators: a setting: whose quarter tones the keyboard plays
            self.intonationChoice = helper.addLabeledControl(
                _("I&ntonation (whose quarter tones are played):"), wx.Choice,
                choices=[GlobalPlugin._intonation_line(k) for k in MAQ.INTONATION_ORDER])
            self.intonationChoice.SetSelection(
                MAQ.INTONATION_ORDER.index(GlobalPlugin._saved_intonation()))

            # Default instrument
            instNames = [NAMES.say(i["n"]) for i in SYNTH.INSTRUMENTS]
            self.instCombo = helper.addLabeledControl(
                _("Default &instrument:"), wx.Choice, choices=instNames)
            self.instCombo.SetSelection(min(conf["defaultInstrument"], len(instNames) - 1))

            # Default rhythm
            rhythmNames = [NAMES.say(r["n"]) for r in IQ.IQAAT]
            self.rhythmCombo = helper.addLabeledControl(
                _("Default &rhythm:"), wx.Choice, choices=rhythmNames)
            self.rhythmCombo.SetSelection(min(conf["defaultRhythm"], len(rhythmNames) - 1))

            # Numeric settings use spin controls (number boxes) rather than
            # sliders. NVDA reliably announces a spin control together with its
            # label and value (e.g. "Default tempo 100"), whereas a slider was
            # being read as a bare number with no name.
            self.tempoSlider = helper.addLabeledControl(
                _("Default &tempo (BPM):"), wx.SpinCtrl, min=40, max=240,
                initial=conf["tempo"])

            self.volumeSlider = helper.addLabeledControl(
                _("Master &volume (percent):"), wx.SpinCtrl, min=10, max=100,
                initial=conf["masterVolume"])

            self.transposeSlider = helper.addLabeledControl(
                _("Default trans&pose (semitones):"), wx.SpinCtrl, min=-12, max=12,
                initial=conf["transpose"])

            self.octaveSlider = helper.addLabeledControl(
                _("Default &octave shift:"), wx.SpinCtrl, min=-2, max=2,
                initial=conf["defaultOctaveShift"])

            self.bendRangeCtrl = helper.addLabeledControl(
                _("Pitch &wheel range (semitones each way):"), wx.SpinCtrl,
                min=1, max=12, initial=conf["bendRange"])
            self.bendStepCtrl = helper.addLabeledControl(
                _("Pitch wheel &step per press (cents, 50 is a quarter tone):"),
                wx.SpinCtrl, min=10, max=200, initial=conf["bendStep"])

            self.droneVolSlider = helper.addLabeledControl(
                _("&Drone (ison) volume (percent):"), wx.SpinCtrl, min=10, max=100,
                initial=conf["droneVolume"])

            self.rhythmVolSlider = helper.addLabeledControl(
                _("&Rhythm volume (percent):"), wx.SpinCtrl, min=10, max=100,
                initial=conf["rhythmVolume"])

            self.rhythmOrnamentsCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "&Ornament the rhythm (add soft fill strokes between the main beats)")))
            self.rhythmOrnamentsCheck.SetValue(conf["rhythmOrnaments"])

            self.concertPitchCtrl = helper.addLabeledControl(
                _("Concert &pitch, A4 in Hertz (440 is standard):"), wx.SpinCtrl,
                min=415, max=466, initial=conf["concertPitch"])

            self.reverbAmountCtrl = helper.addLabeledControl(
                _("Reverb amount (per&cent, 0 disables):"), wx.SpinCtrl,
                min=0, max=80, initial=conf["reverbAmount"])

            # Checkboxes
            self.speakNotesCheck = helper.addItem(
                wx.CheckBox(self, label=_("Speak note &names as you play (by default)")))
            self.speakNotesCheck.SetValue(conf["speakNotes"])

            self.fullNamesCheck = helper.addItem(
                wx.CheckBox(self, label=_("Speak the full note name (off = scale &degree only)")))
            self.fullNamesCheck.SetValue(conf["speakNoteNames"])

            self.accidentalsCheck = helper.addItem(
                wx.CheckBox(self, label=_("Say \"&flat\" and \"half-flat\" with accidental notes")))
            self.accidentalsCheck.SetValue(conf["announceAccidentals"])

            self.interruptCheck = helper.addItem(
                wx.CheckBox(self, label=_("&Interrupt speech on each note (snappier, can be chatty)")))
            self.interruptCheck.SetValue(conf["noteSpeechInterrupt"])

            self.instInterruptCheck = helper.addItem(
                wx.CheckBox(self, label=_("Interrupt speech when switching &instruments")))
            self.instInterruptCheck.SetValue(conf["instrumentSpeechInterrupt"])

            self.msgInterruptCheck = helper.addItem(
                wx.CheckBox(self, label=_("Interrupt speech for add-on &messages (recommended)")))
            self.msgInterruptCheck.SetValue(conf["messageSpeechInterrupt"])

            self.scaleSpeakCheck = helper.addItem(
                wx.CheckBox(self, label=_("Speak degree names while &playing the scale")))
            self.scaleSpeakCheck.SetValue(conf["scaleSpeak"])

            self.noSustainCheck = helper.addItem(
                wx.CheckBox(self, label=_("Start in &short-note (no-sustain) mode")))
            self.noSustainCheck.SetValue(conf["noSustain"])

            self.startDroneCheck = helper.addItem(
                wx.CheckBox(self, label=_("Start the &drone automatically when the keyboard turns on")))
            self.startDroneCheck.SetValue(conf["startDroneOn"])

            self.wrapCheck = helper.addItem(
                wx.CheckBox(self, label=_("&Wrap around at the ends of the maqam and instrument lists")))
            self.wrapCheck.SetValue(conf["wrapSelection"])

            self.announceCheck = helper.addItem(
                wx.CheckBox(self, label=_("&Announce maqam and instrument when the keyboard turns on")))
            self.announceCheck.SetValue(conf["announceOnPlayModeStart"])

            self.reverbCheck = helper.addItem(
                wx.CheckBox(self, label=_("Enable re&verb (sense of space)")))
            self.reverbCheck.SetValue(conf["reverbOn"])

            self.echoCheck = helper.addItem(
                wx.CheckBox(self, label=_("Enable &echo (rhythmic stereo repeats)")))
            self.echoCheck.SetValue(conf["echoOn"])
            self.echoAmountCtrl = helper.addLabeledControl(
                _("Echo &amount (percent):"), wx.SpinCtrl,
                min=0, max=80, initial=conf["echoAmount"])
            self.echoTimeCtrl = helper.addLabeledControl(
                _("Echo &time (milliseconds):"), wx.SpinCtrl,
                min=40, max=1000, initial=conf["echoTime"])

            self.midiAutoPlayCheck = helper.addItem(
                wx.CheckBox(self, label=_("Play a MIDI &file straight away when it is opened")))
            self.midiAutoPlayCheck.SetValue(conf["midiAutoPlay"])

            self.soundfontForMidiCheck = helper.addItem(
                wx.CheckBox(self, label=_("Play MIDI files through the &SoundFont engine, like a normal media player (keeps your selected engine for the keyboard)")))
            self.soundfontForMidiCheck.SetValue(conf["soundfontForMidi"])

            self.latencyChoice = None
            if LATENCY is not None:
                self._latency_ids = [m[0] for m in LATENCY.MODES]
                self.latencyChoice = helper.addLabeledControl(
                    # Translators: a setting: the delay from pressing a key to its sound
                    _("&Latency (delay from key to sound):"), wx.Choice,
                    choices=["%s. %s" % (m[1], m[2]) for m in LATENCY.MODES])
                mode = conf["latencyMode"]
                self.latencyChoice.SetSelection(
                    self._latency_ids.index(mode) if mode in self._latency_ids else 0)
                # Translators: explains the two settings about latency
                helper.addItem(wx.StaticText(self, label=_(
                    "The WASAPI box below only matters when the audio engine is not playing.")))
            self.soundfontWasapiCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Use &WASAPI for the SoundFont engine (newer NVDA; can lower latency — takes effect when the SoundFont engine next starts)")))
            self.soundfontWasapiCheck.SetValue(conf["soundfontWasapi"])

            self.stereoWidthCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "True &stereo for the built-in engine (widen the sound across both channels instead of the same signal in each)")))
            self.stereoWidthCheck.SetValue(conf["stereoWidth"])

            # ---- Playing feel ----
            self.keyVelocityCtrl = helper.addLabeledControl(
                _("Note &loudness (velocity, 1-127):"), wx.SpinCtrl,
                min=1, max=127, initial=conf["keyVelocity"])
            self.velocityFromRowCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Louder on the &upper rows, softer on the lower (velocity follows the row)")))
            self.velocityFromRowCheck.SetValue(conf["velocityFromRow"])
            self.sustainReleaseCtrl = helper.addLabeledControl(
                _("How long a released note &rings (milliseconds):"), wx.SpinCtrl,
                min=10, max=1500, initial=conf["sustainReleaseMs"])
            self._droneNoteModes = ["tonic", "fifth", "tonic+fifth"]
            droneLabels = [_("Tonic only"), _("Fifth only"), _("Tonic and fifth")]
            self.droneNoteChoice = helper.addLabeledControl(
                _("What the &drone plays:"), wx.Choice, choices=droneLabels)
            try:
                self.droneNoteChoice.SetSelection(self._droneNoteModes.index(conf["droneNote"]))
            except Exception:
                self.droneNoteChoice.SetSelection(0)
            self.clickVolumeCtrl = helper.addLabeledControl(
                _("Metronome/rhythm &click loudness (percent):"), wx.SpinCtrl,
                min=0, max=100, initial=conf["clickVolume"])
            self.octaveShiftKeysCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Enable the &octave shift shortcut keys")))
            self.octaveShiftKeysCheck.SetValue(conf["octaveShiftKeys"])

            # ---- Feedback ----
            self.beepMaqamCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Short confirming &beep when the maqam changes")))
            self.beepMaqamCheck.SetValue(conf["beepOnMaqamChange"])
            self.toastCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Show brief on-screen and braille &confirmations")))
            self.toastCheck.SetValue(conf["showToastMessages"])
            self.terseCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Shorter, &terser spoken read-outs")))
            self.terseCheck.SetValue(conf["highContrastReadout"])

            # ---- Audio <-> MIDI conversion ----
            self.transcribeSensCtrl = helper.addLabeledControl(
                _("Default audio-to-MIDI &sensitivity (0-100):"), wx.SpinCtrl,
                min=0, max=100, initial=conf["transcribeSensitivity"])
            self.transcribeMaqamCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Keep &quarter tones when transcribing audio to MIDI")))
            self.transcribeMaqamCheck.SetValue(conf["transcribeMaqamMode"])
            self.transcribeTempoCheck = helper.addItem(
                wx.CheckBox(self, label=_(
                    "Estimate the &tempo of a transcription")))
            self.transcribeTempoCheck.SetValue(conf["transcribeDetectTempo"])
            self.transcribeMinMsCtrl = helper.addLabeledControl(
                _("Ignore transcribed notes shorter than (&milliseconds):"), wx.SpinCtrl,
                min=20, max=500, initial=conf["transcribeMinMs"])
            self.audioBitrateCtrl = helper.addLabeledControl(
                _("Audio &bitrate for MP3 and other compressed files (kbps):"), wx.SpinCtrl,
                min=64, max=320, initial=conf["audioBitrate"])
            self.renderTailCtrl = helper.addLabeledControl(
                _("Extra &tail added when rendering MIDI to audio (milliseconds):"), wx.SpinCtrl,
                min=0, max=5000, initial=conf["renderTailMs"])

        def onOpenWeb(self, evt):
            # launch the enhanced engine from the settings button
            try:
                plugin = _ACTIVE_PLUGIN[0]
                if plugin is not None:
                    plugin._open_webaudio_engine()
            except Exception:
                pass

        def _sf_stored(self):
            # the working copy of the library list. Held in an instance variable
            # rather than read from config each time, because NVDA's settings
            # dialog can snapshot and restore config around the panel's lifetime;
            # if we re-read config here, a change made in the panel could be
            # overwritten by the restored snapshot and appear to "revert". The
            # variable is seeded from config once (below) and written back in
            # onSave, which is the point NVDA actually commits settings.
            if getattr(self, "_sf_list_str", None) is None:
                try:
                    self._sf_list_str = config.conf[CONFIG_SECTION]["soundfontList"]
                except Exception:
                    self._sf_list_str = ""
            return self._sf_list_str

        def _set_sf_stored(self, value):
            self._sf_list_str = value
            # also write straight to config so it takes effect immediately for the
            # engine; onSave will re-affirm it at commit time.
            try:
                config.conf[CONFIG_SECTION]["soundfontList"] = value
            except Exception:
                pass

        def _rebuild_sf_list(self, select_current=False):
            """Refill the library listbox from the stored list, optionally
            selecting the entry that is currently in use."""
            try:
                import soundfontlib as SL
                self._sf_items = SL.parse_list(self._sf_stored())
                cur = config.conf[CONFIG_SECTION]["soundfontPath"]
                self.sfList.Clear()
                sel = 0
                for idx, (path, name) in enumerate(self._sf_items):
                    self.sfList.Append(SL.display_label(path, name))
                    if path == cur:
                        sel = idx
                if self._sf_items:
                    self.sfList.SetSelection(sel if select_current else 0)
            except Exception:
                pass

        def _reload_engine(self):
            """Drop the running SoundFont engine so it rebuilds with the newly
            chosen file next time it is needed."""
            try:
                plugin = _ACTIVE_PLUGIN[0]
                if plugin is not None and getattr(plugin, "sf_engine", None) is not None:
                    try:
                        plugin._stop_session_playback()
                    except Exception:
                        pass
                    try:
                        plugin.sf_engine.close()
                    except Exception:
                        pass
                    plugin.sf_engine = None
                    plugin._sf_engine_path = None
            except Exception:
                pass

        def onUseSelectedSf(self, evt):
            try:
                i = self.sfList.GetSelection()
                if i < 0 or i >= len(self._sf_items):
                    return
                path, name = self._sf_items[i]
                config.conf[CONFIG_SECTION]["soundfontPath"] = path
                self._chosen_sf_path = path  # remembered for onSave
                shown = path or _("bundled General MIDI SoundFont")
                try:
                    self.sfPathLabel.SetLabel(_("In use: {p}").format(p=shown))
                except Exception:
                    pass
                self._reload_engine()
            except Exception:
                pass

        def onChooseSf(self, evt):
            # add a .sf2 file to the library (and select it)
            try:
                import soundfontlib as SL
                dlg = wx.FileDialog(self, _("Choose a SoundFont file"),
                                    wildcard=_("SoundFont files (*.sf2)|*.sf2|All files (*.*)|*.*"),
                                    style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
                if dlg.ShowModal() == wx.ID_OK:
                    path = dlg.GetPath()
                    stored = SL.add_soundfont(self._sf_stored(), path)
                    self._set_sf_stored(stored)
                    config.conf[CONFIG_SECTION]["soundfontPath"] = path
                    self._chosen_sf_path = path  # remembered for onSave
                    self._rebuild_sf_list(select_current=True)
                    try:
                        self.sfPathLabel.SetLabel(_("In use: {p}").format(p=path))
                    except Exception:
                        pass
                    self._reload_engine()
                dlg.Destroy()
            except Exception:
                pass

        def onRemoveSf(self, evt):
            # remove the selected soundfont from the LIST only (never from disk);
            # the bundled default can't be removed.
            try:
                import soundfontlib as SL
                i = self.sfList.GetSelection()
                if i < 0 or i >= len(self._sf_items):
                    return
                path, name = self._sf_items[i]
                if not path:
                    try:
                        gui.messageBox(
                            _("The bundled SoundFont can't be removed."),
                            _("SoundFont library"), wx.OK | wx.ICON_INFORMATION)
                    except Exception:
                        pass
                    return
                stored = SL.remove_soundfont(self._sf_stored(), path)
                self._set_sf_stored(stored)
                # if we removed the one in use, fall back to bundled
                if config.conf[CONFIG_SECTION]["soundfontPath"] == path:
                    config.conf[CONFIG_SECTION]["soundfontPath"] = ""
                    self._chosen_sf_path = ""  # fell back to bundled
                    try:
                        self.sfPathLabel.SetLabel(_("In use: {p}").format(
                            p=_("bundled General MIDI SoundFont")))
                    except Exception:
                        pass
                    self._reload_engine()
                self._rebuild_sf_list(select_current=True)
            except Exception:
                pass

        def onCatalogSelect(self, evt):
            try:
                i = self.sfCatalog.GetSelection()
                if 0 <= i < len(self._sf_catalog):
                    e = self._sf_catalog[i]
                    self.sfCatalogDesc.SetLabel("%s %s" % (
                        REASONS.reason(e["desc"]), REASONS.reason(e["license"])))
            except Exception:
                pass

        def onCopyCatalogLink(self, evt):
            try:
                i = self.sfCatalog.GetSelection()
                if not (0 <= i < len(self._sf_catalog)):
                    return
                url = self._sf_catalog[i]["url"]
                copied = False
                try:
                    if wx.TheClipboard.Open():
                        wx.TheClipboard.SetData(wx.TextDataObject(url))
                        wx.TheClipboard.Close()
                        copied = True
                except Exception:
                    copied = False
                try:
                    if copied:
                        gui.messageBox(
                            _("Link copied to the clipboard:\n{u}\n\nPaste it into "
                              "your browser to download.").format(u=url),
                            _("SoundFont link copied"), wx.OK | wx.ICON_INFORMATION)
                    else:
                        gui.messageBox(url, _("SoundFont link"), wx.OK | wx.ICON_INFORMATION)
                except Exception:
                    pass
            except Exception:
                pass

        def onOpenCatalogLink(self, evt):
            try:
                i = self.sfCatalog.GetSelection()
                if not (0 <= i < len(self._sf_catalog)):
                    return
                url = self._sf_catalog[i]["url"]
                plugin = _ACTIVE_PLUGIN[0]
                if plugin is not None:
                    plugin._open_url(url)
            except Exception:
                pass

        def onToggleMidi(self, evt):
            try:
                plugin = _ACTIVE_PLUGIN[0]
                if plugin is not None:
                    plugin._toggle_midi_input()
            except Exception:
                pass

        def onSave(self):
            conf = config.conf[CONFIG_SECTION]
            try:
                conf["engineMode"] = self._engineModes[self.engineChoice.GetSelection()]
            except Exception:
                conf["engineMode"] = "builtin"
            if SF_ENGINE is not None and hasattr(self, "sfProgramChoice"):
                try:
                    conf["soundfontProgram"] = self.sfProgramChoice.GetSelection()
                except Exception:
                    pass
            # persist the SoundFont library and the chosen file. Whatever entry is
            # highlighted in the library list when the dialog is saved becomes the
            # active SoundFont — this is the intuitive behaviour (select it, click
            # OK/Apply) and it is also what makes the choice actually stick, since
            # onSave is the point NVDA commits settings to disk. We write both the
            # list and the path here from our working copies so nothing is lost to
            # the dialog's own save cycle.
            try:
                if hasattr(self, "sfList") and hasattr(self, "_sf_items"):
                    i = self.sfList.GetSelection()
                    if 0 <= i < len(self._sf_items):
                        conf["soundfontPath"] = self._sf_items[i][0]
                    elif getattr(self, "_chosen_sf_path", None) is not None:
                        conf["soundfontPath"] = self._chosen_sf_path
                elif getattr(self, "_chosen_sf_path", None) is not None:
                    conf["soundfontPath"] = self._chosen_sf_path
            except Exception:
                pass
            try:
                conf["soundfontList"] = self._sf_stored()
            except Exception:
                pass
            if MIDI_IN is not None and hasattr(self, "midiSnapCheck"):
                try:
                    conf["midiSnapToMaqam"] = self.midiSnapCheck.GetValue()
                except Exception:
                    pass
            conf["defaultMaqam"] = self.maqamCombo.GetSelection()
            conf["defaultInstrument"] = self.instCombo.GetSelection()
            chosen = MAQ.INTONATION_ORDER[max(0, self.intonationChoice.GetSelection())]
            if _ACTIVE_PLUGIN[0] is not None:
                _ACTIVE_PLUGIN[0]._use_intonation(chosen, say=False)
            else:
                conf["intonation"] = chosen
            conf["defaultRhythm"] = self.rhythmCombo.GetSelection()
            conf["tempo"] = self.tempoSlider.GetValue()
            conf["masterVolume"] = self.volumeSlider.GetValue()
            conf["transpose"] = self.transposeSlider.GetValue()
            conf["defaultOctaveShift"] = self.octaveSlider.GetValue()
            conf["bendRange"] = self.bendRangeCtrl.GetValue()
            conf["bendStep"] = self.bendStepCtrl.GetValue()
            conf["droneVolume"] = self.droneVolSlider.GetValue()
            conf["rhythmVolume"] = self.rhythmVolSlider.GetValue()
            try:
                conf["rhythmOrnaments"] = self.rhythmOrnamentsCheck.GetValue()
            except Exception:
                pass
            conf["concertPitch"] = self.concertPitchCtrl.GetValue()
            conf["reverbAmount"] = self.reverbAmountCtrl.GetValue()
            conf["reverbOn"] = self.reverbCheck.GetValue()
            try:
                conf["echoOn"] = self.echoCheck.GetValue()
                conf["echoAmount"] = self.echoAmountCtrl.GetValue()
                conf["echoTime"] = self.echoTimeCtrl.GetValue()
            except Exception:
                pass
            try:
                conf["midiAutoPlay"] = self.midiAutoPlayCheck.GetValue()
            except Exception:
                pass
            try:
                conf["soundfontForMidi"] = self.soundfontForMidiCheck.GetValue()
            except Exception:
                pass
            try:
                conf["soundfontWasapi"] = self.soundfontWasapiCheck.GetValue()
                if self.latencyChoice is not None:
                    mode = self._latency_ids[max(0, self.latencyChoice.GetSelection())]
                    if mode != conf["latencyMode"]:
                        conf["latencyMode"] = mode
                        plugin = _ACTIVE_PLUGIN[0]
                        if plugin is not None and plugin._latency is not None:
                            plugin._latency.mode = mode
                            LIVESOUND.board().reopen()
            except Exception:
                pass
            try:
                conf["stereoWidth"] = self.stereoWidthCheck.GetValue()
            except Exception:
                pass
            # new playing-feel, feedback, and conversion settings
            try:
                conf["keyVelocity"] = self.keyVelocityCtrl.GetValue()
                conf["velocityFromRow"] = self.velocityFromRowCheck.GetValue()
                conf["sustainReleaseMs"] = self.sustainReleaseCtrl.GetValue()
                conf["droneNote"] = self._droneNoteModes[self.droneNoteChoice.GetSelection()]
                conf["clickVolume"] = self.clickVolumeCtrl.GetValue()
                conf["octaveShiftKeys"] = self.octaveShiftKeysCheck.GetValue()
                conf["beepOnMaqamChange"] = self.beepMaqamCheck.GetValue()
                conf["showToastMessages"] = self.toastCheck.GetValue()
                conf["highContrastReadout"] = self.terseCheck.GetValue()
                conf["transcribeSensitivity"] = self.transcribeSensCtrl.GetValue()
                conf["transcribeMaqamMode"] = self.transcribeMaqamCheck.GetValue()
                conf["transcribeDetectTempo"] = self.transcribeTempoCheck.GetValue()
                conf["transcribeMinMs"] = self.transcribeMinMsCtrl.GetValue()
                conf["audioBitrate"] = self.audioBitrateCtrl.GetValue()
                conf["renderTailMs"] = self.renderTailCtrl.GetValue()
            except Exception:
                pass
            conf["speakNotes"] = self.speakNotesCheck.GetValue()
            conf["speakNoteNames"] = self.fullNamesCheck.GetValue()
            conf["announceAccidentals"] = self.accidentalsCheck.GetValue()
            conf["noteSpeechInterrupt"] = self.interruptCheck.GetValue()
            conf["instrumentSpeechInterrupt"] = self.instInterruptCheck.GetValue()
            conf["messageSpeechInterrupt"] = self.msgInterruptCheck.GetValue()
            conf["scaleSpeak"] = self.scaleSpeakCheck.GetValue()
            conf["noSustain"] = self.noSustainCheck.GetValue()
            conf["startDroneOn"] = self.startDroneCheck.GetValue()
            conf["wrapSelection"] = self.wrapCheck.GetValue()
            conf["announceOnPlayModeStart"] = self.announceCheck.GetValue()

            # push the settings that have a live effect to the running add-on so
            # they take hold immediately, without needing a restart.
            try:
                plugin = _ACTIVE_PLUGIN[0]
                if plugin is not None:
                    plugin.soundfont_for_midi = conf["soundfontForMidi"]
                    plugin.midi_auto_play = conf["midiAutoPlay"]
                    plugin.rhythm_ornaments = conf["rhythmOrnaments"]
                    plugin.rhythm_volume = conf["rhythmVolume"] / 100.0
                    plugin.stereo_width = conf["stereoWidth"]
                    try:
                        if plugin.synth is not None:
                            plugin.synth.set_stereo_width(conf["stereoWidth"])
                    except Exception:
                        pass
                    # if the WASAPI choice changed, drop the current SoundFont
                    # engine so it is rebuilt with the new output backend next
                    # time it is needed.
                    try:
                        eng = getattr(plugin, "sf_engine", None)
                        if eng is not None:
                            using = getattr(eng, "_using_wasapi", False)
                            if bool(conf["soundfontWasapi"]) != bool(using):
                                plugin._stop_session_playback()
                                eng.close()
                                plugin.sf_engine = None
                                plugin._sf_engine_path = None
                    except Exception:
                        pass
                    # if the chosen SoundFont file changed, drop the running engine
                    # so the newly selected font is loaded straight away (not only
                    # after an NVDA restart). _ensure_sf_engine also guards this,
                    # but doing it here makes the switch immediate.
                    try:
                        want = conf["soundfontPath"] or _bundled_soundfont_path()
                        loaded = getattr(plugin, "_sf_engine_path", None)
                        if loaded is not None and loaded != want:
                            plugin._stop_session_playback()
                            eng = getattr(plugin, "sf_engine", None)
                            if eng is not None:
                                eng.close()
                            plugin.sf_engine = None
                            plugin._sf_engine_path = None
                    except Exception:
                        pass
            except Exception:
                pass
            # make sure these settings reach disk, so the chosen SoundFont (and the
            # library list) survive an NVDA restart even if nothing else triggers a
            # save. Harmless if NVDA also saves on exit.
            try:
                config.conf.save()
            except Exception:
                pass
