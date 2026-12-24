#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Translations of the add-on: collect the strings, merge them into the .po,
check them, and compile the .mo. Needs only Python's standard library.

    python3 tools/i18n.py             merge, compile and report
    python3 tools/i18n.py --check     change nothing; fail on any mistake, and on
                                      a .po or .mo that is out of date
    python3 tools/i18n.py --missing   also list every string without a translation

Existing translations are never thrown away. A string that has been reworded
keeps its old translation marked "fuzzy" (to be looked at; NVDA shows English
until the mark is removed), and one that is no longer used moves to the end of
the file, marked "#~".
"""
import ast
import difflib
import os
import re
import string
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = "globalPlugins/maqamKeyboard"
NAMES = ("_",)          # the functions whose argument is translated


class Entry(object):
    def __init__(self, msgid, msgstr=""):
        self.msgid = msgid
        self.msgstr = msgstr
        self.fuzzy = False
        self.obsolete = False
        self.comments = []     # for translators, taken from the source
        self.notes = []        # written by the translator, kept as they are
        self.files = []


# ------------------------------------------------------------- the sources ---
def source_files(root=ROOT):
    out = []
    for dirpath, dirnames, names in os.walk(os.path.join(root, *PLUGIN.split("/"))):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", "tests"))
        out += [os.path.join(dirpath, n) for n in sorted(names) if n.endswith(".py")]
    return out


def _translator_comment(lines, lineno):
    """The "Translators:" comment just above a line (which may start in the middle
    of a longer statement)."""
    i = lineno - 2
    # step over up to three lines of the same statement to find the comment
    for _i in range(3):
        if i >= 0 and not lines[i].strip().startswith("#") and lines[i].strip():
            i -= 1
    block = []
    while i >= 0 and lines[i].strip().startswith("#"):
        block.insert(0, lines[i].strip().lstrip("#").strip())
        i -= 1
    for n, text in enumerate(block):
        if text.startswith("Translators:"):
            return " ".join(block[n:])
    return ""


def extract(root=ROOT):
    """Every translatable string, in source order: ({msgid: Entry}, problems)."""
    found, problems = {}, []
    for path in source_files(root):
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        lines = text.split("\n")
        calls = [n for n in ast.walk(ast.parse(text, rel))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id in NAMES and len(n.args) == 1]
        for node in sorted(calls, key=lambda n: (n.lineno, n.col_offset)):
            arg = node.args[0]
            if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                # _(variable) is fine when the text is marked elsewhere; an
                # f-string or a sum can never be found in the catalogue
                if isinstance(arg, (ast.JoinedStr, ast.BinOp)):
                    problems.append("%s:%d: _() of a text built while running"
                                    % (rel, node.lineno))
                elif isinstance(arg, ast.Call):
                    problems.append("%s:%d: _() around the finished text; put "
                                    ".format() outside it" % (rel, node.lineno))
                continue
            if not arg.value:
                problems.append("%s:%d: _() of an empty text" % (rel, node.lineno))
                continue
            e = found.setdefault(arg.value, Entry(arg.value))
            if rel not in e.files:
                e.files.append(rel)
            c = _translator_comment(lines, node.lineno)
            if c and c not in e.comments:
                e.comments.append(c)
    return found, problems


# ----------------------------------------------------------------- the .po ---
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


def _unquote(s):
    s = s.strip()
    if len(s) < 2 or s[0] != '"' or s[-1] != '"':
        raise ValueError("not a quoted string: %s" % s)
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(0)), s[1:-1])


def read_po(path):
    """The header text and the entries, in file order."""
    entries, cur, field, header = [], None, None, ""
    pending = {"fuzzy": False, "notes": []}

    def finish():
        if cur is not None and (cur.msgid or cur.msgstr):
            entries.append(cur)

    with open(path, encoding="utf-8") as f:
        for no, raw in enumerate(f, 1):
            line = raw.strip()
            obsolete = line.startswith("#~")
            if obsolete:
                line = line[2:].strip()
            if line.startswith("#"):
                if line.startswith("#,"):
                    pending["fuzzy"] = pending["fuzzy"] or "fuzzy" in line
                elif not line.startswith(("#.", "#:", "#|")) and line != "#":
                    pending["notes"].append(line)
            elif line.startswith("msgid "):
                finish()
                cur, field = Entry(_unquote(line[6:])), "msgid"
                cur.fuzzy, cur.notes, cur.obsolete = pending["fuzzy"], pending["notes"], obsolete
                pending = {"fuzzy": False, "notes": []}
            elif line.startswith("msgstr "):
                field = "msgstr"
                cur.msgstr = _unquote(line[7:])
            elif line.startswith('"'):
                setattr(cur, field, getattr(cur, field) + _unquote(line))
            elif line:
                raise ValueError("%s:%d: cannot read %r" % (path, no, line))
    finish()
    if entries and entries[0].msgid == "":
        header = entries.pop(0).msgstr
    return header, entries


def _quoted(keyword, text, prefix=""):
    def esc(s):
        return ('"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
                .replace("\t", "\\t").replace("\r", "\\r") + '"')
    if len(text) <= 70 and "\n" not in text[:-1]:
        return "%s%s %s\n" % (prefix, keyword, esc(text))
    pieces, line = [], ""
    for word in re.findall(r"[^ \n]*(?:\n|[ ]+|$)", text):
        if line and (len(line) + len(word) > 76 or line.endswith("\n")):
            pieces.append(line)
            line = ""
        line += word
    if line:
        pieces.append(line)
    return "%s%s \"\"\n" % (prefix, keyword) + "".join(
        "%s%s\n" % (prefix, esc(p)) for p in pieces)


def format_po(header, entries):
    out = [_quoted("msgid", "") + _quoted("msgstr", header)]
    if out and header:
        out[0] = 'msgid ""\nmsgstr ""\n' + "".join(
            '"%s\\n"\n' % ln.replace("\\", "\\\\").replace('"', '\\"')
            for ln in header.rstrip("\n").split("\n"))
    for e in [e for e in entries if not e.obsolete] + [e for e in entries if e.obsolete]:
        p = "#~ " if e.obsolete else ""
        s = "".join(n + "\n" for n in e.notes)
        if not e.obsolete:
            s += "".join("#. %s\n" % c for c in e.comments)
            s += "".join("#: %s\n" % f for f in e.files)
        if e.fuzzy:
            s += "#, fuzzy\n"
        out.append(s + _quoted("msgid", e.msgid, p) + _quoted("msgstr", e.msgstr, p))
    return "\n".join(out)


def merge(found, old):
    """The new list of entries: found strings with their translations, then the
    unused ones."""
    known = {}
    for e in old:
        if e.msgid in known and known[e.msgid].msgstr and not e.msgstr:
            continue
        known[e.msgid] = e
    unused = {k: e for k, e in known.items() if k not in found and e.msgstr}
    result = []
    for msgid, new in found.items():
        had = known.get(msgid)
        if had is not None:
            new.msgstr, new.fuzzy, new.notes = had.msgstr, had.fuzzy, had.notes
        result.append(new)
    plain = {_plain(k): k for k in unused}
    for e in result:
        if e.msgid in known or not unused:
            continue
        near = difflib.get_close_matches(_plain(e.msgid), plain, n=1, cutoff=0.8)
        # only a rewording: a text filled in differently is another text
        if near and _fields(plain[near[0]]) == _fields(e.msgid):
            e.msgstr, e.fuzzy = unused[plain[near[0]]].msgstr, True
    for e in unused.values():
        e.obsolete = True
    return result + list(unused.values())


def _plain(text):
    return text.replace("&", "").lower()


# ------------------------------------------------------------------ checks ---
def _fields(text):
    """The {names} and %-codes a text will be filled in with."""
    out = []
    try:
        for _lit, name, spec, conv in string.Formatter().parse(text):
            if name is not None:
                out.append("{%s}" % name + (":" + spec if spec else ""))
    except ValueError:
        out.append("(broken braces)")
    out += re.findall(r"%[-+ 0#]*\d*(?:\.\d+)?[sdifgeEr]\b", text)
    return sorted(set(out))


def check_pair(msgid, msgstr):
    """What is wrong with one translation, as a list of sentences."""
    bad = []
    if _fields(msgid) != _fields(msgstr):
        bad.append("placeholders differ: %s, but %s" % (_fields(msgid), _fields(msgstr)))
    keys = lambda s: len(re.findall(r"&(?!&|\s)", s.replace("&&", "")))
    if "\t" in msgid or "\t" in msgstr:
        if msgid.partition("\t")[2] != msgstr.partition("\t")[2]:
            bad.append("the shortcut after the tab must stay as it is")
    if keys(msgid) != keys(msgstr):
        bad.append("needs %d letter(s) marked with &, has %d" % (keys(msgid), keys(msgstr)))
    if "|*" in msgid and re.findall(r"\|([^|]*)", msgid)[::2] != re.findall(r"\|([^|]*)", msgstr)[::2]:
        bad.append("the file patterns of a file dialog must stay as they are")
    for edge, name in ((lambda s: s[:len(s) - len(s.lstrip())], "start"),
                       (lambda s: s[len(s.rstrip()):], "end")):
        if edge(msgid) != edge(msgstr):
            bad.append("spaces or line ends at the %s differ" % name)
    if any(ord(c) < 32 and c not in "\n\t" for c in msgstr):
        bad.append("contains a control character")
    return bad


# ----------------------------------------------------------------- the .mo ---
def compile_mo(header, entries):
    """The bytes of a .mo: the header and every finished translation, sorted."""
    table = {"": header}
    for e in entries:
        if e.msgstr and not e.fuzzy and not e.obsolete:
            table[e.msgid] = e.msgstr
    items = sorted((k.encode("utf-8"), v.encode("utf-8")) for k, v in table.items())
    n = len(items)
    pos = 28 + 16 * n
    ids, strs, data = [], [], b""
    for index, column in ((0, ids), (1, strs)):
        for pair in items:
            column.append(struct.pack("<II", len(pair[index]), pos + len(data)))
            data += pair[index] + b"\0"
    return (struct.pack("<7I", 0x950412DE, 0, n, 28, 28 + 8 * n, 0, 0)
            + b"".join(ids) + b"".join(strs) + data)


# -------------------------------------------------------------------- main ---
def run(root=ROOT, lang="ar", check=False, list_missing=False, out=print):
    folder = os.path.join(root, "locale", lang, "LC_MESSAGES")
    po, mo = os.path.join(folder, "nvda.po"), os.path.join(folder, "nvda.mo")
    found, problems = extract(root)
    header, old = read_po(po)
    entries = merge(found, old)
    live = [e for e in entries if not e.obsolete]
    for e in live:
        if e.msgstr and not e.fuzzy:
            problems += ["%r: %s" % (e.msgid[:60], b) for b in check_pair(e.msgid, e.msgstr)]
    text, binary = format_po(header, entries), compile_mo(header, entries)
    if check:
        with open(po, encoding="utf-8") as f:
            if f.read() != text:
                problems.append("nvda.po is out of date: run tools/i18n.py")
        with open(mo, "rb") as f:
            if f.read() != binary:
                problems.append("nvda.mo does not match nvda.po: run tools/i18n.py")
    else:
        with open(po, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        with open(mo, "wb") as f:
            f.write(binary)
    missing = [e for e in live if not e.msgstr]
    fuzzy = [e for e in live if e.fuzzy]
    out("%s: %d strings, %d translated, %d to check (fuzzy), %d missing, %d no longer used"
        % (lang, len(live), len(live) - len(missing) - len(fuzzy), len(fuzzy),
           len(missing), len(entries) - len(live)))
    if list_missing:
        for e in fuzzy:
            out("fuzzy: %r" % e.msgid)
        for e in missing:
            out("missing: %r" % e.msgid)
    for p in problems:
        out("PROBLEM " + p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(run(check="--check" in sys.argv, list_missing="--missing" in sys.argv))
