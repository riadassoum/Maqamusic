# -*- coding: utf-8 -*-
"""Pack the released 3.9.3 again from its import in the repository.

    python make_old.py FOLDER OUT.nvda-addon

FOLDER is a checkout of commit ef1f606, which holds the release's files
unchanged. Only the files of files-3.9.3.txt go in, as in the release."""

import os
import sys
import zipfile

folder, out = sys.argv[1:3]
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "files-3.9.3.txt"), encoding="utf-8") as f:
    names = [n.strip() for n in f if n.strip() and not n.startswith("#")]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for name in names:
        # one compiled file slipped into the release; it does nothing
        if "__pycache__" not in name:
            z.write(os.path.join(folder, name), name)
print("%s: %d files" % (out, len(names)))
