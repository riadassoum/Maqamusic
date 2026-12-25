# -*- coding: utf-8 -*-
"""
midifile.py — Standard MIDI File import/export (FOUNDATION for version 3.0).

Reads and writes type-0 and type-1 Standard MIDI Files (.mid) and converts
to/from the engine-independent Score model in score.py. Pure Python, no
dependencies, safe to import anywhere (no audio, no NVDA).

Reading is tolerant: a damaged or cut-off file gives whatever could be read, and
only a file that is not MIDI at all raises MidiReadError. Tracks are played
together in time order, as a real player would, so a program or a volume set on
one track reaches the others.

Quarter tones: standard MIDI can't store microtones in note numbers, so on
EXPORT a note with a cents offset is written as its nearest key plus a pitch-bend
(per channel) — the common convention. Notes that sound together with different
offsets are spread over free channels, since a bend moves a whole channel. On IMPORT, pitch-bend is read back into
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
    """Read a MIDI variable-length quantity, at most four bytes. Returns
    (value, new_pos)."""
    value = 0
    for _ in range(4):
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

    if data[:4] == b"RIFF":              # .rmi: the same file in a RIFF wrapper
        data = data[max(0, data.find(b"MThd")):]
    if data[:4] != b"MThd":
        raise MidiReadError("not a MIDI file (no MThd header)")
    if len(data) < 14:
        raise MidiReadError("the MIDI header is cut off")
    hdr_len = struct.unpack_from(">I", data, 4)[0]
    fmt, _ntrks, division = struct.unpack_from(">HHH", data, 8)
    pos = 8 + max(6, hdr_len)

    smpte_bpm = None
    if division & 0x8000:
        # SMPTE timing: ticks are fractions of a film frame and tempo events do
        # not apply. Half a second of ticks makes a quarter note at 120 BPM; the
        # tempo absorbs what does not divide evenly (29.97 frames).
        fps = 256 - (division >> 8)
        fps = {29: 30000 / 1001.0}.get(fps, float(fps))
        per_second = fps * ((division & 0xFF) or 1)
        ppq = max(1, int(round(per_second / 2.0)))
        smpte_bpm = 60.0 * per_second / ppq
    else:
        ppq = division or _score.TICKS_PER_QUARTER

    score = _score.Score(ticks_per_quarter=ppq)
    score.tempos = []
    score.time_signatures = []

    # The track count in the header is often wrong, so read chunks to the end.
    tracks = []
    while True:
        pos = data.find(b"MTrk", pos)
        if pos < 0 or pos + 8 > len(data):
            break
        trk_len = struct.unpack_from(">I", data, pos + 4)[0]
        pos += 8
        tracks.append(_parse_track(data, pos, min(len(data), pos + trk_len)))
        pos += trk_len

    if fmt == 2:
        # independent sequences: each keeps its own channel state
        for t in tracks:
            _play_tracks([t], score)
    else:
        _play_tracks(tracks, score)

    if smpte_bpm is not None:
        score.tempos = [_score.TempoEvent(0, smpte_bpm)]
    if not score.tempos or min(e.tick for e in score.tempos) > 0:
        score.tempos.insert(0, _score.TempoEvent(0, 120.0))
    if not score.time_signatures:
        score.time_signatures = [_score.TimeSignature(0, 4, 4)]
    score.tempos.sort(key=lambda e: e.tick)
    score.time_signatures.sort(key=lambda e: e.tick)
    for t in score.tracks:
        t.sort()
    return score


# How many data bytes follow each channel status.
_DATA_BYTES = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}

# Our own sequencer-specific meta event: "these extra channels belong to that
# one". It lets a track whose chords needed several channels come back whole.
_LANE_TAG = b"\x7dMQL"


class _RawTrack(object):
    """One MTrk decoded to absolute-time events, before anything is played."""

    def __init__(self):
        self.events = []        # (tick, kind, channel, a, b)
        self.name = ""
        self.end = 0
        self.lanes = {}         # extra channel -> main channel
        self.sets = set()       # (channel, thing) this track controls itself


def _parse_track(data, pos, end):
    trk = _RawTrack()
    tick = 0
    running = None
    add = trk.events.append
    try:
        while pos < end:
            delta, pos = _read_varlen(data, pos)
            status = data[pos]
            tick += delta
            trk.end = tick
            if status & 0x80:
                pos += 1
                if status < 0xF0:
                    running = status
            else:
                # Running status. Strictly a meta event ends it, but files that
                # rely on it afterwards exist, so the last channel status stays.
                status = running
                if status is None:
                    break
            if status < 0xF0:
                kind, ch = status & 0xF0, status & 0x0F
                n = _DATA_BYTES[kind]
                if pos + n > end:
                    break
                a = data[pos] & 0x7F
                b = data[pos + 1] & 0x7F if n == 2 else 0
                pos += n
                if kind == 0x90 and b == 0:
                    kind = 0x80
                if kind not in (0xA0, 0xD0):
                    add((tick, kind, ch, a, b))
                    if kind in (0xC0, 0xE0):
                        trk.sets.add((ch, kind))
                    elif kind == 0xB0:
                        trk.sets.add((ch, a))
            elif status == 0xFF:
                meta = data[pos]
                length, pos = _read_varlen(data, pos + 1)
                chunk = data[pos:min(end, pos + length)]
                pos += length
                if meta == 0x2F:
                    break
                elif meta == 0x51 and len(chunk) >= 3:
                    add((tick, 0x51, 0, int.from_bytes(chunk[:3], "big"), 0))
                elif meta == 0x58 and len(chunk) >= 2:
                    if chunk[0] and chunk[1] <= 7:
                        add((tick, 0x58, 0, chunk[0], 1 << chunk[1]))
                elif meta == 0x03 and not trk.name:
                    try:
                        trk.name = chunk.decode("utf-8")
                    except UnicodeDecodeError:
                        trk.name = chunk.decode("latin-1")
                    trk.name = trk.name.strip("\x00 ")
                elif meta == 0x7F and chunk[:4] == _LANE_TAG:
                    for extra in chunk[5:]:
                        trk.lanes[extra & 0x0F] = chunk[4] & 0x0F
            elif status in (0xF0, 0xF7):
                length, pos = _read_varlen(data, pos)
                body = data[pos:min(end, pos + length)]
                pos += length
                # Universal master volume: F0 7F 7F 04 01 ll mm F7
                if (len(body) >= 6 and body[0] == 0x7F and body[2] == 0x04
                        and body[3] == 0x01):
                    add((tick, 0xF0, 0, ((body[5] & 0x7F) << 7) | (body[4] & 0x7F), 0))
            # other system bytes carry nothing we use
    except IndexError:
        pass                    # cut off mid-event: keep what came before
    return trk


class _ChannelState(object):
    """What the controllers of one channel are set to."""

    def __init__(self):
        self.program = 0
        self.bank = 0
        self.volume = 127
        self.expression = 127
        self.pan = 0.0
        self.soft = False
        self.sustain = False
        self.bend = 0           # -8192..8191
        self.bend_range = 2.0   # semitones
        self.rpn = [127, 127]

    def control(self, cc, val):
        if cc == 101 or cc == 100:
            self.rpn[cc == 100] = val
        elif cc == 98 or cc == 99:       # an NRPN takes over data entry
            self.rpn = [127, 127]
        elif cc == 6 and self.rpn == [0, 0]:
            self.bend_range = float(val)
        elif cc == 38 and self.rpn == [0, 0]:
            self.bend_range = int(self.bend_range) + min(val, 99) / 100.0
        elif cc == 0:
            self.bank = val
        elif cc == 7:
            self.volume = val
        elif cc == 11:
            self.expression = val
        elif cc == 10:                   # 0 left, 64 centre, 127 right
            self.pan = max(-1.0, min(1.0, (val - 64) / 63.0))
        elif cc == 64:
            self.sustain = val >= 64
        elif cc == 67:
            self.soft = val >= 64
        elif cc == 121:                  # reset all controllers
            self.expression, self.bend = 127, 0
            self.sustain = self.soft = False
            self.rpn = [127, 127]


def _play_tracks(tracks, score):
    """Play the decoded tracks together and collect their notes into the Score:
    one Score track per MIDI track, channel, bank and program, since a single
    MIDI track (type 0 above all) can hold many instruments."""
    order = [(ev[0], ti, seq, ev) for ti, trk in enumerate(tracks)
             for seq, ev in enumerate(trk.events)]
    order.sort(key=lambda o: o[:3])

    # A channel's settings are common to the whole file. Yet files written with
    # two tracks on one channel, each with its own program or bends, are meant
    # track by track; so a track that controls something itself follows its own
    # setting, and any other track follows the channel.
    common = [_ChannelState() for _ in range(16)]
    own = [{} for _ in tracks]
    master = 1.0
    open_notes = {}     # (track, channel, key) -> notes sounding, oldest first
    held = {}           # the same, but released and kept by the pedal
    last_off = {}
    done = [[] for _ in tracks]     # (channel, bank, program, Note)

    def state(ti, ch, thing):
        if (ch, thing) in tracks[ti].sets:
            return own[ti].setdefault(ch, _ChannelState())
        return common[ch]

    def close(slot, note, tick):
        start, vel, bank, prog, cents = note
        ti, ch, key = slot
        if ch == 9:
            cents = 0.0
        if abs(cents) > 100.0:           # a wide bend names another key
            shift = int(round(cents / 100.0))
            if 0 <= key + shift <= 127:
                key, cents = key + shift, cents - shift * 100.0
        done[ti].append((ch, bank, prog, _score.Note(
            key, start, max(1, tick - start), vel, cents, ch)))

    for tick, ti, _seq, (_t, kind, ch, a, b) in order:
        slot = (ti, ch, a)
        if kind == 0x90:
            for note in held.pop(slot, ()):          # struck again under the pedal
                close(slot, note, tick)
            # Volume and expression are folded into the velocity, as a simple
            # synth would, so a part mixed quiet plays quiet.
            vel = (b * state(ti, ch, 7).volume / 127.0
                   * state(ti, ch, 11).expression / 127.0 * master)
            if state(ti, ch, 67).soft:
                vel *= 0.7
            bend, rng = state(ti, ch, 0xE0).bend, state(ti, ch, 6).bend_range
            open_notes.setdefault(slot, []).append([
                tick, int(max(1, min(127, round(vel)))), state(ti, ch, 0).bank,
                state(ti, ch, 0xC0).program, bend / 8192.0 * rng * 100.0])
        elif kind == 0x80:
            last_off[slot] = tick
            notes = open_notes.get(slot)
            if notes:
                note = notes.pop(0)
                if state(ti, ch, 64).sustain:
                    held.setdefault(slot, []).append(note)
                else:
                    close(slot, note, tick)
        elif kind == 0xB0:
            was = state(ti, ch, 64).sustain
            common[ch].control(a, b)
            own[ti].setdefault(ch, _ChannelState()).control(a, b)
            if was and a in (64, 121) and not state(ti, ch, 64).sustain:
                for k in [k for k in held if k[1] == ch and (
                        k[0] == ti or (ch, 64) not in tracks[k[0]].sets)]:
                    for note in held.pop(k):
                        close(k, note, tick)
            elif a in (120, 123):                    # all sound off, all notes off
                for table in (held, open_notes):
                    for k in [k for k in table if k[0] == ti and k[1] == ch]:
                        for note in table.pop(k):
                            close(k, note, tick)
        elif kind == 0xC0:
            common[ch].program = own[ti].setdefault(ch, _ChannelState()).program = a
        elif kind == 0xE0:
            bend = ((b << 7) | a) - 8192
            common[ch].bend = own[ti].setdefault(ch, _ChannelState()).bend = bend
            # Some writers put the bend just after the note it belongs to. A later
            # bend is expression, and does not change what the note is.
            cents = bend / 8192.0 * state(ti, ch, 6).bend_range * 100.0
            for k, notes in open_notes.items():
                if k[0] == ti and k[1] == ch:
                    for note in notes:
                        if note[0] == tick:
                            note[4] = cents
        elif kind == 0x51:
            score.tempos.append(_score.TempoEvent(tick, 60000000.0 / a if a else 120.0))
        elif kind == 0x58:
            score.time_signatures.append(_score.TimeSignature(tick, a, b))
        elif kind == 0xF0:
            master = min(1.0, a / 16383.0)

    for table in (held, open_notes):
        for slot, notes in table.items():
            for note in notes:
                end = last_off.get(slot, 0)
                close(slot, note, end if end > note[0] else tracks[slot[0]].end)

    for ti, trk in enumerate(tracks):
        if not done[ti]:
            if ti == 0 and trk.name and not score.title:
                score.title = trk.name       # a conductor track names the piece
            continue
        buckets = {}
        for ch, bank, prog, note in done[ti]:
            ch = trk.lanes.get(ch, ch)
            note.channel = ch
            buckets.setdefault((ch, bank, prog), []).append(note)
        name = trk.name
        for (ch, bank, prog) in sorted(buckets):
            t = score.new_track(program=prog, channel=ch)
            t.is_percussion = (ch == 9)      # General MIDI percussion
            t.bank = bank
            t.pan = state(ti, ch, 10).pan
            t.name = name or ("Drums" if ch == 9 else "")
            name = ""
            t.notes = buckets[(ch, bank, prog)]


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _text_meta(kind, text):
    raw = text.encode("utf-8", "replace")
    return bytes([0xFF, kind]) + _write_varlen(len(raw)) + raw


def _key_and_bend(note):
    """The key to play and the 14-bit bend (range two semitones) for a note."""
    shift = int(round(note.cents / 100.0)) if abs(note.cents) > 100.0 else 0
    key = max(0, min(127, note.pitch_midi + shift))
    bend = int(round((note.cents - shift * 100.0) / 200.0 * 8192))
    return key, max(0, min(16383, bend + 8192))


def _assign_channels(tracks):
    """One channel per track: its own where it is free, 9 for drums only.
    Returns (channels, channels nobody uses)."""
    out = []
    used = set()
    for tr in tracks:
        ch = tr.channel & 0x0F
        if tr.is_percussion:
            out.append(9)
        elif ch != 9 and ch not in used:
            out.append(ch)
            used.add(ch)
        else:
            out.append(None)
    for i, ch in enumerate(out):
        if ch is None:
            free = [c for c in range(16) if c != 9 and c not in used]
            out[i] = free[0] if free else _score.default_channel(i)
            used.add(out[i])
    return out, [c for c in range(16) if c != 9 and c not in used]


def write_midi(score, path=None):
    """Serialize a Score to Standard MIDI File bytes. If `path` is given, also
    writes the file. Returns the bytes either way.

    Notes with a cents offset are written with a pitch-bend just before the note.
    Where notes that overlap need different bends, the track borrows channels no
    other track uses; when none is left the closest channel is shared."""
    tpq = max(1, min(0x7FFF, score.ticks_per_quarter))
    # Type 1: a conductor track (tempo/time sig) + one track per Score track.
    tracks_bytes = []

    # conductor track
    cond = bytearray()
    cond_events = []
    if score.title:
        cond_events.append((0, _text_meta(0x03, score.title)))
    for te in sorted(score.tempos, key=lambda e: e.tick):
        # three bytes hold no tempo slower than 3.6 BPM
        usec = max(1, min(0xFFFFFF, int(round(60000000.0 / max(1.0, te.bpm)))))
        cond_events.append((max(0, te.tick), b"\xFF\x51\x03" + usec.to_bytes(3, "big")))
    for ts in sorted(score.time_signatures, key=lambda e: e.tick):
        den_pow = max(0, min(7, int(ts.denominator).bit_length() - 1))
        cond_events.append((max(0, ts.tick), b"\xFF\x58\x04" +
                            bytes([max(1, min(255, ts.numerator)), den_pow, 24, 8])))
    cond_events.sort(key=lambda e: e[0])
    prev = 0
    for tick, payload in cond_events:
        cond += _write_varlen(tick - prev) + payload
        prev = tick
    cond += _write_varlen(0) + b"\xFF\x2F\x00"
    tracks_bytes.append(bytes(cond))

    channels, spare = _assign_channels(score.tracks)
    # one MTrk per Score track
    for tr, main in zip(score.tracks, channels):
        evs = []  # (tick, order, bytes): settings, note-offs, bends, note-ons
        if tr.name:
            evs.append((0, -2, _text_meta(0x03, tr.name)))

        def open_channel(ch):
            if tr.bank:
                evs.append((0, -1, bytes([0xB0 | ch, 0, tr.bank & 0x7F])))
            evs.append((0, -1, bytes([0xC0 | ch, tr.program & 0x7F])))
            if abs(tr.pan) > 0.005:
                pan = max(0, min(127, 64 + int(round(tr.pan * 63))))
                evs.append((0, -1, bytes([0xB0 | ch, 10, pan])))

        open_channel(main)
        lanes = [main]
        bend_of = {main: 8192}      # what a player assumes before any bend
        busy_until = {main: 0}
        key_until = {}
        for n in sorted(tr.notes, key=lambda x: (x.start, x.pitch_midi)):
            key, bend = _key_and_bend(n)
            if main == 9:
                key, bend = max(0, min(127, n.pitch_midi)), 8192
            start = max(0, n.start)
            end = start + max(1, n.duration)

            def fits(c):
                return ((bend_of[c] == bend or busy_until[c] <= start)
                        and key_until.get((c, key), 0) <= start)

            ch = next((c for c in lanes if fits(c)), None)
            if ch is None and spare and all(bend_of[c] != bend for c in lanes):
                ch = spare.pop(0)
                lanes.append(ch)
                bend_of[ch], busy_until[ch] = 8192, 0
                open_channel(ch)
            if ch is None:          # same key struck twice, or no channel left
                same = [c for c in lanes if bend_of[c] == bend]
                ch = same[0] if same else min(lanes, key=lambda c: busy_until[c])
            if bend_of[ch] != bend:
                evs.append((start, 1, bytes([0xE0 | ch, bend & 0x7F, bend >> 7])))
                bend_of[ch] = bend
            busy_until[ch] = max(busy_until[ch], end)
            key_until[(ch, key)] = max(key_until.get((ch, key), 0), end)
            vel = max(1, min(127, n.velocity))
            evs.append((start, 2, bytes([0x90 | ch, key, vel])))
            evs.append((end, 0, bytes([0x80 | ch, key, 0])))
        if len(lanes) > 1:
            tag = _LANE_TAG + bytes(lanes)
            evs.append((0, -2, b"\xFF\x7F" + _write_varlen(len(tag)) + tag))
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
