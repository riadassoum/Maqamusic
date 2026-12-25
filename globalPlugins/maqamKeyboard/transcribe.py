# -*- coding: utf-8 -*-
"""Audio -> MIDI transcription, in pure Python (no numpy).

This turns a recording (WAV, or MP3/other via FFmpeg) into a Maqamusic Score of
notes. It is an honest signal-processing transcriber, not a neural network: it is
good on clean, monophonic or lightly-polyphonic material (a solo oud, ney, voice,
violin, piano line) and rougher on dense full-band mixes — as promised.

Pipeline:
  1. Load audio to mono floats (audiodsp handles WAV directly, MP3 via FFmpeg).
  2. Short-time Fourier transform with a large Hann window and hop, giving a
     spectrogram (a list of magnitude frames).
  3. Per frame, find spectral peaks with parabolic interpolation for sub-bin
     frequency accuracy.
  4. Multi-pitch estimation per frame by harmonic-sum salience: for each candidate
     fundamental, sum the energy at its harmonics; greedily pick the strongest
     fundamentals and subtract their harmonic energy so octaves/overtones of an
     already-chosen note aren't re-detected.
  5. Track those per-frame pitches across time into continuous notes (onset when a
     pitch appears, offset when it disappears), with a minimum duration.
  6. Quantise each note's frequency to a MIDI note + cents. In maqam mode the
     cents are kept (quarter tones preserved); in chromatic mode they're rounded.

Everything is tuned to be robust rather than maximal: conservative thresholds, so
it under-detects rather than spraying spurious notes.
"""

import math
import time as _time

try:
    from . import audiodsp as _dsp
except Exception:  # pragma: no cover - allow flat import in tests
    import audiodsp as _dsp

try:
    from . import score as _score_mod
except Exception:  # pragma: no cover
    import score as _score_mod


# analysis parameters (chosen for a good speed/accuracy balance in pure Python)
FRAME_SIZE = 4096        # FFT window: ~93 ms at 44.1 kHz -> ~10.8 Hz bins
HOP_SIZE = 2048          # 2x overlap -> ~46 ms steps; half the frames of a 4x
                         # overlap, so transcription is about twice as fast and
                         # lighter, with time resolution still fine for notes.
MIN_FREQ = 55.0          # A1 — below this we don't trust the estimate
MAX_FREQ = 2093.0        # C7
MAX_POLYPHONY = 6        # most simultaneous notes we'll pull from one frame
HARMONICS = 8            # harmonics summed for salience
MIN_NOTE_FRAMES = 3      # a note must persist this many frames (~70 ms)
SALIENCE_FLOOR = 0.04    # fraction of the frame's peak salience to count as a note


class Cancelled(Exception):
    """Raised inside transcribe_file when the caller asks to cancel."""
    pass


def _parabolic_peak(mag, k):
    """Refine a spectral peak at bin k by parabolic interpolation over its
    neighbours. Returns (interpolated_bin, interpolated_magnitude)."""
    if k <= 0 or k >= len(mag) - 1:
        return float(k), mag[k]
    a = mag[k - 1]
    b = mag[k]
    c = mag[k + 1]
    denom = (a - 2.0 * b + c)
    if denom == 0.0:
        return float(k), b
    p = 0.5 * (a - c) / denom
    if p > 0.5:
        p = 0.5
    elif p < -0.5:
        p = -0.5
    return k + p, b - 0.25 * (a - c) * p


def _find_peaks(mag, sr, n, min_mag):
    """Return a list of (freq_hz, magnitude) spectral peaks above min_mag, with
    sub-bin frequency accuracy."""
    peaks = []
    lo = max(1, int(MIN_FREQ * n / sr) - 1)
    hi = min(len(mag) - 1, int(MAX_FREQ * 1.1 * n / sr) + 1)
    for k in range(lo, hi):
        m = mag[k]
        if m < min_mag:
            continue
        if m >= mag[k - 1] and m >= mag[k + 1]:
            bin_f, bin_m = _parabolic_peak(mag, k)
            freq = bin_f * sr / n
            if MIN_FREQ <= freq <= MAX_FREQ:
                peaks.append((freq, bin_m))
    return peaks


def _salience(freq, peaks):
    """Harmonic-sum salience of a candidate fundamental: how much peak energy sits
    at freq, 2*freq, 3*freq, ... Each harmonic is matched to the nearest peak
    within a small tolerance and weighted so lower harmonics count more."""
    total = 0.0
    for h in range(1, HARMONICS + 1):
        target = freq * h
        if target > MAX_FREQ * 1.2:
            break
        tol = target * 0.03  # 3% tolerance (~half a semitone)
        best = 0.0
        for (pf, pm) in peaks:
            if abs(pf - target) <= tol:
                if pm > best:
                    best = pm
        total += best / h  # weight lower harmonics more
    return total


def _estimate_pitches(peaks):
    """Greedy multi-pitch estimation. Repeatedly pick the candidate fundamental
    with the highest harmonic salience, record it, then suppress its harmonics
    from the peak list so its overtones/octave aren't picked again."""
    if not peaks:
        return []
    # candidate fundamentals: every peak is a possible fundamental, plus its
    # sub-octaves (a strong peak might be the 2nd harmonic of a lower note)
    cands = set()
    for (pf, pm) in peaks:
        cands.add(round(pf, 1))
        if pf / 2.0 >= MIN_FREQ:
            cands.add(round(pf / 2.0, 1))
    cand_list = sorted(cands)

    working = list(peaks)
    chosen = []
    for _ in range(MAX_POLYPHONY):
        best_f = None
        best_s = 0.0
        for f in cand_list:
            s = _salience(f, working)
            if s > best_s:
                best_s = s
                best_f = f
        if best_f is None or best_s <= 0.0:
            break
        chosen.append((best_f, best_s))
        # suppress this fundamental's harmonics from the working peak set
        newpeaks = []
        for (pf, pm) in working:
            supp = False
            for h in range(1, HARMONICS + 1):
                if abs(pf - best_f * h) <= best_f * h * 0.03:
                    supp = True
                    break
            if not supp:
                newpeaks.append((pf, pm))
        working = newpeaks
        if not working:
            break
    return chosen


def _freq_to_midi_cents(freq, a4=440.0):
    """Convert a frequency to (midi_note, cents_offset in -50..50)."""
    if freq <= 0:
        return 69, 0
    midi_f = 69.0 + 12.0 * math.log(freq / float(a4), 2.0)
    midi = int(round(midi_f))
    cents = int(round((midi_f - midi) * 100.0))
    # keep cents in a tidy range
    while cents > 50:
        midi += 1
        cents -= 100
    while cents < -50:
        midi -= 1
        cents += 100
    return midi, cents


class _NoteTrack(object):
    """A note being tracked across frames before it is finalised."""
    __slots__ = ("midi", "cents_sum", "n", "start_frame", "last_frame",
                 "vel_sum", "freq_sum")

    def __init__(self, midi, cents, frame, salience):
        self.midi = midi
        self.cents_sum = cents
        self.freq_sum = 0.0
        self.n = 1
        self.start_frame = frame
        self.last_frame = frame
        self.vel_sum = salience

    def update(self, cents, frame, salience, freq):
        self.cents_sum += cents
        self.freq_sum += freq
        self.vel_sum += salience
        self.n += 1
        self.last_frame = frame


def transcribe_file(path, a4=440.0, maqam_mode=True, progress=None,
                    should_cancel=None, sensitivity=0.5, detect_tempo=True,
                    min_ms=70):
    """Transcribe an audio file to a Score. Returns (score, info_dict).

    maqam_mode keeps quarter-tone cents; otherwise notes are snapped to the
    nearest chromatic semitone. progress, if given, is called with a 0..1 float
    from time to time so a UI can show progress. should_cancel, if given, is
    polled periodically; if it returns True we stop and raise Cancelled.

    sensitivity (0..1) trades completeness against spurious notes: higher catches
    quieter/subtler notes (and more noise), lower keeps only the clear, strong
    ones. 0.5 is the balanced default.

    detect_tempo estimates the piece's tempo from note onsets and sets it on the
    score (so a re-exported MIDI has a sensible tempo). min_ms drops notes shorter
    than that many milliseconds (removes flickery false detections).
    """
    samples, sr = _dsp.load_audio(path)
    if not samples:
        raise ValueError("The audio file appears to be empty.")

    # map sensitivity (0..1) onto the internal thresholds. Higher sensitivity =>
    # lower thresholds (accept weaker peaks/notes) and fewer required frames.
    sens = max(0.0, min(1.0, sensitivity))
    peak_thresh = 0.14 - 0.11 * sens          # 0.14 (strict) .. 0.03 (loose)
    salience_floor = 0.09 - 0.07 * sens        # 0.09 .. 0.02
    min_frames = MIN_NOTE_FRAMES + int(round((1.0 - sens) * 3))  # 3..6 frames
    rms_gate = 0.006 - 0.004 * sens            # louder gate when less sensitive

    window = _dsp.hann_window(FRAME_SIZE)
    n = FRAME_SIZE
    total = len(samples)
    nframes = max(0, 1 + (total - FRAME_SIZE) // HOP_SIZE)
    frame_dt = HOP_SIZE / float(sr)

    # global magnitude reference for adaptive thresholds
    # (one quick pass to find a robust peak level)
    sounding = []          # _NoteTrack objects still being followed
    finished = []          # completed _NoteTrack objects

    # rough overall loudness for a velocity scale
    max_frame_mag = 1e-9

    pos = 0
    for fi in range(nframes):
        frame = samples[pos:pos + FRAME_SIZE]
        pos += HOP_SIZE
        if len(frame) < FRAME_SIZE:
            break
        # skip near-silent frames quickly
        energy = 0.0
        for s in frame:
            energy += s * s
        rms = math.sqrt(energy / FRAME_SIZE)
        taken = set()
        if rms > rms_gate:
            # we only look for peaks up to a bit above MAX_FREQ, so only compute
            # magnitudes for that part of the spectrum (big speed-up)
            max_bin = int(MAX_FREQ * 1.15 * FRAME_SIZE / sr) + 2
            mag = _dsp.magnitude_spectrum(frame, window, max_bin=max_bin)
            fmax = 0.0
            for m in mag:
                if m > fmax:
                    fmax = m
            if fmax > max_frame_mag:
                max_frame_mag = fmax
            peaks = _find_peaks(mag, sr, n, fmax * peak_thresh)
            if peaks:
                pitches = _estimate_pitches(peaks)
                if pitches:
                    top = pitches[0][1]
                    floor = top * salience_floor
                    for (freq, sal) in pitches:
                        if sal < floor:
                            continue
                        midi, cents = _freq_to_midi_cents(freq, a4)
                        if midi < 21 or midi > 108:
                            continue
                        # Follow a note by how near its pitch is, not by its
                        # semitone: a quarter tone lies on the border between two
                        # semitones, so it flickered from one to the other and
                        # both halves were thrown away as too short.
                        tr = None
                        near = 45.0
                        for cand in sounding:
                            if id(cand) in taken:
                                continue
                            d = abs(1200.0 * math.log(freq * cand.n / cand.freq_sum, 2.0))
                            if d < near:
                                near, tr = d, cand
                        if tr is None:
                            tr = _NoteTrack(midi, cents, fi, sal)
                            tr.freq_sum = freq
                            sounding.append(tr)
                        else:
                            tr.update(cents, fi, sal, freq)
                        taken.add(id(tr))
        # close tracks that didn't appear in this frame (with a 1-frame grace)
        for tr in list(sounding):
            if (fi - tr.last_frame) >= 2:
                finished.append(tr)
                sounding.remove(tr)

        if fi % 16 == 0:
            if should_cancel is not None:
                try:
                    if should_cancel():
                        raise Cancelled()
                except Cancelled:
                    raise
                except Exception:
                    pass
            if progress is not None and nframes:
                try:
                    progress(fi / float(nframes))
                except Exception:
                    pass
            # yield briefly so the system stays responsive during a background
            # transcription (see the note in renderaudio: negligible cost, big
            # help for foreground responsiveness).
            _time.sleep(0.0005)

    # flush remaining
    for tr in sounding:
        finished.append(tr)

    # collect finished note tracks into (start_s, dur_s, midi, cents, vel) tuples,
    # applying the minimum-duration filter (drops flickery false detections)
    min_dur_s = max(0.0, min_ms / 1000.0)
    raw_notes = []
    onset_times = []
    for tr in finished:
        frames = tr.last_frame - tr.start_frame + 1
        if frames < min_frames:
            continue
        start_s = tr.start_frame * frame_dt
        dur_s = frames * frame_dt
        if dur_s < min_dur_s:
            continue
        avg_freq = (tr.freq_sum / tr.n) if tr.n else 0.0
        if avg_freq <= 0:
            continue
        midi, cents = _freq_to_midi_cents(avg_freq, a4)
        if not maqam_mode:
            cents = 0
        vel = int(max(1, min(127, 40 + 60 * (tr.vel_sum / tr.n) / (max_frame_mag + 1e-9) * 8)))
        raw_notes.append((start_s, dur_s, midi, cents, vel))
        onset_times.append(start_s)

    # tempo estimation from onset spacing: find the most common inter-onset gap
    # and turn it into a beats-per-minute figure (clamped to a musical range). If
    # detection is off or there's too little to go on, keep 120.
    tempo_bpm = 120.0
    if detect_tempo and len(onset_times) >= 6:
        try:
            ons = sorted(onset_times)
            gaps = [ons[i + 1] - ons[i] for i in range(len(ons) - 1)
                    if 0.08 <= (ons[i + 1] - ons[i]) <= 2.0]
            if gaps:
                gaps.sort()
                median_gap = gaps[len(gaps) // 2]
                if median_gap > 0:
                    bpm = 60.0 / median_gap
                    # fold into a sensible 60..180 range by doubling/halving
                    while bpm < 60.0:
                        bpm *= 2.0
                    while bpm > 180.0:
                        bpm /= 2.0
                    tempo_bpm = bpm
        except Exception:
            tempo_bpm = 120.0

    # Build the score at the detected tempo, rounded first: ticks counted at 100.4
    # and played back at 100 drifted by more than a second every five minutes.
    tempo_bpm = float(int(round(tempo_bpm)))
    score = _score_mod.Score()
    try:
        score.set_tempo(int(round(tempo_bpm)))
    except Exception:
        pass
    track = score.new_track(program=0)
    tpq = getattr(score, "ticks_per_quarter", 480) or 480
    sec_per_tick = 60.0 / (tempo_bpm * tpq)

    kept = 0
    for (start_s, dur_s, midi, cents, vel) in raw_notes:
        start_tick = int(round(start_s / sec_per_tick))
        dur_tick = max(1, int(round(dur_s / sec_per_tick)))
        try:
            note = _score_mod.Note(midi, start_tick, dur_tick, max(1, min(127, vel)))
            if maqam_mode:
                try:
                    note.cents = cents
                except Exception:
                    pass
            track.add(note)
            kept += 1
        except Exception:
            pass

    info = {
        "duration_seconds": total / float(sr),
        "frames": nframes,
        "notes": kept,
        "maqam_mode": maqam_mode,
        "sample_rate": sr,
        "tempo_bpm": int(round(tempo_bpm)),
    }
    return score, info
