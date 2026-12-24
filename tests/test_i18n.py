# -*- coding: utf-8 -*-
"""The translation tool and the state of the Arabic catalogue."""
import gettext
import io
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import i18n  # noqa: E402

LANG = os.path.join(ROOT, "locale", "ar", "LC_MESSAGES")


@pytest.fixture(scope="module")
def arabic():
    return i18n.read_po(os.path.join(LANG, "nvda.po"))


def test_po_and_mo_agree(arabic):
    header, entries = arabic
    with open(os.path.join(LANG, "nvda.mo"), "rb") as f:
        data = f.read()
    assert data == i18n.compile_mo(header, entries)
    t = gettext.GNUTranslations(io.BytesIO(data))     # as NVDA reads it
    done = [e for e in entries if e.msgstr and not e.fuzzy and not e.obsolete]
    assert len(done) > 1000
    for e in done:
        assert t.gettext(e.msgid) == e.msgstr


def test_no_translation_breaks_its_text(arabic):
    bad = [(e.msgid, b) for e in arabic[1] if e.msgstr and not e.fuzzy and not e.obsolete
           for b in i18n.check_pair(e.msgid, e.msgstr)]
    assert bad == []


def test_every_string_can_be_found():
    _found, problems = i18n.extract()
    assert problems == []


def test_terms_that_were_wrong(arabic):
    t = {e.msgid: e.msgstr for e in arabic[1]}
    # quarter-tone flat is half a bemol; a whole note is not a whole tone; the
    # velocity of a note is not its speed; reverb and echo are two effects
    assert t["Quarter flat."] == u"نصف بيمول."
    assert t["Whole note"] == t["whole note"]
    assert u"السرعة" not in t["Note &loudness (velocity, 1-127):"]
    assert t["Reverb on"].split()[0] != t["Echo on"].split()[0]
    assert not [k for k, v in t.items() if u"مقاميوزك" in v]


SOURCE = '''
# Translators: greets the user.
# On start.
say(_("Hello {name}").format(name=n))
x = [_("Old wording here"), _("two "
     "parts"), _(variable)]
'''


@pytest.fixture
def project(tmp_path):
    plugin = tmp_path / "globalPlugins" / "maqamKeyboard"
    (plugin / "studio").mkdir(parents=True)
    (plugin / "a.py").write_text(SOURCE, encoding="utf-8")
    (plugin / "studio" / "b.py").write_text('_("Hello {name}")\n_("tab\\tCtrl+S \\"q\\"")\n')
    cat = tmp_path / "locale" / "ar" / "LC_MESSAGES"
    cat.mkdir(parents=True)
    (cat / "nvda.po").write_text(
        'msgid ""\nmsgstr "Language: ar\\n"\n\n'
        '# a note by the translator\nmsgid "Hello {name}"\nmsgstr "HALLO {name}"\n\n'
        'msgid "Old wording hear"\nmsgstr "ALT"\n\nmsgid "gone for ever"\nmsgstr "WEG"\n',
        encoding="utf-8")
    return tmp_path


def test_merge_keeps_marks_and_sets_aside(project):
    said = []
    assert i18n.run(str(project), out=said.append) == 0
    po = project / "locale" / "ar" / "LC_MESSAGES" / "nvda.po"
    text = po.read_text(encoding="utf-8")
    e = {x.msgid: x for x in i18n.read_po(str(po))[1]}
    assert e["Hello {name}"].msgstr == "HALLO {name}"
    assert "# a note by the translator" in text
    assert "#. Translators: greets the user. On start." in text
    assert "studio/b.py" in text and "two parts" in e
    assert e["Old wording here"].fuzzy and e["Old wording here"].msgstr == "ALT"
    assert e["gone for ever"].obsolete
    assert e['tab\tCtrl+S "q"'].msgstr == ""
    # a second run changes nothing, and the check agrees
    assert i18n.run(str(project), out=said.append) == 0
    assert po.read_text(encoding="utf-8") == text
    assert i18n.run(str(project), check=True, out=said.append) == 0
    # a fuzzy translation is not shown
    with open(str(po)[:-2] + "mo", "rb") as f:
        t = gettext.GNUTranslations(f)
    assert t.gettext("Old wording here") == "Old wording here"


@pytest.mark.parametrize("msgid, msgstr", [
    ("{n} notes", u"{m} نغمة"), ("{s:.0f} s", "{s} s"), ("&Open", u"افتح"),
    ("Save\tCtrl+S", u"حفظ\tCtrl+ح"), (" flat", u"بيمول"),
    ("A|*.wav|B|*.*", u"أ|*.wav|ب|*.mid"), ("50%d", "50"),
])
def test_mistakes_are_found(msgid, msgstr):
    assert i18n.check_pair(msgid, msgstr)


def test_texts_that_can_never_be_translated_are_reported(tmp_path):
    p = tmp_path / "globalPlugins" / "maqamKeyboard"
    p.mkdir(parents=True)
    (p / "a.py").write_text('_(f"{n} notes")\n_("a" + b)\n_("{n}".format(n=1))\n_("")\n')
    assert len(i18n.extract(str(tmp_path))[1]) == 4
