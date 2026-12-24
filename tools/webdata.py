#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Copy the maqams, ajnas and rhythms from the add-on into web/maqam.html.

The web page is one self-contained file, so it carries its own copy of this data.
Kept by hand, the copy fell behind: maqams were missing and several rhythms were
wrong. Run this after changing maqamat.py or iqaat.py:

    python3 tools/webdata.py            write the page
    python3 tools/webdata.py --check    only say whether it is up to date
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "globalPlugins", "maqamKeyboard")
PAGE = os.path.join(PLUGIN, "web", "maqam.html")
START = "/* === DATA: written by tools/webdata.py from maqamat.py and iqaat.py === */\n"
END = "/* === END OF DATA === */\n"


def _js(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _table(name, rows, brackets):
    return "const %s = %s\n%s\n%s;\n" % (
        name, brackets[0], ",\n".join("  " + r for r in rows), brackets[1])


def build():
    if PLUGIN not in sys.path:
        sys.path.insert(0, PLUGIN)
    import iqaat
    import maqamat as m

    def ajnas(table):
        rows = []
        for name, deg in table.items():
            arabic = m.JINS_AR.get(name) or m.JINS_AR.get(name.split(".")[0], "")
            rows.append("%s: %s" % (_js(name), _js({
                "ar": arabic, "q": any(c % 100 for c in deg), "deg": deg})))
        return rows

    out = [_table("MAQAMS", [_js(x) for x in m.MAQAMS], "[]"),
           _table("LOWER_AJNAS", ajnas(m.LOWER_AJNAS), "{}"),
           _table("UPPER_AJNAS", ajnas(m.UPPER_AJNAS), "{}")]
    for name in ("LOWER_CHOICES_4", "LOWER_CHOICES_5", "UPPER_CHOICES_4",
                 "UPPER_CHOICES_5", "UPPER_CHOICES_SIKAH"):
        out.append("const %s = %s;\n" % (name, _js(getattr(m, name))))
    out.append("const MURAKKAB_NAMES = %s;\n" % _js(m.MURAKKAB_NAMES))
    out.append(_table("MAQAM_INFO", ["%s: %s" % (_js(k), _js(list(v)))
                                     for k, v in m.MAQAM_INFO.items()], "{}"))
    out.append("// res = pattern cells per whole note\n")
    out.append(_table("IQAAT", [_js({k: r[k] for k in ("n", "ar", "beats", "res", "pat")})
                                for r in iqaat.IQAAT], "[]"))
    return START + "".join(out) + END


def updated(html):
    pattern = re.escape(START) + ".*?" + re.escape(END)
    new, n = re.subn(pattern, lambda _m: build(), html, flags=re.S)
    if n != 1:
        raise SystemExit("The data markers are missing from web/maqam.html")
    return new


def main():
    with open(PAGE, encoding="utf-8") as f:
        old = f.read()
    new = updated(old)
    if new == old:
        print("web/maqam.html is up to date")
        return 0
    if "--check" in sys.argv:
        print("web/maqam.html is out of date: run tools/webdata.py")
        return 1
    with open(PAGE, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    print("web/maqam.html written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
