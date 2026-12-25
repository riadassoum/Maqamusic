# -*- coding: UTF-8 -*-
# Pure-Python audio synthesis for the NVDA add-on.
# No numpy, no external libraries. Notes are rendered to 16-bit PCM WAV in
# memory (additive synthesis + envelope) and played through the Windows
# multimedia API (winmm) via ctypes, which allows overlapping playback so
# fast runs and chords actually sound polyphonic.
#
# This is deliberately lighter than the browser's Web Audio engine: simpler
# timbres and envelopes, but fully self-contained and dependency-free.

import struct
import math
import threading
import os
import tempfile

try:
    import ctypes
    from ctypes import wintypes
    _HAVE_WINMM = (os.name == "nt")
except Exception:
    _HAVE_WINMM = False

SAMPLE_RATE = 44100  # match the real-time mixer for consistent pitch/quality
MAX_AMPL = 0.28      # headroom so stacked notes don't clip

# Instrument recipes: harmonic partial amplitudes + envelope + decay seconds.
# 'sustain' instruments hold; plucked decay. Kept close to the web version's
# character but simplified for real-time pure-Python rendering.
INSTRUMENTS = [
    # Plucked strings — differentiated by bright (how fast highs fade), decay,
    # and harmonic fingerprint. Qanun: bright metallic, rings long, slow darkening.
    {"n": "Qanun",     "partials": [1, 0.45, 0.6, 0.35, 0.28, 0.18, 0.12], "decay": 1.6, "sustain": False, "bright": 1.3, "gain": 1.44},
    # Oud: warm, woody, darkens fast, fundamental-strong, shorter highs.
    {"n": "Oud",       "partials": [1, 0.7, 0.28, 0.12, 0.05],       "decay": 1.7, "sustain": False, "bright": 4.5, "gain": 1.09},
    # Buzuq: bright, long, wiry, lots of upper harmonics that linger.
    {"n": "Buzuq",     "partials": [1, 0.55, 0.5, 0.42, 0.32, 0.24, 0.16, 0.1], "decay": 2.2, "sustain": False, "bright": 1.8, "gain": 1.38},
    # Santur: hammered, shimmery, strong 2nd/3rd partials, medium darkening.
    {"n": "Santur",    "partials": [1, 0.35, 0.7, 0.3, 0.45, 0.2, 0.15], "decay": 1.5, "sustain": False, "bright": 2.2, "gain": 1.50},
    {"n": "Ney",       "partials": [1, 0.05, 0.12, 0.03],           "decay": 0.9, "sustain": True, "noise": 0.14, "attack": 0.09, "breath": True, "gain": 0.82},
    # Accordion: free-reed instrument. Two reeds tuned a few cents apart beat
    # against each other (the "musette" shimmer), the bellows give a slow swell,
    # and the tone is buzzy and rich. detune+swell make it sound like a real
    # accordion rather than a plain sustained tone.
    {"n": "Accordion", "partials": [1, 0.7, 0.55, 0.5, 0.38, 0.3, 0.22, 0.16, 0.1], "decay": 0.9, "sustain": True, "attack": 0.03, "detune": 13.0, "swell": 0.06, "gain": 1.53},
    {"n": "Strings",   "partials": [1, 0.7, 0.5, 0.4, 0.32, 0.24, 0.18], "decay": 1.0, "sustain": True, "attack": 0.08, "breath": True, "vibrato": 5.5, "vib_depth": 0.004, "gain": 0.96},
    {"n": "Organ",     "partials": [1, 0, 0.7, 0, 0.5, 0, 0.35, 0, 0.2], "decay": 0.7, "sustain": True, "attack": 0.02, "gain": 0.80},
    {"n": "Rabab",     "partials": [1, 0.75, 0.5, 0.35, 0.25, 0.15],  "decay": 1.0, "sustain": True, "noise": 0.08, "attack": 0.05, "breath": True, "vibrato": 5.0, "vib_depth": 0.005, "gain": 0.85},
    {"n": "Kawala",    "partials": [1, 0.08, 0.05],                 "decay": 0.9, "sustain": True, "noise": 0.16, "octave": -1, "attack": 0.10, "breath": True, "gain": 0.83},
    # Saz: bright long-sustaining plucked, metallic.
    {"n": "Saz",       "partials": [1, 0.5, 0.55, 0.4, 0.3, 0.22, 0.15], "decay": 2.0, "sustain": False, "bright": 1.6, "gain": 1.37},
    {"n": "Mizmar",    "partials": [1, 0.8, 0.6, 0.5, 0.4, 0.3, 0.2],"decay": 0.8, "sustain": True, "attack": 0.05, "vibrato": 4.0, "vib_depth": 0.004, "gain": 0.97},
    {"n": "Harmonium", "partials": [1, 0.5, 0.45, 0.3, 0.25, 0.15], "decay": 0.8, "sustain": True, "attack": 0.04, "detune": 8.0, "swell": 0.04, "gain": 1.22},
    {"n": "Cello",     "partials": [1, 0.65, 0.48, 0.35, 0.22, 0.12], "decay": 1.0, "sustain": True, "octave": -1, "attack": 0.07, "breath": True, "vibrato": 4.8, "vib_depth": 0.004, "gain": 0.86},
    # Marimba: woody mallet, hollow (odd harmonics), darkens fast.
    {"n": "Marimba",   "partials": [1, 0, 0.45, 0, 0.2, 0, 0.08],   "decay": 0.7, "sustain": False, "bright": 3.5, "gain": 1.68},
    {"n": "Pad",       "partials": [1, 0.6, 0.44, 0.32, 0.24, 0.16],"decay": 1.1, "sustain": True, "attack": 0.12, "breath": True, "gain": 0.90},
    # Bell: inharmonic, very long, slow darkening — the realism reference, keep.
    {"n": "Bell",      "partials": [1, 0, 0, 0.6, 0, 0, 0.3],       "decay": 2.4, "sustain": False, "bright": 0.8, "gain": 0.94},
    # E-Piano: bell-like attack with strong 3rd partial, medium decay.
    {"n": "E-Piano",   "partials": [1, 0.25, 0.6, 0.1, 0.22, 0.08], "decay": 1.3, "sustain": False, "bright": 2.0, "gain": 1.30},
    {"n": "Bass",      "partials": [1, 0.4, 0.15, 0.05],           "decay": 1.2, "sustain": False, "octave": -1, "bright": 3.0, "gain": 1.35},
    {"n": "Choir",     "partials": [1, 0.42, 0.5, 0.22, 0.32, 0.14],"decay": 1.0, "sustain": True, "noise": 0.05, "attack": 0.10, "breath": True, "vibrato": 4.0, "vib_depth": 0.004, "gain": 0.87},
    # --- new instruments ---
    {"n": "Tanbur",    "partials": [1, 0.6, 0.5, 0.4, 0.3, 0.22, 0.15, 0.1], "decay": 2.8, "sustain": False, "bright": 1.4, "gain": 1.27},
    {"n": "Joza",      "partials": [1, 0.62, 0.5, 0.38, 0.25, 0.15], "decay": 1.1, "sustain": True, "noise": 0.09, "octave": -1, "attack": 0.05, "breath": True, "vibrato": 5.5, "vib_depth": 0.005, "gain": 0.86},
    {"n": "Mandolin",  "partials": [1, 0.6, 0.5, 0.35, 0.25, 0.15],  "decay": 1.1, "sustain": False, "bright": 2.0, "gain": 1.60},
    {"n": "Sitar",     "partials": [1, 0.8, 0.65, 0.55, 0.45, 0.35, 0.26, 0.18], "decay": 2.6, "sustain": False, "noise": 0.04, "bright": 1.2, "gain": 1.40},
    {"n": "Clarinet",  "partials": [1, 0.02, 0.6, 0.02, 0.35, 0.02, 0.2], "decay": 0.8, "sustain": True, "attack": 0.06, "vibrato": 3.2, "vib_depth": 0.003, "gain": 0.74},
    {"n": "Trumpet",   "partials": [1, 0.7, 0.6, 0.5, 0.42, 0.34, 0.26, 0.18], "decay": 0.8, "sustain": True, "attack": 0.05, "vibrato": 4.6, "vib_depth": 0.003, "gain": 1.04},
    {"n": "Sine Flute","partials": [1, 0.02, 0.01],                  "decay": 0.9, "sustain": True, "noise": 0.06, "attack": 0.08, "breath": True, "gain": 0.83},
    # Glass: pure high inharmonic, very long, barely darkens.
    {"n": "Glass",     "partials": [1, 0, 0, 0, 0.55, 0, 0, 0, 0.3], "decay": 3.2, "sustain": False, "bright": 0.6, "gain": 0.89},
    {"n": "Zurna",     "partials": [1, 0.85, 0.75, 0.65, 0.55, 0.45, 0.35, 0.28], "decay": 0.7, "sustain": True, "attack": 0.04, "vibrato": 4.0, "vib_depth": 0.005, "gain": 1.07},
    {"n": "Bowed Pad", "partials": [1, 0.62, 0.46, 0.36, 0.28, 0.22, 0.16, 0.12], "decay": 1.4, "sustain": True, "attack": 0.12, "breath": True, "vibrato": 3.0, "vib_depth": 0.003, "gain": 1.00},
    # Music Box: pure bell-like, octave up, long, slow darkening.
    {"n": "Music Box", "partials": [1, 0, 0.35, 0, 0.15, 0, 0.06],   "decay": 2.0, "sustain": False, "octave": 1, "bright": 1.5, "gain": 1.12},
    {"n": "Deep Drone","partials": [1, 0.5, 0.3, 0.2, 0.12, 0.07],   "decay": 1.5, "sustain": True, "octave": -1, "attack": 0.15, "breath": True, "gain": 0.81},
    # Percussion kit: not a pitched instrument. When selected, the keyboard keys
    # play drums and hand percussion (kick, snare, hats, toms, darbuka-ish hits,
    # cymbals, shakers...) instead of scale notes. The engine special-cases this
    # via the "percussion" flag; each key maps to a General-MIDI drum number.
    {"n": "Percussion Kit", "percussion": True, "partials": [1], "decay": 0.2, "sustain": False},
]

# The index of the Percussion Kit in INSTRUMENTS (found once, used by the engine
# to detect when the keyboard should play drums instead of pitched notes).
PERCUSSION_INDEX = None
for _pi, _inst in enumerate(INSTRUMENTS):
    if _inst.get("percussion"):
        PERCUSSION_INDEX = _pi
        break

# Key layout for the Percussion Kit. The keyboard has three rows (base, +1, +2),
# each with columns; we map (row, column) to a General-MIDI drum number, laying
# common drums where they're easy to reach: the base row is the core kit (kick,
# snare, hats, ride), the middle row is toms and hand drums, the top row is
# cymbals, latin and shakers. Rows are 0 = base (Z row), 1 = middle (A row),
# 2 = top (Q row); columns are 0-based from the left. Any unmapped key is silent.
PERCUSSION_LAYOUT = {
    # base row: the essential drum kit, left to right
    (0, 0): 35,  # acoustic bass drum (kick)
    (0, 1): 36,  # kick 2
    (0, 2): 38,  # acoustic snare
    (0, 3): 40,  # electric snare
    (0, 4): 37,  # side stick / rim
    (0, 5): 39,  # hand clap
    (0, 6): 42,  # closed hi-hat
    (0, 7): 46,  # open hi-hat
    (0, 8): 51,  # ride cymbal
    (0, 9): 53,  # ride bell
    # middle row: toms (low to high) then hand drums
    (1, 0): 41,  # low floor tom
    (1, 1): 43,  # high floor tom
    (1, 2): 45,  # low tom
    (1, 3): 47,  # low-mid tom
    (1, 4): 48,  # high-mid tom
    (1, 5): 50,  # high tom
    (1, 6): 64,  # low conga (darbuka-ish dum)
    (1, 7): 63,  # open high conga (tek)
    (1, 8): 62,  # muted high conga
    (1, 9): 60,  # high bongo
    (1, 10): 61,  # low bongo
    # top row: cymbals, latin metal, shakers
    (2, 0): 49,  # crash cymbal
    (2, 1): 57,  # crash 2
    (2, 2): 55,  # splash
    (2, 3): 52,  # china
    (2, 4): 56,  # cowbell
    (2, 5): 54,  # tambourine
    (2, 6): 70,  # maracas
    (2, 7): 69,  # cabasa
    (2, 8): 75,  # claves
    (2, 9): 76,  # high woodblock
    (2, 10): 82,  # shaker
    (2, 11): 81,  # open triangle
}

# Holding SHIFT while pressing a kit key reaches a SECOND bank of percussion, and
# holding ALT reaches a THIRD, so all ~68 drums are playable even though the three
# physical rows only have room for ~33 at a time. Same (row, column) scheme as the
# base layout; any position left unset simply does nothing on that modifier.
PERCUSSION_LAYOUT_SHIFT = {
    # base row: electronic kicks/snares and the extra hi-hats
    (0, 0): 27,  # high-Q / electronic click
    (0, 1): 28,  # slap
    (0, 2): 29,  # scratch push
    (0, 3): 30,  # scratch pull
    (0, 4): 31,  # sticks
    (0, 5): 32,  # square click
    (0, 6): 44,  # pedal hi-hat
    (0, 7): 59,  # ride cymbal 2
    (0, 8): 58,  # vibraslap
    (0, 9): 33,  # metronome click
    # middle row: timbales, agogos, surdos, congas edge
    (1, 0): 65,  # high timbale
    (1, 1): 66,  # low timbale
    (1, 2): 67,  # high agogo
    (1, 3): 68,  # low agogo
    (1, 4): 86,  # mute surdo
    (1, 5): 87,  # open surdo
    (1, 6): 34,  # extra click
    # top row: whistles, guiros, cuica, woodblock, castanets
    (2, 0): 71,  # short whistle
    (2, 1): 72,  # long whistle
    (2, 2): 73,  # short guiro
    (2, 3): 74,  # long guiro
    (2, 4): 77,  # low woodblock
    (2, 5): 78,  # mute cuica
    (2, 6): 79,  # open cuica
    (2, 7): 85,  # castanets
    (2, 8): 26,  # finger cymbal
}
PERCUSSION_LAYOUT_ALT = {
    # a third bank: bells, jingles, bell tree, and the high metallic extensions
    (0, 0): 83,  # jingle bell
    (0, 1): 84,  # bell tree
    (0, 2): 88,  # bright bell
    (0, 3): 89,  # bright bell 2
    (0, 4): 80,  # mute triangle
    (1, 0): 90,  # high metal / shaker
    (1, 1): 91,  # high metal 2
    (1, 2): 92,  # cymbal-ish
    (1, 3): 93,  # cymbal-ish 2
}

# Human-readable names for the General-MIDI drum numbers the kit can play, so the
# screen reader can announce what each key hit is.
_DRUM_NAMES = {
    35: "kick", 36: "kick", 37: "rim", 38: "snare", 39: "hand clap",
    40: "snare", 41: "low tom", 42: "closed hi-hat", 43: "floor tom",
    45: "low tom", 46: "open hi-hat", 47: "mid tom", 48: "high tom",
    49: "crash", 50: "high tom", 51: "ride", 52: "china", 53: "ride bell",
    54: "tambourine", 55: "splash", 56: "cowbell", 57: "crash",
    60: "high bongo", 61: "low bongo", 62: "conga", 63: "conga", 64: "conga",
    69: "cabasa", 70: "maracas", 75: "claves", 76: "woodblock", 81: "triangle",
    82: "shaker",
    # extension percussion reachable with Shift / Alt
    26: "finger cymbal", 27: "electronic click", 28: "slap", 29: "scratch push",
    30: "scratch pull", 31: "sticks", 32: "square click", 33: "metronome click",
    34: "metronome bell", 44: "pedal hi-hat", 58: "vibraslap", 59: "ride",
    65: "high timbale", 66: "low timbale", 67: "high agogo", 68: "low agogo",
    71: "short whistle", 72: "long whistle", 73: "short guiro", 74: "long guiro",
    77: "woodblock", 78: "mute cuica", 79: "open cuica", 80: "mute triangle",
    83: "jingle bell", 84: "bell tree", 85: "castanets", 86: "mute surdo",
    87: "open surdo", 88: "bell", 89: "bell", 90: "high metal", 91: "high metal",
    92: "cymbal", 93: "cymbal",
}


def drum_name(midi_key):
    """A short spoken name for a drum number (falls back to 'drum')."""
    return _DRUM_NAMES.get(int(midi_key), "drum")


# The canonical synthesised-drum table, keyed by General-MIDI percussion note.
# Each entry is (frequency, partials, decay_seconds, noise_amount, amp): kicks are
# low with a fast body and little noise; snares and claps are mid with heavy
# noise; hi-hats are high with very fast noise; cymbals are high with a longer
# noise wash; toms/congas/bongos are tuned bodies. This lives in synth.py (the
# lowest-level audio module) so BOTH the live Percussion Kit here and the MIDI
# player's drum path in player.py use the exact same sounds, with no fragile
# cross-module import — importing this wrongly is what once made every kit key
# play the same fallback sound.
DRUM_SYNTH = {
    27: (9000.0, [1], 0.04, 1.0, 0.4), 28: (5000.0, [1], 0.05, 1.0, 0.4),
    29: (3000.0, [1], 0.08, 0.9, 0.4), 30: (2500.0, [1], 0.08, 0.9, 0.4),
    31: (1500.0, [1, 0.5], 0.05, 0.3, 0.5), 32: (1400.0, [1, 0.5], 0.05, 0.3, 0.5),
    33: (1200.0, [1, 0.5], 0.05, 0.3, 0.5), 34: (1000.0, [1, 0.5], 0.06, 0.3, 0.5),
    35: (60.0, [1, 0.5], 0.18, 0.15, 0.95), 36: (70.0, [1, 0.5], 0.16, 0.12, 0.95),
    37: (400.0, [1, 0.7], 0.05, 0.4, 0.6),
    38: (190.0, [1, 0.6], 0.13, 0.85, 0.8), 40: (210.0, [1, 0.6], 0.12, 0.9, 0.8),
    39: (1000.0, [1], 0.10, 0.95, 0.7),
    41: (90.0, [1, 0.4], 0.22, 0.2, 0.85), 43: (110.0, [1, 0.4], 0.22, 0.2, 0.85),
    45: (140.0, [1, 0.4], 0.20, 0.2, 0.85), 47: (170.0, [1, 0.4], 0.20, 0.2, 0.85),
    48: (200.0, [1, 0.4], 0.18, 0.2, 0.85), 50: (240.0, [1, 0.4], 0.18, 0.2, 0.85),
    42: (8000.0, [1], 0.045, 1.0, 0.5), 44: (8000.0, [1], 0.07, 1.0, 0.5),
    46: (9000.0, [1], 0.28, 1.0, 0.45),
    49: (6000.0, [1], 0.7, 1.0, 0.55), 57: (6500.0, [1], 0.7, 1.0, 0.55),
    51: (7000.0, [1], 0.5, 1.0, 0.4), 59: (7000.0, [1], 0.5, 1.0, 0.4),
    52: (5500.0, [1], 0.8, 1.0, 0.5), 55: (6000.0, [1], 0.6, 1.0, 0.5),
    53: (1800.0, [1, 0.6, 0.4], 0.4, 0.5, 0.5),
    56: (820.0, [1, 0.5], 0.10, 0.3, 0.6),
    54: (1200.0, [1, 0.5], 0.15, 0.8, 0.5),
    58: (300.0, [1], 0.25, 0.7, 0.5),
    60: (520.0, [1, 0.5], 0.14, 0.25, 0.7), 61: (380.0, [1, 0.5], 0.16, 0.25, 0.7),
    62: (430.0, [1, 0.5], 0.13, 0.3, 0.7), 63: (330.0, [1, 0.5], 0.15, 0.3, 0.7),
    64: (260.0, [1, 0.5], 0.17, 0.3, 0.7),
    65: (380.0, [1, 0.5], 0.13, 0.3, 0.65), 66: (300.0, [1, 0.5], 0.15, 0.3, 0.65),
    67: (900.0, [1, 0.6], 0.10, 0.2, 0.6), 68: (760.0, [1, 0.6], 0.10, 0.2, 0.6),
    69: (6000.0, [1], 0.10, 1.0, 0.4), 70: (7000.0, [1], 0.08, 1.0, 0.4),
    71: (2200.0, [1], 0.12, 0.9, 0.45), 72: (2000.0, [1], 0.22, 0.9, 0.45),
    73: (1100.0, [1], 0.10, 0.7, 0.5), 74: (900.0, [1], 0.14, 0.7, 0.5),
    75: (1500.0, [1, 0.5], 0.06, 0.2, 0.6),
    76: (820.0, [1, 0.5], 0.08, 0.2, 0.6), 77: (700.0, [1, 0.5], 0.08, 0.2, 0.6),
    78: (1300.0, [1], 0.12, 0.8, 0.45), 79: (1100.0, [1], 0.14, 0.8, 0.45),
    80: (2600.0, [1, 0.4], 0.30, 0.3, 0.4), 81: (2600.0, [1, 0.4], 0.5, 0.3, 0.4),
    82: (7000.0, [1], 0.10, 1.0, 0.4),
    83: (2400.0, [1, 0.5], 0.3, 0.5, 0.45),
    84: (3000.0, [1, 0.5], 0.6, 0.4, 0.4),
    85: (1200.0, [1], 0.05, 0.3, 0.55),
    86: (80.0, [1, 0.4], 0.20, 0.2, 0.85), 87: (100.0, [1, 0.4], 0.20, 0.2, 0.85),
    26: (8000.0, [1], 0.045, 1.0, 0.4),
    88: (3200.0, [1, 0.5], 0.3, 0.5, 0.4), 89: (2800.0, [1, 0.5], 0.3, 0.5, 0.4),
    90: (7500.0, [1], 0.09, 1.0, 0.4), 91: (7000.0, [1], 0.10, 1.0, 0.4),
    92: (900.0, [1, 0.4], 0.35, 0.85, 0.4), 93: (820.0, [1, 0.4], 0.35, 0.85, 0.4),
}
DRUM_SYNTH_DEFAULT = (250.0, [1], 0.12, 0.6, 0.6)


def _drum_spec(midi_key):
    """The (freq, partials, decay, noise, amp) recipe for a GM drum key, or a
    sensible default. Nearest-key fallback within the same family keeps an unusual
    key from collapsing to the generic click."""
    spec = DRUM_SYNTH.get(int(midi_key))
    if spec is not None:
        return spec
    # nearest known drum key, so an out-of-table key still sounds drum-like
    try:
        k = int(midi_key)
        nearest = min(DRUM_SYNTH.keys(), key=lambda d: abs(d - k))
        if abs(nearest - k) <= 3:
            return DRUM_SYNTH[nearest]
    except Exception:
        pass
    return DRUM_SYNTH_DEFAULT


def _render_pcm(freq, inst, dur=None, force_short=False):
    """Render a note to 16-bit mono PCM. Every note decays NATURALLY — there
    is no held-then-cut sustain. 'Sustained' instruments (ney, strings, organ)
    simply ring longer and fade gently; plucked instruments decay faster. This
    lets every instrument sound like its real self and means notes never cut
    each other off. force_short shortens the decay for No-sustain mode."""
    partials = inst.get("partials", [1])
    decay = inst.get("decay", 1.4)
    is_sustained = inst.get("sustain", False)
    noise_amt = inst.get("noise", 0.0)
    octave = inst.get("octave", 0)
    if octave:
        freq *= 2 ** octave

    # Effective ring time. Sustained instruments ring noticeably longer so they
    # bloom and fade like a real bowed/blown note, but they STILL decay.
    if is_sustained:
        ring = max(2.2, decay * 2.0)
    else:
        ring = decay
    if force_short:
        ring = min(ring, 1.0)
    if dur is not None:
        ring = dur
    n = int(SAMPLE_RATE * ring)

    psum = sum(p for p in partials if p > 0) or 1.0
    norm = 1.0 / max(1.0, psum * 0.5)
    # per-instrument gain so instruments sit at the right relative levels, matching
    # the mixer path. Kept modest and clamped by the hard limiter below so it can
    # never clip.
    norm *= float(inst.get("gain", 1.0))

    two_pi = 2.0 * math.pi
    inc = freq / SAMPLE_RATE
    samples = bytearray()
    seed = 12345
    # per-instrument attack (wind instruments fade in over a longer time)
    atk_sec = inst.get("attack", 0.006)
    if force_short:
        atk_sec = min(atk_sec, 0.01)
    atk = max(1, int(SAMPLE_RATE * atk_sec))
    # The note stops while still faintly audible; fade its last moment so the stop
    # is not a click.
    tail = max(1, min(int(SAMPLE_RATE * 0.03), n // 4))
    # Sustained voices decay more slowly (smaller rate) so they sing; plucked
    # voices decay faster. The single exponential never plateaus, so no cutoff.
    rate = 2.2 if is_sustained else 4.0
    for i in range(n):
        if i < atk:
            env = i / float(atk)
        else:
            env = math.exp(-rate * (i / float(SAMPLE_RATE)) / max(0.05, decay))
            if env <= 0.0005:
                break
        if n - i < tail:
            env *= (n - i) / float(tail)
        phase = two_pi * inc * i
        s = 0.0
        for k, amp in enumerate(partials):
            if amp > 0:
                s += amp * math.sin(phase * (k + 1))
        s *= norm
        if noise_amt:
            seed = (1103515245 * seed + 12345) & 0x7fffffff
            s += ((seed / 0x3fffffff) - 1.0) * noise_amt
        val = int(max(-1.0, min(1.0, s * env * MAX_AMPL)) * 32767)
        samples += struct.pack("<h", val)
    return bytes(samples)


def _wav_bytes(pcm):
    """Wrap PCM in a minimal WAV container."""
    data_len = len(pcm)
    header = b"RIFF"
    header += struct.pack("<I", 36 + data_len)
    header += b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, SAMPLE_RATE,
                          SAMPLE_RATE * 2, 2, 16)
    header += b"data"
    header += struct.pack("<I", data_len)
    return header + pcm


class Synth(object):
    """Renders and plays notes. Caches rendered WAV per (instrument, frequency
    rounded) so repeated notes are instant. Plays via winmm with the
    SND_ASYNC flag so notes overlap."""

    def __init__(self):
        self._cache = {}
        self._lock = threading.Lock()
        self._tmpdir = tempfile.mkdtemp(prefix="maqamkbd_")
        self._fileseq = 0
        self._winmm = None
        if _HAVE_WINMM:
            try:
                self._winmm = ctypes.windll.winmm
                # declare PlaySoundW's signature so the 64-bit pointer to the
                # filename isn't truncated (the cause of silent fallback audio)
                self._winmm.PlaySoundW.argtypes = [
                    ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
                self._winmm.PlaySoundW.restype = ctypes.c_bool
            except Exception:
                self._winmm = None
        # Try the real-time mixer (true simultaneous drone + notes + rhythm).
        # We only adopt it if it opened cleanly AND its streaming thread is
        # actually running without error. Otherwise we use the simple winmm
        # file player (the path that produced sound in earlier versions), so
        # there is always audio even if waveOut streaming fails on this machine.
        self._mixer = None
        self._use_mixer = False
        try:
            import mixer as _mixmod
            mx = _mixmod.Mixer()
            import time as _t
            _t.sleep(0.15)  # let the streaming thread write its first buffers
            if mx.available and not mx.last_error:
                self._mixer = mx
                self._use_mixer = True
            else:
                try:
                    mx.close()
                except Exception:
                    pass
        except Exception:
            self._mixer = None
            self._use_mixer = False
        self._master = 0.9

    def has_mixer(self):
        return self._mixer is not None

    def set_master(self, level):
        """Set master output level 0.0-1.0 (applied by the mixer)."""
        try:
            level = max(0.05, min(1.0, float(level)))
        except Exception:
            return
        self._master = level
        if self._mixer is not None:
            try:
                self._mixer.set_master(level)
            except Exception:
                pass

    def set_master_rack(self, rack):
        """Run an fx.Rack on the live sound (None = no effects). Returns True if
        this machine's output can do it."""
        if self._mixer is None:
            return False
        try:
            return bool(self._mixer.set_master_rack(rack))
        except Exception:
            return False

    def set_reverb(self, on, mix=None):
        """Enable/disable reverb on the mixer (no effect on the file fallback)."""
        if self._mixer is not None:
            try:
                self._mixer.set_reverb(on, mix)
            except Exception:
                pass

    def set_stereo_width(self, on):
        """Turn true-stereo widening on or off on the mixer. When on, the engine's
        output is decorrelated between left and right so it sounds like a real
        stereo instrument rather than the same mono signal in both speakers."""
        if self._mixer is not None:
            try:
                self._mixer.set_stereo_width(on)
            except Exception:
                pass

    def set_echo(self, on, mix=None, feedback=None, time_ms=None):
        """Enable/disable the stereo echo (delay) on the mixer."""
        if self._mixer is not None:
            try:
                self._mixer.set_echo(on, mix, feedback, time_ms)
            except Exception:
                pass

    def set_pitch_bend(self, semitones):
        """Bend all sounding notes by a number of semitones (the pitch wheel)."""
        if self._mixer is not None:
            try:
                self._mixer.set_pitch_bend(semitones)
            except Exception:
                pass

    def _key(self, inst_idx, freq, short):
        # to a tenth of a cent: a step fixed in Hz is several cents on a low note,
        # and would hand back a neighbouring quarter tone's rendering
        return (inst_idx, int(round(12000.0 * math.log(max(freq, 1.0), 2))),
                1 if short else 0)

    def _wav_path(self, inst_idx, freq, short=False):
        key = self._key(inst_idx, freq, short)
        with self._lock:
            path = self._cache.get(key)
            if path and os.path.exists(path):
                return path
            pcm = _render_pcm(freq, INSTRUMENTS[inst_idx], force_short=short)
            wav = _wav_bytes(pcm)
            self._fileseq += 1
            path = os.path.join(self._tmpdir, "n%d.wav" % self._fileseq)
            try:
                with open(path, "wb") as f:
                    f.write(wav)
                self._cache[key] = path
            except Exception:
                return None
            return path

    def play(self, inst_idx, freq, short=False, loop=False, pan=0.0, velocity=None):
        """Play a note. Uses the real-time mixer (overlaps with drone/rhythm)
        when available, else the winmm file player. short=True forces a
        decaying (no-sustain) version. loop=True sustains a continuous tone
        until released (returns a handle for release); only meaningful with
        the mixer. pan places the note in the stereo image (-1 left .. +1 right).
        velocity (1..127) scales the loudness so notes and tracks that a MIDI
        file mixes softer actually sound softer. Returns a voice handle or None."""
        if self._mixer is not None:
            inst = INSTRUMENTS[inst_idx]
            octave = inst.get("octave", 0)
            f = freq * (2 ** octave) if octave else freq
            sustain = inst.get("sustain", False) and not short
            decay = inst.get("decay", 1.4)
            if short:
                decay = min(decay, 1.2)
            attack = inst.get("attack", 0.006)
            breath = inst.get("breath", False)
            bright = inst.get("bright", 2.5)
            detune = inst.get("detune", 0.0)
            swell = inst.get("swell", 0.0)
            vibrato = inst.get("vibrato", 0.0)
            vib_depth = inst.get("vib_depth", 0.0)
            if short:
                attack = min(attack, 0.01)  # short mode = crisp onset
                breath = False
            # scale loudness by velocity. A gentle curve (not linear) matches how
            # MIDI velocity maps to perceived loudness, so soft notes are clearly
            # softer without vanishing. Full velocity keeps the original level.
            # A per-instrument gain balances the instruments against each other, so
            # that (for example) a flute and a trumpet sit at the right relative
            # levels the way they would on a real soundfont — instead of every
            # instrument playing at the same raw loudness.
            inst_gain = float(inst.get("gain", 1.0))
            base = 0.22 * inst_gain
            amp = base
            if velocity is not None:
                v = max(1, min(127, int(velocity))) / 127.0
                amp = base * (0.25 + 0.75 * (v * v))
            return self._mixer.add_voice(f, inst.get("partials", [1]), decay,
                                         sustain, inst.get("noise", 0.0),
                                         amp=amp, loop=loop,
                                         attack=attack, breath=breath, bright=bright,
                                         detune=detune, swell=swell,
                                         vibrato=vibrato, vib_depth=vib_depth, pan=pan,
                                         bend=True)
        path = self._wav_path(inst_idx, freq, short)
        if not path or not self._winmm:
            return None
        # SND_FILENAME=0x00020000, SND_ASYNC=0x0001, SND_NODEFAULT=0x0002
        flags = 0x00020000 | 0x0001 | 0x0002
        try:
            self._winmm.PlaySoundW(ctypes.c_wchar_p(path), 0, flags)
        except Exception:
            pass
        return None

    def release(self, handle):
        """Release a looped/held voice (mixer only)."""
        if self._mixer is not None and handle is not None:
            try:
                self._mixer.release_voice(handle)
            except Exception:
                pass

    def play_tone(self, freq, partials=None, decay=0.3, sustain=False, amp=0.22,
                  loop=False, attack=0.02, breath=False):
        """Play a one-off tone not tied to an instrument (percussion, drone,
        preview). Uses the mixer when available. loop=True makes a continuous
        tone that rings until released; returns a handle for release."""
        if self._mixer is not None:
            return self._mixer.add_voice(freq, partials or [1], decay, sustain,
                                         0.0, amp=amp, loop=loop,
                                         attack=attack, breath=breath)
        if not self._winmm:
            return None
        inst = {"partials": partials or [1], "decay": decay, "sustain": sustain}
        pcm = _render_pcm(freq, inst)
        wav = _wav_bytes(pcm)
        self._fileseq += 1
        path = os.path.join(self._tmpdir, "t%d.wav" % self._fileseq)
        try:
            with open(path, "wb") as f:
                f.write(wav)
            flags = 0x00020000 | 0x0001 | 0x0002
            self._winmm.PlaySoundW(ctypes.c_wchar_p(path), 0, flags)
        except Exception:
            pass
        return None

    def play_drum(self, midi_key, velocity=100, pan=0.0):
        """Play a single General-MIDI drum sound (for the built-in Percussion Kit).
        Uses the same synthesised drum recipes the offline renderer and MIDI player
        use, so a kick sounds like a kick, a snare like a snare, and so on. A drum
        is a short one-shot; it decays on its own, so there is nothing to release.
        Returns None (drums are fire-and-forget)."""
        spec = _drum_spec(int(midi_key))
        freq, partials, decay_s, noise, amp = spec
        vel = max(1, min(127, int(velocity))) / 127.0
        a = amp * (0.4 + 0.6 * vel) * MAX_AMPL
        if self._mixer is not None:
            try:
                return self._mixer.add_voice(freq, partials, decay_s, False,
                                             noise, amp=a, loop=False,
                                             attack=0.001, pan=pan)
            except Exception:
                return None
        # no mixer: render a short PCM and play it as a file
        if not self._winmm:
            return None
        inst = {"partials": partials, "decay": decay_s, "sustain": False,
                "noise": noise}
        try:
            pcm = _render_pcm(freq, inst, force_short=True)
            wav = _wav_bytes(pcm)
            self._fileseq += 1
            path = os.path.join(self._tmpdir, "d%d.wav" % self._fileseq)
            with open(path, "wb") as f:
                f.write(wav)
            self._winmm.PlaySoundW(ctypes.c_wchar_p(path), 0,
                                   0x00020000 | 0x0001 | 0x0002)
        except Exception:
            pass
        return None

    def stop_all(self):
        """Stop all sound immediately."""
        if self._mixer is not None:
            self._mixer.clear_voices()
        if self._winmm:
            try:
                self._winmm.PlaySoundW(None, 0, 0)
            except Exception:
                pass

    def render_drone_file(self, freq):
        """Render a long, smooth, looping tonic drone (saw-ish, low) to a file
        and return its path. Cached per frequency."""
        key = ("drone", int(round(freq * 2)))
        with self._lock:
            path = self._cache.get(key)
            if path and os.path.exists(path):
                return path
            # a long sustained tone with gentle harmonics, low register
            inst = {"partials": [1, 0.5, 0.33, 0.22, 0.14, 0.08],
                    "decay": 3.0, "sustain": True}
            # render ~2 seconds; it will be looped by the player thread
            pcm = _render_pcm(freq, inst, dur=2.0)
            wav = _wav_bytes(pcm)
            self._fileseq += 1
            path = os.path.join(self._tmpdir, "drone%d.wav" % self._fileseq)
            try:
                with open(path, "wb") as f:
                    f.write(wav)
                self._cache[key] = path
            except Exception:
                return None
            return path

    def cleanup(self):
        if self._mixer is not None:
            try:
                self._mixer.close()
            except Exception:
                pass
        try:
            for p in list(self._cache.values()):
                try:
                    os.remove(p)
                except Exception:
                    pass
            os.rmdir(self._tmpdir)
        except Exception:
            pass
