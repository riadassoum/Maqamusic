# -*- coding: utf-8 -*-
"""The manual names only keys that exist, and its tables are up to date."""
import os
import re
import sys
from html.parser import HTMLParser

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import keytables  # noqa: E402

BLOCK = re.compile(r"<!-- keys:(\w+) -->.*?<!-- /keys:\1 -->", re.S)
# Keys of NVDA itself that the manuals may mention.
NVDAS_OWN = {"NVDA+N"}


def manual(lang):
    with open(os.path.join(ROOT, *keytables.MANUALS[lang].split("/")), encoding="utf-8") as fp:
        return fp.read()


@pytest.fixture(scope="module")
def tables():
    plugin, commands = keytables._add_on()
    yield plugin, commands
    plugin.terminate()


@pytest.mark.parametrize("lang", sorted(keytables.MANUALS))
def test_tables_are_up_to_date(tables, lang):
    text = manual(lang)
    if not BLOCK.search(text):
        pytest.skip("no tables in this manual yet")
    assert keytables.filled(text, *tables, lang=lang) == text, \
        "run: python3 tools/keytables.py --write"


def test_every_command_is_in_a_table(tables):
    plugin, commands = tables
    text = manual("en")
    assert {m.group(1) for m in BLOCK.finditer(text)} == {"live", "studio"}
    listed = sum(len(rows) for _t, rows in keytables.live_groups(plugin))
    assert listed == len([n for n in dir(plugin) if n.startswith("script_")])
    assert sum(len(r) for _m, r in keytables.studio_groups(commands)) == len(commands.table())


@pytest.mark.parametrize("lang", sorted(keytables.MANUALS))
def test_every_key_in_the_text_exists(tables, lang):
    plugin, commands = tables
    text = BLOCK.sub("", manual(lang))
    if text == manual(lang):
        pytest.skip("this manual has not been brought to 4.0 yet")
    live = {k for _t, rows in keytables.live_groups(plugin) for _d, keys in rows for k in keys}
    studio = {k for _m, rows in keytables.studio_groups(commands) for _n, k, _h in rows}

    def found(pattern):
        return {re.sub("&#x27;|&#39;", "'", k) for k in re.findall(pattern, text)}
    assert found(r"<kbd[^>]*>(NVDA\+[^<]+)</kbd>") - live - NVDAS_OWN == set()
    # <kbd class="studio"> marks a key of the studio window. The arrows that move
    # through its lists, Tab and the like are plain <kbd>.
    assert found(r'<kbd[^>]*class="studio"[^>]*>([^<]+)</kbd>') - studio == set()


class Outline(HTMLParser):
    VOID = {"meta", "br", "hr", "img", "link", "input"}

    def __init__(self):
        HTMLParser.__init__(self)
        self.open, self.levels, self.ids, self.links, self.errors = [], [], [], [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if re.match(r"h\d$", tag):
            self.levels.append(int(tag[1]))
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if attrs.get("href", "").startswith("#"):
            self.links.append(attrs["href"][1:])
        if tag == "th" and attrs.get("scope") not in ("col", "row"):
            self.errors.append("a table heading without a scope")
        if tag not in self.VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.errors.append("%s closed at line %d" % (tag, self.getpos()[0]))


def test_the_manual_can_be_walked_by_headings():
    o = Outline()
    o.feed(manual("en"))
    assert o.errors == [] and o.open == []
    assert o.levels[0] == 1 and o.levels.count(1) == 1
    assert all(b - a <= 1 for a, b in zip(o.levels, o.levels[1:]))      # no level skipped
    assert len(set(o.ids)) == len(o.ids) and set(o.links) <= set(o.ids)
