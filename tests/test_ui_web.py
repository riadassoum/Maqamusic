# -*- coding: utf-8 -*-
"""The web page: its data matches the add-on's, and (with Playwright and a
Chromium or Chrome) it is driven in a real browser."""
import math
import os
import shutil
import sys

import pytest

import maqamat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import webdata  # noqa: E402

HTML = open(webdata.PAGE, encoding="utf-8").read()


def test_the_page_has_the_add_ons_maqams_and_rhythms():
    assert webdata.updated(HTML) == HTML, "run tools/webdata.py"


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    with api.sync_playwright() as p:
        try:
            b = p.chromium.launch(executable_path=chrome,
                                  args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
        except Exception as e:
            pytest.skip("no browser: %s" % str(e)[:80])
        yield b
        b.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    inside = ("init();\nwindow.T = { state, voices, ringing, freqForKey, activeDegrees, "
              "activeName, selectMaqam, selectInstrument, INSTRUMENTS, MAQAMS, "
              "held: () => state.heldPedal, drone: () => droneNodes, iqa: iqaInterval };\n")
    assert HTML.count("\ninit();\n") == 1
    page.set_content(HTML.replace("\ninit();\n", "\n" + inside))
    yield page
    assert page.errors == []
    page.close()


def said(page, part):
    """The announcement holding `part`; it comes a moment after the key, and on
    a busy machine a longer moment."""
    page.wait_for_function("p => document.querySelector('#announcer').innerText.includes(p)",
                           arg=part, timeout=5000)
    return page.inner_text("#announcer")


def test_every_key_of_every_maqam_is_in_tune(page):
    got = page.evaluate("""() => T.MAQAMS.map((m, i) => {
        T.selectMaqam(i);
        return ["KeyZ","KeyX","KeyC","KeyV","KeyB","KeyN","KeyM","Comma","KeyA","KeyQ","KeyI"]
            .map(k => T.freqForKey(k, 0)); })""")
    places = [(c, 0) for c in range(8)] + [(0, 1), (0, 2), (7, 2)]
    for m, freqs in zip(maqamat.MAQAMS, got):
        for (col, row), f in zip(places, freqs):
            want = maqamat.freq_for(m, col, row)
            assert abs(1200 * math.log2(f / want)) < 0.01, (m["n"], col, row)
    assert len(got) == len(maqamat.MAQAMS)


def test_octave_shift_changes_the_pitch(page):
    before = page.evaluate("T.freqForKey('KeyZ', 0)")
    page.keyboard.press("Control+ArrowUp")
    assert page.evaluate("T.freqForKey('KeyZ', 0)") == pytest.approx(before * 2)


def test_the_drone_sits_on_the_half_flat_tonic(page):
    sikah = [m["n"] for m in maqamat.MAQAMS].index("Sikah")
    page.evaluate("T.selectMaqam(%d)" % sikah)
    page.keyboard.press("Control+d")
    # the audio thread takes the frequency over when it next runs
    page.wait_for_function("""() => T.drone() && Math.abs(1200 * Math.log2(
        T.drone().nodes[0].frequency.value / T.freqForKey('KeyZ', 0))) < 0.1""", timeout=5000)
    page.keyboard.press("Shift+W")
    text = said(page, "third")
    assert "E half-flat" in text and "Rast.5" not in text


def test_rhythm_speed(page):
    # Maqsum: 16 cells over 4 beats; at 100 a minute a cell lasts 150 ms
    assert page.evaluate("T.iqa()") == pytest.approx(150)


def test_playing_is_ready_at_once_and_reachable(page):
    active = "document.activeElement.id"
    assert page.evaluate(active) == "kbRows"
    assert page.get_attribute("#kbRows", "role") == "application"
    page.keyboard.down("a")
    assert page.evaluate("T.ringing.size") == 1
    page.keyboard.up("a")


def test_lists_are_one_tab_stop_with_arrows(page):
    for name in ("maqamList", "instList", "lowerChoices", "upperChoices", "iqaChoices"):
        stops = page.evaluate("[...document.querySelectorAll('#%s button')].filter(b => b.tabIndex === 0)"
                              ".map(b => b.getAttribute('aria-selected'))" % name)
        assert stops == ["true"], name
    page.focus("#maqamList button[tabindex='0']")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    assert page.inner_text("#maqamName") == maqamat.MAQAMS[1]["n"]


def test_space_presses_a_focused_button(page):
    page.focus("#speakNotesBtn")
    page.keyboard.press("Space")
    assert page.get_attribute("#speakNotesBtn", "aria-pressed") == "true"
    assert not page.evaluate("T.held()")
    page.focus("#kbRows")
    page.keyboard.down("Space")
    assert page.evaluate("T.held()")
    page.keyboard.up("Space")
    assert not page.evaluate("T.held()")


def test_a_latched_pedal_survives_space(page):
    page.keyboard.press("Control+h")
    page.keyboard.press("Space")
    assert page.evaluate("T.held()")


def test_a_played_back_ney_stops(page):
    ney = page.evaluate("T.INSTRUMENTS.findIndex(i => i.n === 'Ney')")
    page.evaluate("T.selectInstrument(%d)" % ney)
    page.wait_for_timeout(700)
    page.keyboard.press("F2")
    page.keyboard.down("a")
    page.wait_for_timeout(150)
    page.keyboard.up("a")
    page.keyboard.press("F2")
    page.wait_for_function("T.voices.size === 0", timeout=3000)
    page.keyboard.press("F3")
    page.wait_for_function("T.voices.size === 1", timeout=3000)
    page.wait_for_function("T.voices.size === 0", timeout=3000)


def test_first_press_of_reverb_turns_it_off(page):
    page.keyboard.press("Control+Shift+V")
    assert said(page, "Reverb") == "Reverb off"


def test_help_dialog_takes_and_returns_the_focus(page):
    page.focus("#metroBtn")
    page.keyboard.press("F1")
    assert page.evaluate("!!document.activeElement.closest('#maqamHelpDialog')")
    page.keyboard.press("a")
    assert page.evaluate("T.ringing.size") == 0
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "helpCloseBtn"
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.id") == "metroBtn"


def test_everything_that_takes_the_focus_has_a_name(page):
    tree = page.evaluate("""() => [...document.querySelectorAll('button, input, [tabindex="0"]')]
        .filter(e => !(e.getAttribute('aria-label') || e.textContent.trim()
                       || (e.labels && e.labels.length) || e.getAttribute('aria-labelledby')))
        .map(e => e.outerHTML)""")
    assert tree == []


def test_no_jins_is_spoken_with_its_table_suffix(page):
    page.evaluate("T.MAQAMS.forEach((m, i) => T.selectMaqam(i))")
    for i in range(len(maqamat.MAQAMS)):
        page.evaluate("T.selectMaqam(%d)" % i)
        labels = page.evaluate("[...document.querySelectorAll('.jins-choice')].map(b => b.getAttribute('aria-label'))")
        assert not [x for x in labels if "Tri" in x or "." in x], labels
        assert page.evaluate("T.activeName().name") == maqamat.MAQAMS[i]["n"]
