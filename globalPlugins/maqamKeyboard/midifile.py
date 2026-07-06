# -*- coding: utf-8 -*-
"""
midifile.py — Standard MIDI File import/export (FOUNDATION for version 3.0).

Reads and writes type-0 and type-1 Standard MIDI Files (.mid) and converts
to/from the engine-independent Score model in score.py. Pure Python, no
dependencies, safe to import anywhere (no audio, no NVDA).

This is a foundation for the 3.0 "music producer" features. It already does the
core job — parse a .mid into a Score, and serialize a Score back to a valid
.mid — which is what playback, editing, and round-tripping will build on. Finer
points (SMPTE timing, sysex, every meta event) are handled gracefully (skipped
when not needed) and can be deepened later.

Quarter tones: standard MIDI can't store microtones in note numbers, so on
EXPORT a note with a cents offset is written as its nearest key plus a pitch-bend
(per channel) — the common convention. On IMPORT, pitch-bend is read back into
cents where possible. This keeps maqam pieces intact through a MIDI round-trip
as much as the format allows.
"""

import struct

try:
    import score as _score
except Exception:                      # pragma: no cover - fallback for tooling
    from . import score as _score


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _read_varlen(data, pos):
    """Read a MIDI variable-length quantity. Returns (value, new_pos)."""
    value = 0
    while True:
        b = data[pos]
        pos += 1
        value = (value << 7) | (b & 0x7F)
        if not (b & 0x80):
            break
    return value, pos


def _write_varlen(value):
    """Encode an integer as a MIDI variable-length quantity (bytes)."""
    if value < 0:
        value = 0
    buf = bytearray()
    buf.append(value & 0x7F)
    value >>= 7
    while value:
        buf.append((value & 0x7F) | 0x80)
        value >>= 7
    buf.reverse()
    return bytes(buf)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

class MidiReadError(Exception):
    pass


def read_midi(path_or_bytes):
    """Parse a Standard MIDI File into a Score. Accepts a path or a bytes object."""
    if isinstance(path_or_bytes, (bytes, bytearray)):
        data = bytes(path_or_bytes)
    else:
        with open(path_or_bytes, "rb") as fp:
            data = fp.read()

    if data[:4] != b"MThd":
        raise MidiReadError("not a MIDI file (no MThd header)")
    hdr_len = struct.unpack_from(">I", data, 4)[0]
    fmt, ntrks, division = struct.unpack_from(">HHH", data, 8)
    pos = 8 + hdr_len

    if division & 0x8000:
        # SMPTE timing — uncommon for our purposes; approximate with a default
        # PPQN so the file still loads. (Deeper SMPTE support can come later.)
        ppq = _score.TICKS_PER_QUARTER
    else:
        ppq = division or _score.TICKS_PER_QUARTER

    score = _score.Score(ticks_per_quarter=ppq)
    score.tempos = []
    score.time_signatures = []

    for _ in range(ntrks):
        if data[pos:pos + 4] != b"MTrk":
            # tolerate junk by scanning for the next MTrk
            nxt = data.find(b"MTrk", pos)
            if nxt < 0:
                break
            pos = nxt
        trk_len = struct.unpack_from(">I", data, pos + 4)[0]
        pos += 8
        end = pos + trk_len
        _read_track(data, pos, end, score)
        pos = end

    if not score.tempos:
        score.tempos = [_score.TempoEvent(0, 120.0)]
    if not score.time_signatures:
        score.time_signatures = [_score.TimeSignature(0, 4, 4)]
    score.tempos.sort(key=lambda e: e.tick)
    score.time_signatures.sort(key=lambda e: e.tick)
    for t in score.tracks:
        t.sort()
    return score


def _read_track(data, pos, end, score):
    # We do NOT create one Score track per MIDI track. A MIDI track (especially
    # in a type-0 file) carries many channels, each with its own instrument set
    # by program-change events, and channel 9 is percussion. To reproduce the
    # file faithfully we collect raw note events here, tagged with the program
    # that was active on their channel at the time, and split them into one Score
    # track per (channel, program) afterwards. This is what a normal MIDI player
    # does, and it is the only way the instruments, drums and density come out
    # right.
    abs_tick = 0
    running_status = None
    # open notes: (channel, key) -> (start_tick, velocity, program_at_start)
    open_notes = {}
    # current pitch-bend per channel, in cents, applied to new notes
    bend_cents = {}
    # per-channel pitch-bend range in semitones (default 2), plus the RPN
    # selection state needed to read a declared range.
    bend_range = {}
    rpn_msb = {}
    rpn_lsb = {}
    # per-channel mix state that scales/places notes (MIDI defaults: full volume,
    # full expression, centre pan). Folded into each note so playback respects the
    # file's intended balance and stereo image.
    channel_volume = {}      # CC7   0..127 (default 127)
    channel_expression = {}  # CC11  0..127 (default 127)
    channel_pan = {}         # CC10  -1..+1 (default 0)
    sustain_pedal = {}       # CC64  per channel: True while the damper is down
    pedal_held = {}          # channel -> set of keys held only by the pedal
    master_vol = [1.0]       # universal master-volume sysex (0..1), whole file
    soft_pedal = {}          # CC67 per channel: softens notes while held
    # current program per channel (GM default 0 until a program-change arrives)
    channel_program = {}
    # collected finished notes: list of (channel, program, Note)
    collected = []
    # the first track-name meta we see (used to name the score / first track)
    track_name = None

    def prog_for(ch):
        return channel_program.get(ch, 0)

    while pos < end:
        delta, pos = _read_varlen(data, pos)
        abs_tick += delta
        status = data[pos]
        if status & 0x80:
            running_status = status
            pos += 1
        else:
            status = running_status
            if status is None:
                break  # malformed
        ev = status & 0xF0
        ch = status & 0x0F

        if ev == 0x90:  # note on
            key = data[pos]; vel = data[pos + 1]; pos += 2
            if vel > 0:
                # fold the channel's volume (CC7) and expression (CC11) into the
                # note's effective velocity, as a simple synth does, so a track
                # the file mixes quiet actually plays quiet. Both default to full.
                cv = channel_volume.get(ch, 127)
                ce = channel_expression.get(ch, 127)
                eff = vel * (cv / 127.0) * (ce / 127.0) * master_vol[0]
                if soft_pedal.get(ch):
                    eff *= 0.7   # una corda softens the note
                eff = int(max(1, min(127, round(eff))))
                open_notes[(ch, key)] = (abs_tick, eff, prog_for(ch))
                pedal_held.get(ch, set()).discard(key)
            else:
                if sustain_pedal.get(ch):
                    pedal_held.setdefault(ch, set()).add(key)  # hold under pedal
                else:
                    _close_note(collected, open_notes, ch, key, abs_tick, bend_cents)
        elif ev == 0x80:  # note off
            key = data[pos]; vel = data[pos + 1]; pos += 2
            if sustain_pedal.get(ch):
                pedal_held.setdefault(ch, set()).add(key)  # damper pedal holds it
            else:
                _close_note(collected, open_notes, ch, key, abs_tick, bend_cents)
        elif ev == 0xA0:  # poly aftertouch
            pos += 2
        elif ev == 0xB0:  # control change
            cc = data[pos]; val = data[pos + 1]; pos += 2
            # Track the pitch-bend range if the file declares one via RPN 0,0.
            # The sequence is: CC101=0 (RPN MSB), CC100=0 (RPN LSB) selects the
            # "pitch bend sensitivity" parameter, then CC6 (Data Entry MSB) gives
            # the range in semitones. Most files leave the default of 2, but some
            # Arabic MIDIs widen it for expressive slides; reading it makes their
            # bends land on the right pitch instead of being under-bent.
            if cc == 101:      # RPN MSB
                rpn_msb[ch] = val
            elif cc == 100:    # RPN LSB
                rpn_lsb[ch] = val
            elif cc == 6:      # Data Entry MSB
                if rpn_msb.get(ch) == 0 and rpn_lsb.get(ch) == 0 and val > 0:
                    bend_range[ch] = float(val)
            elif cc == 7:      # Channel Volume
                channel_volume[ch] = val
            elif cc == 11:     # Expression
                channel_expression[ch] = val
            elif cc == 10:     # Pan (0=left, 64=centre, 127=right) -> -1..+1
                channel_pan[ch] = (val - 64) / 63.0
            elif cc == 64:     # Sustain (damper) pedal
                if val >= 64:
                    sustain_pedal[ch] = True
                else:
                    # pedal lifted: release every note this pedal was holding
                    sustain_pedal[ch] = False
                    held = pedal_held.pop(ch, None)
                    if held:
                        for k in list(held):
                            _close_note(collected, open_notes, ch, k, abs_tick, bend_cents)
            elif cc == 67:     # Soft pedal (una corda): softens subsequent notes
                soft_pedal[ch] = (val >= 64)
            elif cc == 120 or cc == 123:  # All Sound Off / All Notes Off
                # end every sounding note on this channel now
                for (c2, k2) in list(open_notes.keys()):
                    if c2 == ch:
                        _close_note(collected, open_notes, ch, k2, abs_tick, bend_cents)
                pedal_held.pop(ch, None)
        elif ev == 0xC0:  # program change — per channel, not per track
            channel_program[ch] = data[pos]; pos += 1
        elif ev == 0xD0:  # channel aftertouch
            pos += 1
        elif ev == 0xE0:  # pitch bend
            lsb = data[pos]; msb = data[pos + 1]; pos += 2
            value = ((msb << 7) | lsb) - 8192
            # use the channel's declared bend range (default +/-2 semitones)
            rng = bend_range.get(ch, 2.0)
            bend_cents[ch] = (value / 8192.0) * (rng * 100.0)
        elif status == 0xFF:  # meta event
            meta_type = data[pos]; pos += 1
            length, pos = _read_varlen(data, pos)
            chunk = data[pos:pos + length]
            pos += length
            if meta_type == 0x51 and length == 3:  # set tempo
                usec = (chunk[0] << 16) | (chunk[1] << 8) | chunk[2]
                bpm = 60000000.0 / usec if usec else 120.0
                score.tempos.append(_score.TempoEvent(abs_tick, bpm))
            elif meta_type == 0x58 and length >= 2:  # time signature
                num = chunk[0]
                den = 2 ** chunk[1]
                score.time_signatures.append(
                    _score.TimeSignature(abs_tick, num, den))
            elif meta_type == 0x03 and track_name is None:  # track name
                try:
                    track_name = chunk.decode("latin-1", "ignore")
                except Exception:
                    pass
            elif meta_type == 0x2F:  # end of track
                break
        elif status in (0xF0, 0xF7):  # sysex
            length, pos = _read_varlen(data, pos)
            body = data[pos:pos + length]
            pos += length
            # Universal master-volume sysex: F0 7F 7F 04 01 ll mm F7. WMP honours
            # it to scale the whole file's loudness; we fold it into a global gain
            # applied to every note's velocity so quiet-mastered files stay quiet.
            try:
                if (len(body) >= 6 and body[0] == 0x7F and body[2] == 0x04
                        and body[3] == 0x01):
                    val = ((body[5] & 0x7F) << 7) | (body[4] & 0x7F)
                    master_vol[0] = max(0.0, min(1.0, val / 16383.0))
            except Exception:
                pass
        else:
            pos += 1  # unknown; step to avoid stalling

    # close any notes still hanging at track end
    for (ch, key), val in list(open_notes.items()):
        start, vel, prog = val
        collected.append((ch, prog, _score.Note(
            key, start, max(1, abs_tick - start), vel, bend_cents.get(ch, 0.0), ch)))

    if not collected:
        return

    # Split the collected notes into one Score track per (channel, program), so
    # each instrument — and the drum channel — is its own part with the right
    # voice. Channel 9 is always percussion (General MIDI).
    buckets = {}
    for ch, prog, note in collected:
        key = (ch, prog)
        buckets.setdefault(key, []).append(note)

    # stable order: by channel then program, so playback and display are tidy
    first = True
    for (ch, prog) in sorted(buckets.keys()):
        notes = buckets[(ch, prog)]
        is_perc = (ch == 9)
        t = score.new_track(program=prog, channel=ch)
        t.is_percussion = is_perc
        # carry the channel's stereo pan (CC10) onto the track, so the player can
        # place it in the stereo image the file intended. Defaults to centre.
        try:
            t.pan = float(channel_pan.get(ch, 0.0))
        except Exception:
            t.pan = 0.0
        if first and track_name:
            t.name = track_name
            first = False
        elif is_perc:
            t.name = "Drums"
        else:
            t.name = ""
        for n in notes:
            t.add(n)
        t.sort()


def _close_note(collected, open_notes, ch, key, abs_tick, bend_cents):
    k = (ch, key)
    if k in open_notes:
        start, vel, prog = open_notes.pop(k)
        dur = max(1, abs_tick - start)
        collected.append((ch, prog, _score.Note(
            key, start, dur, vel, bend_cents.get(ch, 0.0), ch)))


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def write_midi(score, path=None):
    """Serialize a Score to Standard MIDI File bytes. If `path` is given, also
    writes the file. Returns the bytes either way.

    Notes with a cents offset are written with a per-channel pitch-bend just
    before the note, so quarter tones survive as far as MIDI allows."""
    tpq = score.ticks_per_quarter
    # Type 1: a conductor track (tempo/time sig) + one track per Score track.
    tracks_bytes = []

    # conductor track
    cond = bytearray()
    cond_events = []
    for te in sorted(score.tempos, key=lambda e: e.tick):
        usec = int(60000000.0 / max(1.0, te.bpm))
        cond_events.append((te.tick, b"\xFF\x51\x03" +
                            bytes([(usec >> 16) & 0xFF, (usec >> 8) & 0xFF, usec & 0xFF])))
    for ts in sorted(score.time_signatures, key=lambda e: e.tick):
        den_pow = 0
        d = ts.denominator
        while d > 1:
            d >>= 1
            den_pow += 1
        cond_events.append((ts.tick, b"\xFF\x58\x04" +
                            bytes([ts.numerator, den_pow, 24, 8])))
    cond_events.sort(key=lambda e: e[0])
    prev = 0
    for tick, payload in cond_events:
        cond += _write_varlen(tick - prev) + payload
        prev = tick
    cond += _write_varlen(0) + b"\xFF\x2F\x00"
    tracks_bytes.append(bytes(cond))

    # one MTrk per Score track
    for tr in score.tracks:
        evs = []  # (tick, order, bytes) — order keeps bend before note-on
        ch = tr.channel & 0x0F
        # program change at the start
        evs.append((0, 0, bytes([0xC0 | ch, tr.program & 0x7F])))
        # track name
        if tr.name:
            nm = tr.name.encode("latin-1", "ignore")[:127]
            evs.append((0, 0, b"\xFF\x03" + _write_varlen(len(nm)) + nm))
        last_bend = {}
        for n in sorted(tr.notes, key=lambda x: x.start):
            # pitch-bend for quarter tones (only when it changes)
            want_bend = 0
            if abs(n.cents) >= 1.0:
                want_bend = int(max(-1.0, min(1.0, n.cents / 200.0)) * 8192)
            if last_bend.get(ch) != want_bend:
                val = want_bend + 8192
                evs.append((n.start, 1,
                            bytes([0xE0 | ch, val & 0x7F, (val >> 7) & 0x7F])))
                last_bend[ch] = want_bend
            evs.append((n.start, 2,
                        bytes([0x90 | ch, n.pitch_midi & 0x7F, n.velocity & 0x7F])))
            evs.append((n.end, 0,
                        bytes([0x80 | ch, n.pitch_midi & 0x7F, 0])))
        evs.sort(key=lambda e: (e[0], e[1]))
        buf = bytearray()
        prev = 0
        for tick, _order, payload in evs:
            buf += _write_varlen(tick - prev) + payload
            prev = tick
        buf += _write_varlen(0) + b"\xFF\x2F\x00"
        tracks_bytes.append(bytes(buf))

    # assemble header + tracks
    out = bytearray()
    out += b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks_bytes), tpq)
    for tb in tracks_bytes:
        out += b"MTrk" + struct.pack(">I", len(tb)) + tb
    out = bytes(out)
    if path is not None:
        with open(path, "wb") as fp:
            fp.write(out)
    return out
