# -*- coding: utf-8 -*-
"""A stand-in for the soundsets package with instruments, a kit and a style, so
that what is built on it can be tested without any keyboard's files."""
import math
import os
import struct
import types
import wave

FORMATS = [("fake", "Fake keyboard", (".fke",))]


class SoundSetError(Exception):
    def __init__(self, text, code="damaged"):
        Exception.__init__(self, text)
        self.code = code


def item(kind, name, problem=""):
    return types.SimpleNamespace(kind=kind, name=name, id=kind + ":" + name,
                                 problem=problem, details="bank 1")


def info(ch, part, program=0, drums=False, item=""):
    return types.SimpleNamespace(ch=ch, name=part, part=part, program=program, bank_msb=0,
                                 bank_lsb=0, drums=drums, volume=100, pan=64, item=item)


class Style(object):
    name, tempo, meter = "Baladi", 240.0, (4, 4)
    channels = {9: info(9, "drums", drums=True), 1: info(1, "bass", 33, item="program:Oud"), 2: info(2, "chord", 24, item="program:Locked")}

    def __init__(self):
        def section(name, kind, letter, notes):
            return types.SimpleNamespace(name=name, kind=kind, letter=letter, length=1.0,
                                         notes=notes, channels={})
        self.sections = [
            section("Empty", "main", "Z", []),
            section("Main A", "main", "A", [(0, .2, 9, 36, 100), (.5, .3, 1, 36, 90),
                                            (.5, .3, 2, 64, 80)]),
            section("Main B", "main", "B", [(0, .2, 9, 40, 100)]),
            section("Fill B", "fill", "B", [(0, .2, 9, 45, 100)]),
            section("Ending", "ending", "A", [(0, .2, 9, 49, 100)])]
        self.sections[0].length = 0

    def render(self, section, root=0, chord="maj", bass=None):
        return [(b, l, c, k if c == 9 else k + root, v) for b, l, c, k, v in section.notes]


def write_sfz(folder, name):
    os.makedirs(folder, exist_ok=True)
    with wave.open(os.path.join(folder, "a.wav"), "wb") as w:
        w.setparams((1, 2, 44100, 0, "NONE", ""))
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i * .0627)))
                               for i in range(9000)))
    path = os.path.join(folder, "".join(c if c.isalnum() else "_" for c in name) + ".sfz")
    with open(path, "w") as fp:
        fp.write("<region>\nsample=a.wav\nlokey=0 hikey=127 pitch_keycenter=69\n"
                 "loop_mode=loop_continuous loop_start=0 loop_end=8999\n")
    return path


class SoundSet(object):
    format, format_name, warnings = "fake", "Fake keyboard", []

    def __init__(self, path, owner):
        self.path, self._owner = path, owner
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.items = [item("program", "Oud"), item("program", "Ney"), item("kit", "Arabic Kit"),
                      item("style", "Baladi"),
                      item("program", "Locked", "This sound is only in the keyboard's own memory.")]

    def find(self, id):
        return next((i for i in self.items if i.id == id), None)

    def export_sfz(self, i, folder=None, progress=None, cancelled=None):
        self._owner.exports.append((i.name, folder))
        return write_sfz(folder or self._owner.cache, i.name)

    def style(self, i):
        return Style()

    def close(self):
        self._owner.closed += 1


class FakeSets(object):
    SoundSetError, FORMATS = SoundSetError, FORMATS

    def __init__(self):
        self.cache, self.exports, self.closed = "", [], 0
        self.gate = None            # an Event that open() waits for

    def set_cache_folder(self, path):
        self.cache = path

    def open(self, path, progress=None, cancelled=None):
        if "bad" in path:
            raise SoundSetError("This file is protected, so it cannot be read.", "protected")
        n = 0
        while self.gate is not None and not self.gate.wait(0.01):
            n += 1
            progress(min(n, 90), 100, "")
            if cancelled():
                raise SoundSetError("Cancelled.", "cancelled")
        return SoundSet(path, self)
