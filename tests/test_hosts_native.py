# -*- coding: utf-8 -*-
"""The helper's own logic: channels, tuning, silence, plug-in text and files."""
import ctypes
import struct

import pytest

import nativehost as NH


class FakeVst(object):
    """Records what BASS_VST would have been asked to do."""

    def __init__(self):
        self.events = []
        self.chunk = b"\x00\x01sound\xff"

    def BASS_VST_ProcessEvent(self, h, ch, event, param):
        self.events.append((ch, event, param))
        return 1

    def BASS_VST_GetProgram(self, h):
        return 2

    def BASS_VST_GetChunk(self, h, preset, size):
        size._obj.value = len(self.chunk)
        self._keep = ctypes.create_string_buffer(self.chunk, len(self.chunk))
        return ctypes.addressof(self._keep)

    def BASS_VST_SetChunk(self, h, preset, data, size):
        self.restored = data[:size]
        return 1


@pytest.fixture
def host():
    import collections
    e = NH.NativeEngine()
    e.bassvst = FakeVst()
    e.ready = True
    e._vst[1] = {"h": 7, "info": {"uniqueID": 5, "name": "Oud"}, "fx": [],
                 "voices": collections.OrderedDict(),
                 "free": collections.deque(NH._VST_POLY_CHANNELS),
                 "wheel": 0.0, "range": NH._VST_BEND_SEMIS}
    return e


def notes(host):
    return [(ch, p & 0xFF, p >> 8) for ch, ev, p in host.bassvst.events
            if ev == NH.MIDI_EVENT_NOTE]


def test_quarter_tone_is_right_for_a_plugin_that_keeps_the_usual_bend_range(host):
    host.vst_note(1, 64, 100, cents=-50.0)
    ch, _ev, bend = host.bassvst.events[0]
    assert (bend - 8192) / 8192.0 * 200.0 == pytest.approx(-50.0, abs=0.05)
    assert host.bassvst.events[1][:2] == (ch, NH.MIDI_EVENT_NOTE)


def test_releasing_one_of_two_notes_on_a_key_leaves_the_other(host):
    host.vst_note(1, 64, 100, cents=-50.0, voice=1)
    host.vst_note(1, 64, 100, cents=0.0, voice=2)
    first, second = [n[0] for n in notes(host)]
    host.vst_note(1, 64, 0, voice=2)
    assert first != second
    assert notes(host)[2:] == [(second, 64, 0)]


def test_repeated_note_on_does_not_stack(host):
    for _ in range(40):
        host.vst_note(1, 60, 100)
    host.vst_note(1, 60, 0)
    on = sum(1 for n in notes(host) if n[2])
    assert on == 40 and len(notes(host)) == 80
    assert len(host._vst[1]["free"]) == 15


def test_a_sixteenth_note_ends_the_oldest_instead_of_bending_it(host):
    for v in range(16):
        host.vst_note(1, 40 + v, 100, voice=v)
    ch = notes(host)[0][0]
    assert (ch, 40, 0) in notes(host)
    assert notes(host)[-1] == (ch, 55, 100)


def test_silence_reaches_every_channel_with_the_right_messages(host):
    host.vst_note(1, 60, 100, voice=9)
    del host.bassvst.events[:]
    host.vst_all_notes_off(1)
    for event in (18, 16):      # BASSMIDI: 18 releases all notes, 16 cuts sound
        assert {c for c, e, _p in host.bassvst.events if e == event} == set(range(16))
    assert host._vst[1]["voices"] == {}


def test_pedal_and_effect_levels_reach_the_channels_notes_use(host):
    host.vst_cc(1, 64, 127)
    host.vst_cc(1, 91, 300)
    assert {c for c, e, p in host.bassvst.events if (e, p) == (15, 127)} == set(range(16))
    assert {c for c, e, p in host.bassvst.events if (e, p) == (23, 127)} == set(range(16))


def test_wheel_keeps_the_quarter_tone(host):
    host.vst_note(1, 64, 100, cents=-50.0)
    host.vst_pitch_wheel(1, 1.0)
    assert (host.bassvst.events[-1][2] - 8192) / 8192.0 * 200 == pytest.approx(50, abs=0.05)


def test_sound_can_be_saved_and_brought_back(host):
    state = host.vst_get_state(1)["state"]
    assert host.vst_set_state(1, state)["ok"]
    assert host.bassvst.restored == host.bassvst.chunk
    state["uid"] = 6
    assert "another instrument" in host.vst_set_state(1, state)["error"]


def test_an_effect_needs_an_instrument(host, tmp_path):
    f = tmp_path / "fx.dll"
    f.write_bytes(b"MZ")
    assert "instrument first" in host.fx_add(str(f), 0)["error"]


@pytest.mark.parametrize("size", (16, 24))
def test_control_names_in_both_dll_layouts(size):
    raw = bytearray(b"\xaa" * 512)
    for i, text in enumerate((b"Cutoff frequency"[:size - 1], b"Hz", b"440")):
        raw[i * size:(i + 1) * size] = text.ljust(size, b"\0")
    raw[3 * size:3 * size + 4] = struct.pack("<f", 0.25)
    assert NH._param_info(raw) == ("Cutoff frequency"[:size - 1], "Hz", "440")


def pe(machine, offset=0x80):
    return (b"MZ".ljust(0x3C, b"\0") + struct.pack("<I", offset)).ljust(offset, b"\0") \
        + b"PE\0\0" + struct.pack("<H", machine)


@pytest.mark.parametrize("data,bits", [
    (pe(0x8664), 64), (pe(0x014C), 32), (pe(0xAA64), 0), (b"", 0), (b"MZ", 0),
    (b"MZ".ljust(0x3D, b"\0"), 0), (pe(0x8664)[:-1], 0), (b"PK\x03\x04", 0)])
def test_dll_bitness(tmp_path, data, bits):
    f = tmp_path / u"عود.dll"
    f.write_bytes(data)
    assert NH.dll_bitness(str(f)) == bits


def test_dll_bitness_of_what_is_not_a_file(tmp_path):
    assert NH.dll_bitness(str(tmp_path)) == 0
    assert NH.dll_bitness(None) == 0
