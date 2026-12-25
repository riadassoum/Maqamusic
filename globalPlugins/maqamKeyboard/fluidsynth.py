# -*- coding: UTF-8 -*-
"""FluidSynth backend — a real, mature SoundFont synthesizer.

Maqamusic has always synthesised its own sound in pure Python so that it needs
nothing but NVDA. That stays true: this module is entirely optional. But if the
user drops one LGPL DLL next to the add-on, Maqamusic can hand SoundFont playback
to FluidSynth instead, and the difference is not subtle.

Why this is worth having
------------------------
FluidSynth has been the reference open-source SF2 synthesizer for twenty years.
Compared with our own pure-Python engine it brings:

  * correct, well-tested SF2 sample looping — our own loop handling is where a
    faint click at the loop point has been hard to chase down;
  * a reliable master gain that applies to everything, immediately;
  * proper SF2 modulators, filters and envelopes, implemented by people who did
    nothing else for two decades;
  * enough speed that polyphony and latency stop being a worry at all.

Licensing
---------
FluidSynth is LGPL-2.1. The project's own licensing FAQ states that dynamic
linking against a separately shipped .dll satisfies the LGPL, provided the user
can replace that DLL independently. We load it at run time with ctypes and never
bundle or statically link it, so that condition is met by construction — and
LGPL-2.1 is compatible with this add-on's GPL-2.

Requirements
------------
64-bit libfluidsynth-3.dll, matching 64-bit NVDA (2026.1 and later). Maqamusic
3.3 targets 64-bit NVDA only, so there is no 32-bit case to worry about.
"""

import array
import ctypes
import os


DLL_NAMES = ("libfluidsynth-3.dll", "libfluidsynth-2.dll", "libfluidsynth.dll",
             "fluidsynth.dll")


def _search_dirs(extra=None):
    """Where we look for the DLL: the add-on's own native folder first, then
    anything the user nominated, then the PATH."""
    dirs = []
    if extra:
        dirs.extend([d for d in extra if d])
    here = os.path.dirname(os.path.abspath(__file__))
    dirs.append(os.path.join(here, "native"))
    dirs.append(here)
    v = os.environ.get("MAQAMUSIC_NATIVE_DIR")
    if v:
        dirs.append(v)
    for p in os.environ.get("PATH", "").split(os.pathsep):
        if p:
            dirs.append(p)
    seen = set()
    out = []
    for d in dirs:
        if d and d not in seen and os.path.isdir(d):
            seen.add(d)
            out.append(d)
    return out


class FluidSynth(object):
    """A thin, careful ctypes wrapper around libfluidsynth.

    Every entry point is declared with explicit argtypes and restype. That is not
    pedantry: on 64-bit Python an undeclared restype defaults to int, which
    silently truncates a returned pointer to 32 bits and hands you a corrupt
    handle. Declaring them is the difference between working and crashing."""

    def __init__(self):
        self.lib = None
        self.settings = None
        self.synth = None
        self.driver = None
        self.sfont_id = -1
        self.path = ""
        self.available = False
        self.last_error = ""
        self._gain = 0.6

    # -- loading ---------------------------------------------------------
    def load_library(self, extra_dirs=None):
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.last_error = ("This build of Maqamusic needs 64-bit NVDA "
                               "(2026.1 or later).")
            return False
        for d in _search_dirs(extra_dirs):
            for name in DLL_NAMES:
                p = os.path.join(d, name)
                if not os.path.isfile(p):
                    continue
                try:
                    # add the folder to the DLL search path so FluidSynth's own
                    # dependencies (glib etc.) resolve from beside it
                    try:
                        os.add_dll_directory(d)
                    except Exception:
                        pass
                    lib = ctypes.CDLL(p)
                except Exception as e:
                    self.last_error = "%s: %s" % (name, e)
                    continue
                self.lib = lib
                self.path = p
                try:
                    self._declare()
                except Exception as e:
                    self.last_error = "declaring FluidSynth functions: %s" % e
                    self.lib = None
                    continue
                return True
        if not self.last_error:
            self.last_error = "libfluidsynth-3.dll was not found"
        return False

    def _declare(self):
        L = self.lib
        c_vp, c_i, c_d, c_cp, c_f = (ctypes.c_void_p, ctypes.c_int,
                                     ctypes.c_double, ctypes.c_char_p,
                                     ctypes.c_float)
        L.new_fluid_settings.restype = c_vp
        L.new_fluid_settings.argtypes = []
        L.delete_fluid_settings.argtypes = [c_vp]
        L.fluid_settings_setnum.argtypes = [c_vp, c_cp, c_d]
        L.fluid_settings_setnum.restype = c_i
        L.fluid_settings_setint.argtypes = [c_vp, c_cp, c_i]
        L.fluid_settings_setint.restype = c_i
        L.fluid_settings_setstr.argtypes = [c_vp, c_cp, c_cp]
        L.fluid_settings_setstr.restype = c_i
        L.new_fluid_synth.argtypes = [c_vp]
        L.new_fluid_synth.restype = c_vp
        L.delete_fluid_synth.argtypes = [c_vp]
        L.new_fluid_audio_driver.argtypes = [c_vp, c_vp]
        L.new_fluid_audio_driver.restype = c_vp
        L.delete_fluid_audio_driver.argtypes = [c_vp]
        L.fluid_synth_sfload.argtypes = [c_vp, c_cp, c_i]
        L.fluid_synth_sfload.restype = c_i
        L.fluid_synth_sfunload.argtypes = [c_vp, c_i, c_i]
        L.fluid_synth_sfunload.restype = c_i
        L.fluid_synth_noteon.argtypes = [c_vp, c_i, c_i, c_i]
        L.fluid_synth_noteon.restype = c_i
        L.fluid_synth_noteoff.argtypes = [c_vp, c_i, c_i]
        L.fluid_synth_noteoff.restype = c_i
        L.fluid_synth_program_select.argtypes = [c_vp, c_i, c_i, c_i, c_i]
        L.fluid_synth_program_select.restype = c_i
        L.fluid_synth_pitch_bend.argtypes = [c_vp, c_i, c_i]
        L.fluid_synth_pitch_bend.restype = c_i
        L.fluid_synth_pitch_wheel_sens.argtypes = [c_vp, c_i, c_i]
        L.fluid_synth_pitch_wheel_sens.restype = c_i
        L.fluid_synth_cc.argtypes = [c_vp, c_i, c_i, c_i]
        L.fluid_synth_cc.restype = c_i
        L.fluid_synth_set_gain.argtypes = [c_vp, c_f]
        L.fluid_synth_set_gain.restype = None
        L.fluid_synth_all_notes_off.argtypes = [c_vp, c_i]
        L.fluid_synth_all_notes_off.restype = c_i
        L.fluid_synth_all_sounds_off.argtypes = [c_vp, c_i]
        L.fluid_synth_all_sounds_off.restype = c_i
        L.fluid_synth_system_reset.argtypes = [c_vp]
        L.fluid_synth_system_reset.restype = c_i
        L.fluid_synth_set_gen.argtypes = [c_vp, c_i, c_i, c_f]
        L.fluid_synth_set_gen.restype = c_i
        # writing audio to a buffer, for offline rendering
        try:
            L.fluid_synth_write_s16.argtypes = [c_vp, c_i, c_vp, c_i, c_i,
                                                c_vp, c_i, c_i]
            L.fluid_synth_write_s16.restype = c_i
            L.fluid_synth_write_float.argtypes = L.fluid_synth_write_s16.argtypes
            L.fluid_synth_write_float.restype = c_i
        except Exception:
            pass

    # -- lifecycle -------------------------------------------------------
    def start(self, soundfont_path=None, sample_rate=44100, gain=0.6,
              extra_dirs=None, audio_driver=None, polyphony=256, live=True,
              channels=16):
        """Create the synth and, unless live is False, open the audio device.
        channels is a multiple of 16. Check .driver to know whether sound is
        actually coming out, and .sfont_id >= 0 for a loaded SoundFont."""
        if self.lib is None and not self.load_library(extra_dirs):
            return False
        L = self.lib
        try:
            self.settings = L.new_fluid_settings()
            if not self.settings:
                self.last_error = "could not create FluidSynth settings"
                return False
            L.fluid_settings_setnum(self.settings, b"synth.sample-rate",
                                    float(sample_rate))
            L.fluid_settings_setint(self.settings, b"synth.polyphony",
                                    int(polyphony))
            L.fluid_settings_setnum(self.settings, b"synth.gain", float(gain))
            L.fluid_settings_setint(self.settings, b"synth.midi-channels",
                                    int(channels))
            # About 23 ms. FluidSynth renders on a thread of its own that Python
            # cannot hold up, so it does not need more.
            L.fluid_settings_setint(self.settings, b"audio.period-size", 256)
            L.fluid_settings_setint(self.settings, b"audio.periods", 4)
            self._gain = gain
            # WASAPI answers fastest but may refuse a rate other than the sound
            # card's own, and most run at 48 kHz; so try that before giving up
            # speed for DirectSound.
            drv = audio_driver or "wasapi"
            tries = [(drv, sample_rate), (drv, 48000), ("dsound", sample_rate)] \
                if live else [(None, sample_rate)]
            for name, rate in tries:
                L.fluid_settings_setnum(self.settings, b"synth.sample-rate", float(rate))
                if name:
                    L.fluid_settings_setstr(self.settings, b"audio.driver",
                                            name.encode("utf-8"))
                if self.synth:
                    L.delete_fluid_synth(self.synth)
                self.synth = L.new_fluid_synth(self.settings)
                if not self.synth:
                    self.last_error = "could not create the FluidSynth synth"
                    self.stop()
                    return False
                if name:
                    self.driver = L.new_fluid_audio_driver(self.settings, self.synth)
                    if self.driver:
                        break
            if soundfont_path:
                self.load_soundfont(soundfont_path)
            self.available = True
            return True
        except Exception as e:
            self.last_error = "starting FluidSynth: %s" % e
            self.stop()
            return False

    def close_output(self):
        """Give the sound device back but keep the synth ready."""
        if self.driver:
            self.lib.delete_fluid_audio_driver(self.driver)
            self.driver = None

    def open_output(self):
        if self.synth and not self.driver:
            self.driver = self.lib.new_fluid_audio_driver(self.settings, self.synth)
        return bool(self.driver)

    def stop(self):
        L = self.lib
        if L is None:
            return
        try:
            if self.driver:
                L.delete_fluid_audio_driver(self.driver)
        except Exception:
            pass
        try:
            if self.synth:
                L.delete_fluid_synth(self.synth)
        except Exception:
            pass
        try:
            if self.settings:
                L.delete_fluid_settings(self.settings)
        except Exception:
            pass
        self.driver = self.synth = self.settings = None
        self.available = False

    # -- soundfonts ------------------------------------------------------
    def load_soundfont(self, path, reset_presets=True):
        if not (self.lib and self.synth) or not path:
            return False
        if not os.path.isfile(path):
            self.last_error = "soundfont not found: %s" % path
            return False
        try:
            sid = self.lib.fluid_synth_sfload(
                self.synth, path.encode("utf-8"), 1 if reset_presets else 0)
            if sid == -1:
                self.last_error = "FluidSynth could not load %s" % path
                return False
            self.sfont_id = sid
            return True
        except Exception as e:
            self.last_error = str(e)
            return False

    # -- playing ---------------------------------------------------------
    def program(self, channel, program, bank=0):
        if not self.synth:
            return False
        try:
            return self.lib.fluid_synth_program_select(
                self.synth, int(channel), self.sfont_id, int(bank),
                int(program)) == 0
        except Exception:
            return False

    def set_bend_range(self, channel, semitones):
        """Set how far the pitch wheel bends. Maqamusic needs this: quarter tones
        are produced by bending, and the SF2 default of two semitones gives poor
        resolution for the small, precise bends a maqam needs."""
        if not self.synth:
            return False
        try:
            return self.lib.fluid_synth_pitch_wheel_sens(
                self.synth, int(channel), int(semitones)) == 0
        except Exception:
            return False

    def note_on(self, channel, key, velocity=100, cents=0.0):
        """Play a note, optionally detuned by `cents` — which is how every
        quarter tone in this add-on is produced.

        The bend is expressed against the channel's current bend range, so
        set_bend_range() must have been called for the cents to land where we
        mean them to."""
        if not self.synth:
            return False
        try:
            if cents:
                self.bend_cents(channel, cents)
            return self.lib.fluid_synth_noteon(
                self.synth, int(channel), int(key), int(velocity)) == 0
        except Exception:
            return False

    def bend_cents(self, channel, cents, bend_range_semitones=2):
        """Bend a channel by an exact number of cents."""
        if not self.synth:
            return False
        try:
            span = float(bend_range_semitones) * 100.0
            frac = max(-1.0, min(1.0, float(cents) / span))
            val = int(round(8192 + frac * 8192))
            val = max(0, min(16383, val))
            return self.lib.fluid_synth_pitch_bend(
                self.synth, int(channel), val) == 0
        except Exception:
            return False

    def tune_cents(self, channel, cents):
        """Offset everything on a channel, sounding or still to come, by an exact
        number of cents. This moves the SF2 fine-tune generator (52) directly. The
        MIDI pitch wheel comes out 1 part in 128 flat in FluidSynth, which is 8
        cents by the end of an octave. FluidSynth drops fractions of a cent, so
        half a cent is added to land on the nearest one."""
        if not self.synth:
            return False
        try:
            return self.lib.fluid_synth_set_gen(
                self.synth, int(channel), 52, float(cents) + 0.5) == 0
        except Exception:
            return False

    def note_off(self, channel, key):
        if not self.synth:
            return False
        try:
            self.lib.fluid_synth_noteoff(self.synth, int(channel), int(key))
            return True
        except Exception:
            return False

    def all_notes_off(self, channel=-1):
        if not self.synth:
            return
        try:
            # -1 means every channel, however many there are
            self.lib.fluid_synth_all_notes_off(self.synth, int(channel))
        except Exception:
            pass

    def all_sounds_off(self, channel=-1):
        """Silence at once, without waiting for release tails."""
        if self.synth:
            try:
                self.lib.fluid_synth_all_sounds_off(self.synth, int(channel))
            except Exception:
                pass

    def cc(self, channel, controller, value):
        if not self.synth:
            return False
        try:
            return self.lib.fluid_synth_cc(self.synth, int(channel),
                                           int(controller), int(value)) == 0
        except Exception:
            return False

    def set_gain(self, gain):
        """Master volume, 0..~10. This is applied by the synth itself to
        everything it produces, immediately — including notes already sounding."""
        if not self.synth:
            return False
        try:
            g = max(0.0, min(10.0, float(gain)))
            self.lib.fluid_synth_set_gain(self.synth, ctypes.c_float(g))
            self._gain = g
            return True
        except Exception:
            return False

    def get_gain(self):
        return self._gain

    def reset(self):
        if self.synth:
            try:
                self.lib.fluid_synth_system_reset(self.synth)
            except Exception:
                pass

    # -- offline rendering -----------------------------------------------
    def render_to_buffer(self, n_frames):
        """Render n_frames of interleaved 16-bit stereo and return it as bytes.
        Used for exporting audio without going near the sound card."""
        if not self.synth or not hasattr(self.lib, "fluid_synth_write_s16"):
            return b""
        try:
            n = int(n_frames)
            buf = (ctypes.c_short * (n * 2))()
            # left starts at offset 0 and right at 1, both with stride 2
            rc = self.lib.fluid_synth_write_s16(
                self.synth, n, ctypes.byref(buf), 0, 2,
                ctypes.byref(buf), 1, 2)
            if rc != 0:
                return b""
            return bytes(bytearray(buf))
        except Exception:
            return b""

    def render_floats(self, n_frames):
        """Like render_to_buffer, but unclipped floats in an array('f'), so a loud
        passage can be turned down afterwards instead of being cut off."""
        buf = (ctypes.c_float * (int(n_frames) * 2))()
        out = array.array("f")
        if self.synth and self.lib.fluid_synth_write_float(
                self.synth, int(n_frames), buf, 0, 2, buf, 1, 2) == 0:
            out.frombytes(memoryview(buf).cast("B"))
        return out

    def describe(self):
        if not self.available:
            return "FluidSynth is not running: %s" % (self.last_error or "not started")
        bits = ["FluidSynth ready"]
        if self.path:
            bits.append(os.path.basename(self.path))
        if self.sfont_id >= 0:
            bits.append("soundfont loaded")
        if self.driver:
            bits.append("live audio")
        else:
            bits.append("no audio device (rendering only)")
        return ", ".join(bits) + "."


# ---------------------------------------------------------------------------
# Where to get the pieces — shown to the user, never fetched automatically
# ---------------------------------------------------------------------------

SETUP_HELP = """Maqamusic can use FluidSynth for SoundFont playback. FluidSynth
is free, open-source software (LGPL). Some builds of Maqamusic already include
it (check "What is installed"); if yours does not, you can add it yourself:

1. Download the 64-bit Windows build of FluidSynth from the official releases:
   https://github.com/FluidSynth/fluidsynth/releases
   Take the file named libfluidsynth-3.dll from the "bin" folder of the archive,
   together with any DLLs beside it.

2. Put those DLLs in a folder called "native" inside the Maqamusic add-on
   folder, or point Maqamusic at them in its settings.

3. Restart NVDA. Maqamusic will use FluidSynth automatically when it is present.

Everything in Maqamusic works without FluidSynth; it is purely an upgrade."""


# Free SoundFonts worth trying, with an honest note on each. Maqamusic bundles
# none of these — they are suggestions the user chooses to download.
SOUNDFONT_SOURCES = [
    ("Musical Artifacts - Arab and Turk instruments",
     "https://musical-artifacts.com/artifacts/258",
     "Oud, qanun, ney, saz and Middle-Eastern percussion in one SF2. The most "
     "directly useful font for this add-on. Note: its author assembled it from "
     "fonts found online whose original licences are unclear, so treat it as "
     "fine for personal use and check before publishing anything commercially."),
    ("Musical Artifacts (whole site)",
     "https://musical-artifacts.com/",
     "A curated library of free instruments where each entry states its licence "
     "- the best place to look for more oriental instruments."),
    ("Sevish - Dr. Yarman's Qanun",
     "https://sevish.com/2015/kanunqanun-soundfont/",
     "A qanun sampled specifically with Turkish and Arabic maqam tuning in mind, "
     "offered freely by its author."),
    ("GeneralUser GS",
     "https://schristiancollins.com/generaluser.php",
     "An excellent, genuinely free general-MIDI font with a permissive licence. "
     "A good all-round replacement for the small bundled font."),
    ("FluidR3 GM",
     "https://member.keymusician.com/Member/FluidR3_GM/index.html",
     "The classic free general-MIDI font (MIT-style licence), large and "
     "well-balanced."),
]


def sources_text():
    """The recommendations as readable lines for the help window."""
    out = ["Free SoundFonts you can use with Maqamusic:", ""]
    for name, url, note in SOUNDFONT_SOURCES:
        out.append(name)
        out.append("  " + url)
        out.append("  " + note)
        out.append("")
    out.append("Maqamusic does not download or bundle any of these; you choose "
               "what to install.")
    return out
