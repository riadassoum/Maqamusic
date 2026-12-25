#!/usr/bin/env python3
"""
Which sources an engine program was built from.

The build puts a mark made from the contents of the engine's sources into every
engine program. The packager and the tests compare it with the sources that lie
next to it, so programs older than their sources cannot be released.

    tools/engine_source.py                  prints the mark of the sources
    tools/engine_source.py --header FILE    writes it as a C++ header (used by CMake)
    tools/engine_source.py --check          compares the programs in the add-on
"""
import hashlib
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAMS = ["globalPlugins/maqamKeyboard/engine/maqamengine.exe",
            "globalPlugins/maqamKeyboard/engine/maqamengine32.exe"]
MARK = "maqamusic-source:"


def source_mark(root=ROOT):
    """Tests, notes and build folders do not count: they do not change a program."""
    engine = os.path.join(root, "engine")
    files = [os.path.join(engine, "CMakeLists.txt")]
    for sub in ("src", "cmake", "third_party"):
        for folder, dirs, names in os.walk(os.path.join(engine, sub)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            files += [os.path.join(folder, n) for n in names]
    total = hashlib.sha256()
    for rel, path in sorted((os.path.relpath(p, engine).replace(os.sep, "/"), p) for p in files):
        with open(path, "rb") as f:
            # git may have given a Windows checkout other line ends
            data = f.read().replace(b"\r\n", b"\n")
        total.update(("%s\n%s\n" % (rel, hashlib.sha256(data).hexdigest())).encode("utf-8"))
    return total.hexdigest()[:16]


def program_mark(path):
    """The mark inside a program, read without running it; None if it has none."""
    with open(path, "rb") as f:
        m = re.search(MARK.encode() + rb"([0-9a-f]{16})", f.read())
    return m.group(1).decode() if m else None


def stale(root=ROOT):
    """A line for every program that was not built from the sources at hand."""
    want = source_mark(root)
    out = []
    for rel in PROGRAMS:
        path = os.path.join(root, *rel.split("/"))
        if os.path.isfile(path):
            got = program_mark(path)
            if got != want:
                out.append("%s was built from %s, the sources are %s" % (rel, got or "unknown sources", want))
    return out


def main(args):
    if args[:1] == ["--header"]:
        text = '#define MQ_SOURCE_MARK "%s%s"\n' % (MARK, source_mark())
        old = None
        if os.path.isfile(args[1]):
            with open(args[1], encoding="ascii") as f:
                old = f.read()
        if old != text:                 # an untouched header means nothing to rebuild
            with open(args[1], "w", encoding="ascii") as f:
                f.write(text)
    elif args[:1] == ["--check"]:
        wrong = stale()
        print("\n".join(wrong) or "The engine programs match their sources.")
        return 1 if wrong else 0
    else:
        print(source_mark())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
