# -*- coding: utf-8 -*-
"""Check that the built add-on holds everything it should.

    python check_package.py Maqamusic-x.nvda-addon

files-3.9.3.txt is the content of the 3.9.3 release: nothing in it may drop out
of a build by accident. A file that is retired on purpose goes in RETIRED with
the reason. The engine and the studio are expected as soon as the repository
has them.
"""

import os
import sys
import zipfile

from common import HERE, Results

RETIRED = {
    # "path/in/the/addon": "why it is gone",
}
ROOT = os.path.dirname(os.path.dirname(HERE))
PLUGIN = "globalPlugins/maqamKeyboard/"


def main():
    with zipfile.ZipFile(sys.argv[1]) as z:
        names = set(z.namelist())
        broken = z.testzip()
    results = Results("Contents of " + os.path.basename(sys.argv[1]))

    def old():
        with open(os.path.join(HERE, "files-3.9.3.txt"), encoding="utf-8") as f:
            wanted = set(f.read().split("\n")) - {""} - set(RETIRED)
        lost = sorted(wanted - names)
        assert not lost, "%d of %d missing: %s" % (len(lost), len(wanted), ", ".join(lost))
        return "%d files" % len(wanted)
    results.check("every file of the 3.9.3 release is there", old)

    def modules():
        lost = []
        for folder, dirs, files in os.walk(os.path.join(ROOT, PLUGIN)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                rel = os.path.relpath(os.path.join(folder, f), ROOT).replace(os.sep, "/")
                if f.endswith(".py") and rel not in names:
                    lost.append(rel)
        assert not lost, "missing: " + ", ".join(sorted(lost))
    results.check("every Python module of the repository is there", modules)

    if os.path.isfile(os.path.join(ROOT, "engine", "src", "rpc", "main.cpp")):
        def engine():
            lost = [n for n in ("engine/maqamengine.exe", "engine/maqamengine32.exe")
                    if PLUGIN + n not in names]
            assert not lost, "missing: " + ", ".join(lost)
        results.check("both engine programs are there", engine)

    def clean():
        junk = [n for n in names if "__pycache__" in n or n.endswith((".pyc", ".tmp"))]
        assert not junk and not broken, "junk %s, corrupt %s" % (junk, broken)
    results.check("the archive is sound and holds no leftovers", clean)
    return results.finish(os.path.join(HERE, "out"))


if __name__ == "__main__":
    sys.exit(main())
