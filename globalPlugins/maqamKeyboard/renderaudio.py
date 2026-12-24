# -*- coding: utf-8 -*-
"""Render a Score (or a loaded MIDI file) to an audio file.

This is the reverse of transcribe.py: it takes the notes and produces sound,
offline (faster or slower than real time, writing straight to a file rather than
the speakers). Two back-ends:

  * "soundfont": use the SoundFont engine's own SF2 sample playback, so the
    rendered audio matches what the SoundFont engine sounds like (the current
    soundfont, including a General MIDI one the user loaded).
  * "builtin": use the built-in synthesised instrument, matching the built-in
    engine's sound.

Output is a WAV by default; MP3/M4A/OGG are produced via FFmpeg when available
(see audiodsp). The render is deterministic and does not touch the audio device.
"""

import math
import array
import time as _time

# How long to pause at each yield point so the rest of the system stays
# responsive during a background render. 0.0005 s (half a millisecond) every 32
# notes is negligible against the render time but keeps foreground apps snappy.
_yield_ms = 0.0005

try:
    from . import audiodsp as _dsp
except Exception:  # pragma: no cover
    import audiodsp as _dsp

# Reuse the built-in engine's own instrument definitions, GM mapping, and drum
# recipes so a rendered file sounds exactly like the add-on's MIDI player. These
# are the very tables the live playback uses; importing them (rather than
# reinventing a generic tone here) is what makes the offline render match what the
# user hears.
try:
    from . import synth as _synth
except Exception:  # pragma: no cover - allow flat import in tests
    try:
        import synth as _synth
    except Exception:
        _synth = None
if _synth is not None:
    _INSTRUMENTS = _synth.INSTRUMENTS
    _MAX_AMPL = getattr(_synth, "MAX_AMPL", 0.28)
else:
    _INSTRUMENTS = []
    _MAX_AMPL = 0.28

try:
    from . import player as _player
except Exception:  # pragma: no cover
    try:
        import player as _player
    except Exception:
        _player = None
if _player is not None:
    _gm_to_inst = _player._gm_to_synth_instrument
    _DRUM_SYNTH = _player._DRUM_SYNTH
    _DRUM_SYNTH_DEFAULT = _player._DRUM_SYNTH_DEFAULT
else:
    _gm_to_inst = None
    _DRUM_SYNTH = {}
    _DRUM_SYNTH_DEFAULT = (250.0, [1], 0.12, 0.6, 0.6)

# The live built-in engine renders every note through the mixer's Voice class,
# which does a bright->dark timbre crossfade, an optional detuned second
# oscillator (musette/chorus), vibrato, breath and swell — none of which a plain
# partial sum reproduces. To make the offline render sound like ACTUAL playback
# (not merely close), we build the very same Voice objects here and call their
# render_into. This is the single most important piece for "the same sound".
try:
    from . import mixer as _mixer
except Exception:  # pragma: no cover
    try:
        import mixer as _mixer
    except Exception:
        _mixer = None
_MIXER_SR = getattr(_mixer, "SAMPLE_RATE", 44100) if _mixer is not None else 44100

SAMPLE_RATE = 44100


class Cancelled(Exception):
    """Raised inside render_score when the caller asks to cancel."""
    pass


# ---------------------------------------------------------------------------
# Offline melodic-note rendering. When the mixer module is available we drive its
# actual Voice class (the exact synthesis used for live playback); otherwise we
# fall back to a simple additive approximation.
# ---------------------------------------------------------------------------


def _build_mixer_voice(freq, velocity, pan, program, loop):
    """Create a mixer.Voice configured for this note EXACTLY as the live built-in
    engine's player would (same GM->instrument mapping, same octave, decay,
    attack, brightness, detune, vibrato, breath, swell, and the same velocity
    amplitude curve). loop mirrors how the live player starts every note as a
    held/looped voice that is released at note-off. Returns the Voice or None."""
    if _mixer is None or not _INSTRUMENTS:
        return None
    if _gm_to_inst is not None:
        inst = _INSTRUMENTS[_gm_to_inst(program)]
    else:
        inst = _INSTRUMENTS[0]
    octave = inst.get("octave", 0)
    f = freq * (2 ** octave) if octave else freq
    sustain = inst.get("sustain", False)
    decay = inst.get("decay", 1.4)
    attack = inst.get("attack", 0.006)
    breath = inst.get("breath", False)
    bright = inst.get("bright", 2.5)
    detune = inst.get("detune", 0.0)
    swell = inst.get("swell", 0.0)
    vibrato = inst.get("vibrato", 0.0)
    vib_depth = inst.get("vib_depth", 0.0)
    # per-instrument gain so instruments sit at the right relative levels (a flute
    # softer than a trumpet, etc.), matching the live built-in engine exactly.
    inst_gain = float(inst.get("gain", 1.0))
    base = 0.22 * inst_gain
    v = max(1, min(127, int(velocity))) / 127.0
    amp = base * (0.25 + 0.75 * (v * v))
    try:
        return _mixer.Voice(f, inst.get("partials", [1]), decay, sustain,
                            inst.get("noise", 0.0), amp=amp, loop=loop,
                            attack=attack, breath=breath, bright=bright,
                            detune=detune, swell=swell, vibrato=vibrato,
                            vib_depth=vib_depth, pan=pan)
    except Exception:
        return None


def _render_builtin_note(buf, start_sample, dur_samples, freq, velocity, pan,
                         n_pairs, program, is_perc):
    """Render one melodic note into the interleaved stereo buffer using the mixer's
    real Voice — the SAME synthesis the add-on uses when it plays the MIDI through
    the built-in engine, so the rendered audio is the same sound, not an
    approximation.

    Playback fidelity detail: the live engine starts each note as a held (looped)
    voice and releases it at note-off. We do the same — the voice loops for the
    note's duration, then we call begin_release() and let its release tail ring —
    so both sustained instruments (which hold for the note length) and plucked ones
    (which decay naturally) behave exactly as in live playback. The Voice renders
    mono; we fold it into the stereo buffer with its own equal-power pan gains,
    exactly as the live mixer does."""
    voice = _build_mixer_voice(freq, velocity, pan, program, loop=True)
    if voice is None:
        return _render_builtin_note_fallback(buf, start_sample, dur_samples,
                                             freq, velocity, pan, n_pairs)
    if start_sample >= n_pairs:
        return
    panl = getattr(voice, "panl", 0.707)
    panr = getattr(voice, "panr", 0.707)
    # cap the total so a stuck voice can't run past the buffer: the held part
    # (dur_samples) plus a generous release/decay tail.
    tail_cap = dur_samples + int(3.0 * SAMPLE_RATE)
    if start_sample + tail_cap > n_pairs:
        tail_cap = n_pairs - start_sample
    if tail_cap <= 0:
        return
    BLK = 2048
    mono = [0.0] * BLK
    done = 0
    released = False
    j = start_sample * 2
    while done < tail_cap:
        if not released and done >= dur_samples:
            try:
                voice.begin_release()
            except Exception:
                pass
            released = True
        take = BLK if (tail_cap - done) >= BLK else (tail_cap - done)
        # clear the scratch region, render this block, then fold mono -> stereo
        # with the voice's own equal-power pan gains. For the shorter final block
        # we render into a right-sized buffer and read back from that same buffer.
        if take == BLK:
            for k in range(BLK):
                mono[k] = 0.0
            scratch = mono
        else:
            scratch = [0.0] * take
        voice.render_into(scratch)
        for k in range(take):
            s = scratch[k]
            buf[j] = buf[j] + s * panl
            buf[j + 1] = buf[j + 1] + s * panr
            j += 2
        done += take
        if getattr(voice, "done", None) and voice.done():
            break


def _render_builtin_note_fallback(buf, start_sample, dur_samples, freq, velocity, pan, n_pairs):
    """Simple additive fallback used only if the mixer module can't be imported."""
    amp = 0.22 * (0.25 + 0.75 * (velocity / 127.0) ** 2)
    total = dur_samples + int(0.4 * SAMPLE_RATE)
    if start_sample >= n_pairs:
        return
    if start_sample + total > n_pairs:
        total = n_pairs - start_sample
    if total <= 0:
        return
    two_pi = 2.0 * math.pi
    inc = two_pi * freq / SAMPLE_RATE
    gl = amp * (0.5 * (1.0 - pan) + 0.5)
    gr = amp * (0.5 * (1.0 + pan) + 0.5)
    j = start_sample * 2
    sin = math.sin
    exp = math.exp
    inv_sr = 1.0 / SAMPLE_RATE
    for i in range(total):
        env = exp(-4.0 * (i * inv_sr) / 0.4)
        if env <= 0.0005:
            break
        s = sin(inc * i) * env
        buf[j] += s * gl
        buf[j + 1] += s * gr
        j += 2


def _render_builtin_drum(buf, start_sample, midi_key, velocity, pan, n_pairs):
    """Render one drum hit (tuned body + noise burst) into the buffer, matching
    the built-in engine's percussion so the rendered file sounds like playback."""
    spec = _DRUM_SYNTH.get(int(midi_key), _DRUM_SYNTH_DEFAULT)
    freq, partials, decay_s, noise, amp = spec
    vel = max(1, min(127, velocity)) / 127.0
    # the live engine scales a drum by amp * (0.4 + 0.6*vel) through play_tone,
    # which applies MAX_AMPL and its own partial normalisation; reproduce that so
    # the drums sit at the SAME level relative to the melodic instruments as they
    # do on playback (this is what fixes percussion being too loud).
    psum = sum(p for p in partials if p > 0) or 1.0
    norm = 1.0 / max(1.0, psum * 0.5)
    a = amp * (0.4 + 0.6 * vel) * _MAX_AMPL * norm
    d = max(0.005, float(decay_s))
    decay_k = math.exp(-6.9078 / (d * SAMPLE_RATE))
    total = int(d * SAMPLE_RATE) + 1
    if start_sample >= n_pairs:
        return
    if start_sample + total > n_pairs:
        total = n_pairs - start_sample
    if total <= 0:
        return
    two_pi = 2.0 * math.pi
    incs = [two_pi * (freq * (i + 1)) / SAMPLE_RATE for i, av in enumerate(partials) if av > 0]
    pamp = [float(av) for av in partials if av > 0]
    phase = [0.0] * len(incs)
    np_ = len(incs) if incs else 1
    inv_np = 1.0 / np_
    gl = a * (0.5 * (1.0 - pan) + 0.5)
    gr = a * (0.5 * (1.0 + pan) + 0.5)
    namt = float(noise)
    one_minus_n = 1.0 - namt
    rng = 0x2545F491 ^ (int(freq) * 2654435761 & 0xFFFFFFFF)
    env = 1.0
    j = start_sample * 2
    nrange = range(len(incs))
    sin = math.sin
    for i in range(total):
        if env <= 1.0e-4:
            break
        s = 0.0
        for k in nrange:
            p = phase[k] + incs[k]
            phase[k] = p
            s += pamp[k] * sin(p)
        s *= inv_np
        if namt > 0.0:
            rng ^= (rng << 13) & 0xFFFFFFFF
            rng ^= rng >> 17
            rng ^= (rng << 5) & 0xFFFFFFFF
            s = s * one_minus_n + ((rng / 2147483648.0) - 1.0) * namt
        vl = s * env
        buf[j] += vl * gl
        buf[j + 1] += vl * gr
        env *= decay_k
        j += 2


def _iter_notes(score):
    """Yield (start_tick, dur_tick, midi, cents, velocity, pan, program, is_perc)
    for every note in the score, across all tracks."""
    for t in getattr(score, "tracks", []):
        prog = getattr(t, "program", 0)
        perc = getattr(t, "is_percussion", False)
        pan = getattr(t, "pan", 0.0)
        for note in getattr(t, "notes", []):
            yield (note.start, note.duration, note.pitch_midi,
                   getattr(note, "cents", 0), note.velocity, pan, prog, perc)


def _note_freq(midi, cents, a4):
    return a4 * (2.0 ** ((midi + cents / 100.0 - 69) / 12.0))


def render_score(score, out_path, backend="builtin", sf_engine=None,
                 a4=440.0, tail_seconds=1.0, bitrate="192k", progress=None,
                 should_cancel=None, stereo_width=True, master_fx=None):
    """Render a Score to an audio file.

    backend: "builtin" (real built-in instrument timbres) or "soundfont" (uses the
    passed sf_engine's SF2 samples). If "soundfont" is requested but no usable
    engine is supplied, we fall back to "builtin".

    stereo_width: when True (and rendering with the built-in backend), apply the
    same short Haas decorrelation the live built-in engine uses, so the file sounds
    as wide as playback instead of an identical mono signal in both channels.

    should_cancel, if given, is polled during rendering; if it returns True we
    raise Cancelled so the caller can clean up.

    Returns (out_path_written, info_dict).
    """
    tempo = getattr(score, "tempo", 120) or 120
    tpq = getattr(score, "ticks_per_quarter", 480) or 480
    sec_per_tick = 60.0 / (tempo * tpq)

    # total length
    end_tick = 0
    n_notes = 0
    for (st, du, mid, ce, ve, pan, prog, perc) in _iter_notes(score):
        end_tick = max(end_tick, st + du)
        n_notes += 1
    total_seconds = end_tick * sec_per_tick + tail_seconds
    n_pairs = int(total_seconds * SAMPLE_RATE)
    # Use a typed double array instead of a Python list: this stores each sample
    # as 8 raw bytes rather than a full Python float object (~28 bytes), cutting
    # the memory used by the mix buffer to roughly a third and making the whole
    # render lighter on RAM. array also initialises to zero cheaply.
    buf = array.array('d', bytes(8 * n_pairs * 2))

    use_sf = (backend == "soundfont" and sf_engine is not None
              and getattr(sf_engine, "available", False)
              and hasattr(sf_engine, "render_note_offline"))

    done = 0
    for (st, du, mid, ce, ve, pan, prog, perc) in _iter_notes(score):
        start_sample = int(st * sec_per_tick * SAMPLE_RATE)
        dur_samples = max(1, int(du * sec_per_tick * SAMPLE_RATE))
        if use_sf:
            # the SoundFont engine renders both melodic notes and its own drum
            # kit (or a synthesised kit when the font has none)
            freq = _note_freq(mid, ce, a4)
            try:
                sf_engine.render_note_offline(buf, start_sample, dur_samples,
                                              freq, ve, pan, prog, perc, mid,
                                              SAMPLE_RATE)
            except Exception:
                if perc:
                    _render_builtin_drum(buf, start_sample, mid, ve, pan, n_pairs)
                else:
                    _render_builtin_note(buf, start_sample, dur_samples,
                                         freq, ve, pan, n_pairs, prog, perc)
        else:
            # built-in backend: melodic notes use the real instrument timbres and
            # percussion uses the drum synthesiser, both at the same levels the
            # live MIDI player uses, so the rendered audio matches playback.
            if perc:
                _render_builtin_drum(buf, start_sample, mid, ve, pan, n_pairs)
            else:
                freq = _note_freq(mid, ce, a4)
                _render_builtin_note(buf, start_sample, dur_samples,
                                     freq, ve, pan, n_pairs, prog, perc)
        done += 1
        if done % 32 == 0:
            if should_cancel is not None:
                try:
                    if should_cancel():
                        raise Cancelled()
                except Cancelled:
                    raise
                except Exception:
                    pass
            # notes are ~70% of the work; encoding is the rest
            if progress is not None and n_notes:
                try:
                    progress(0.7 * done / float(n_notes))
                except Exception:
                    pass
            # briefly release the GIL / CPU so the rest of the system stays
            # responsive while this runs in the background. A short sleep every so
            # often is enough to let foreground apps breathe without noticeably
            # slowing a render that processes thousands of notes.
            if _yield_ms > 0.0:
                _time.sleep(_yield_ms)

    # stereo width: reproduce the built-in engine's default widening so the file
    # sounds like playback rather than the same mono signal in both channels. It
    # decorrelates the two channels with two short delays (~10 ms and ~17 ms),
    # exactly as the live mixer does. Only for the built-in backend (the SoundFont
    # engine already renders true stereo samples).
    if stereo_width and not use_sf and len(buf) >= 4:
        dL = max(1, int(SAMPLE_RATE * 0.010))
        dR = max(1, int(SAMPLE_RATE * 0.017))
        wbufL = [0.0] * dL
        wbufR = [0.0] * dR
        posL = 0
        posR = 0
        npair = len(buf) // 2
        k = 0
        for i in range(npair):
            left = buf[k]
            right = buf[k + 1]
            # the centre (mono) part gets decorrelated; any pan difference is kept
            # so panned instruments stay where they are.
            c = (left + right) * 0.5
            side = (left - right) * 0.5
            dl = wbufL[posL]
            dr = wbufR[posR]
            wbufL[posL] = c
            wbufR[posR] = c
            posL += 1
            if posL >= dL:
                posL = 0
            posR += 1
            if posR >= dR:
                posR = 0
            buf[k] = (c - 0.35 * dl) + side
            buf[k + 1] = (c - 0.35 * dr) - side
            k += 2

    if progress is not None:
        try:
            progress(0.75)
        except Exception:
            pass

    # ---- master effects rack -------------------------------------------
    # This is where an EQ, compressor, delay and so on are finally APPLIED to
    # real samples. The mixer has always been able to store an EQ curve, but
    # nothing ever filtered a single sample with it, because the note/velocity
    # path simply cannot express per-band filtering. Here we have audio, so we
    # can. De-interleave, run the rack on each side, interleave back.
    if master_fx is not None and getattr(master_fx, "has_any", lambda: False)():
        try:
            npair = len(buf) // 2
            L = [0.0] * npair
            R = [0.0] * npair
            for i in range(npair):
                L[i] = buf[2 * i]
                R[i] = buf[2 * i + 1]
            master_fx.process_stereo(L, R)
            for i in range(npair):
                buf[2 * i] = L[i]
                buf[2 * i + 1] = R[i]
            del L, R
        except Exception:
            # an effect must never be able to lose the user's render
            pass

    # normalise to avoid clipping (leave a little headroom). max/min over the
    # array use fast C-level builtins instead of a Python loop.
    try:
        peak = max(max(buf), -min(buf)) if len(buf) else 0.0
    except ValueError:
        peak = 0.0
    if peak > 0.89:
        g = 0.89 / peak
        for i in range(len(buf)):
            buf[i] *= g

    if progress is not None:
        try:
            progress(0.85)
        except Exception:
            pass
    written = _dsp.save_audio(buf, out_path, SAMPLE_RATE, stereo=True, bitrate=bitrate)
    if progress is not None:
        try:
            progress(1.0)
        except Exception:
            pass
    info = {
        "notes": n_notes,
        "duration_seconds": total_seconds,
        "backend": "soundfont" if use_sf else "builtin",
        "path": written,
    }
    # Release the big mix buffer promptly and hand the memory back, so a render
    # doesn't leave a large footprint sitting around to slow later live playback
    # (a long song's buffer can be tens of megabytes). We drop our reference and
    # ask the garbage collector to reclaim it now rather than whenever it next
    # runs. If we used a shared SoundFont engine, clear the lookup-cache entries
    # this render added so live playback starts from a clean, small cache.
    try:
        del buf
    except Exception:
        pass
    if use_sf and sf_engine is not None:
        try:
            sf_engine.forget_render_caches()
        except Exception:
            pass
    try:
        import gc
        gc.collect()
    except Exception:
        pass
    return written, info
