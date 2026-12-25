# -*- coding: utf-8 -*-
"""The key hook: what is captured, what is let through, and what never sticks."""
import os
import sys

import pytest

from nvda_stubs import FocusObject


def kh():
    return sys.modules["keyboardHandler"]


def oud(plugin):
    """Pick an instrument that rings while its key is held."""
    synth = sys.modules["synth"]
    plugin.instrument = next(i for i, x in enumerate(synth.INSTRUMENTS) if x.get("sustain"))


# ------------------------------------------------------- modifiers never stick
@pytest.mark.parametrize("nvda", ["capslock", "insert", "numpadinsert"])
def test_nvda_key_is_seen_and_released_by_nvda(env, plugin, nvda):
    env.nvda_key = nvda
    env.chord("NVDA+shift+p")
    assert plugin.play_mode
    assert kh().currentModifiers == set()
    env.press("NVDA")
    assert kh().currentModifiers, "NVDA must see its own key go down in play mode"
    env.release("NVDA")
    assert kh().currentModifiers == set()
    env.press("z")
    assert len(plugin.synth.log) == 1
    env.release("z")


@pytest.mark.parametrize("alt", ["alt", "ralt"])
def test_alt_is_released_for_nvda_and_windows(env, playing, alt):
    env.press(alt)
    assert not env.press("z")
    env.release("z")
    env.release(alt)
    assert env.os_down == set()
    assert kh().currentModifiers == set()


def test_bare_alt_does_not_open_the_menu_bar(env, playing):
    env.tap("alt")
    assert [k for k, down in env.os_keys].index("mask") < env.os_keys.index(("alt", False))


def test_alt_and_a_note_does_not_open_the_menu_bar(env, playing):
    env.press("alt")
    env.tap("a")
    env.release("alt")
    assert ("mask", True) in env.os_keys


def test_captured_ctrl_shift_does_not_change_the_keyboard_language(env, playing):
    env.chord("NVDA+control+shift+r")
    assert ("mask", True) in env.os_keys


def test_repeated_chords_do_not_switch_caps_lock_on(env, playing):
    env.chord("NVDA+control+i")
    env.chord("NVDA+control+i")
    assert ("capslock", True) not in env.os_keys


def test_insert_pressed_last_is_still_the_nvda_key(env, playing):
    env.nvda_key = "insert"
    called = []
    playing.script_editInsertNote = lambda g: called.append(1)
    env.chord("control+alt+NVDA+n")
    assert called == []


# ------------------------------------------------------------- stuck notes
@pytest.mark.parametrize("held", ["control", "NVDA", "windows", "alt", "shift"])
def test_note_ends_whatever_modifier_is_down_at_release(env, playing, held):
    oud(playing)
    env.press("z")
    assert len(playing.synth.ringing) == 1
    env.press(held)
    env.release("z")
    env.release(held)
    assert playing.synth.ringing == []
    env.tap("z")
    assert len(playing.synth.log) == 2, "the key must play again"


def test_note_ends_when_a_dialog_opens_while_it_is_held(env, playing):
    oud(playing)
    env.press("z")
    playing._dialog_open = True
    assert not env.release("z")
    assert playing.synth.ringing == []


def test_bend_springs_back_when_shift_is_down_at_release(env, playing):
    env.press("rightarrow")
    assert playing._pitch_target > 0
    env.press("shift")
    env.release("rightarrow")
    env.release("shift")
    assert playing._pitch_target == 0


def test_second_arrow_keeps_its_bend_when_the_first_is_let_go(env, playing):
    env.press("rightarrow")
    env.press("leftarrow")
    env.release("rightarrow")
    assert playing._pitch_target < 0
    env.release("leftarrow")
    assert playing._pitch_target == 0


def test_a_lost_key_up_does_not_kill_the_key(env, playing):
    oud(playing)
    env.press("z")
    playing._key_time[(0x2C, False)] -= 5     # five seconds later, a new press
    env.press("z")
    assert len(playing.synth.log) == 2 and len(playing.synth.ringing) == 1


def test_auto_repeat_plays_once(env, playing):
    for _i in range(10):
        env.press("z")
    assert len(playing.synth.log) == 1


def test_auto_repeat_does_not_toggle(env, playing):
    for _i in range(5):
        env.press("f2")
    env.pump()
    assert playing.recording
    for k in ("NVDA", "control", "h", "h", "h", "h"):
        env.press(k)
    env.pump()
    assert playing.hold_pedal


def test_auto_repeat_still_steps_through_lists(env, playing):
    before = playing.maqam
    for k in ("NVDA", "shift", "rightarrow", "rightarrow", "rightarrow"):
        env.press(k)
    env.pump()
    assert playing.maqam == before + 3


# --------------------------------------------------- what is not ours passes
def test_windows_key_shortcuts_pass(env, playing):
    env.press("windows")
    for k in "r d e 1 f2".split():
        assert env.press(k) and env.release(k)
    env.release("windows")
    assert playing.synth.log == [] and not playing.recording


@pytest.mark.parametrize("scan", [0x10, 0x19, 0x20, 0x22, 0x24, 0x2E, 0x30, 0x32, 0x35])
def test_media_keys_and_numpad_divide_pass(env, playing, scan):
    fn = kh().internal_keyDownEvent
    assert env._on_hook_thread(fn, 0xAF, scan, True, False)
    assert playing.synth.log == []


def test_focus_in_a_dialog_or_in_nvda_itself_steps_aside(env, playing):
    dialog = FocusObject(role=4)
    env.set_focus(FocusObject(parent=FocusObject(parent=dialog)))
    assert env.press("z") and env.release("z")
    ours = FocusObject()
    ours.processID = os.getpid()
    env.set_focus(ours)
    assert env.press("z") and env.release("z")
    env.set_focus(FocusObject())
    assert not env.press("z")
    env.release("z")


def test_the_hook_never_asks_the_focused_program(env, playing):
    class Slow(object):
        def __getattr__(self, name):
            raise AssertionError("the key hook touched the focus object")
    env.focus = Slow()
    env.tap("z")
    assert env.log == [] and len(playing.synth.log) == 1


def test_everything_blocked_going_down_is_blocked_coming_up(env, playing):
    for k in "q a z 1 0 f1 f2 f9 space minus equal backspace leftarrow uparrow escape".split():
        env.os_keys.clear()
        env.press(k)
        env.release(k)
        assert env.os_keys == [], k


def test_all_maqamat_are_on_the_number_row(env, playing):
    n = len(env.mod.MAQ.MAQAMS)
    for i in range(n):
        mod = (None, "shift", "alt")[i // 10]
        env.chord((mod + "+" if mod else "") + "1234567890"[i % 10])
        assert playing.maqam == i


# ------------------------------------------------------------------ threads
def test_nothing_speaks_or_touches_wx_from_the_hook(env, playing):
    playing.speak_notes = True
    for k in "z 2 f1 f2 f3 f8 space minus equal backspace leftarrow uparrow escape".split():
        env.tap(k)
    assert env.thread_violations == []


def test_messages_from_a_worker_reach_the_main_thread(env, plugin):
    import threading
    t = threading.Thread(target=plugin._msg, args=("hello",))
    t.start()
    t.join()
    assert env.spoken == []
    env.pump()
    assert env.spoken == ["hello"] and env.thread_violations == []


def test_a_failing_command_says_so_and_is_logged(env, playing):
    def boom(gesture):
        raise ValueError("boom")
    playing.script_announceScale = boom
    env.chord("NVDA+shift+s")
    assert "did not work" in env.last()
    assert any("boom" in text for _lvl, text in env.log)


def test_escape_gives_the_next_key_back_at_once(env, playing):
    env.press("escape")
    assert env.press("z")          # before NVDA's main thread has run anything
    env.pump()
    assert env.last() == "Maqam keyboard off."
    assert list(playing._gestureMap) == ["kb:nvda+shift+p"]


def test_a_modifier_whose_release_was_lost_is_forgotten(env, playing):
    env.press("control")
    env.really_up = {0x11}
    assert not env.press("z")
    assert len(playing.synth.log) == 1
    env.release("z")
    env.release("control")


def test_notes_play_again_once_the_help_window_has_closed(env, playing):
    env.chord("f1")
    assert not playing._dialog_open, "the add-on still thinks a dialog is open"
    assert playing._dialog_tokens == set()


def test_a_key_the_user_gave_to_one_of_our_commands_reaches_nvda(env, playing, monkeypatch):
    kh, core = sys.modules["keyboardHandler"], sys.modules["inputCore"]
    plugin = playing

    class Gesture(object):
        def __init__(self, modifiers, vk, scan, extended):
            self.normalizedIdentifiers = ["kb:%d" % scan]

    class Map(object):
        def getScriptsForGesture(self, identifier):
            if identifier == "kb:%d" % 0x2C:        # Z
                yield type(plugin), "togglePlayMode"
            if identifier == "kb:%d" % 0x2D:        # X, unbound by the user
                yield type(plugin), None
            if identifier == "kb:%d" % 0x2E:        # C, somebody else's command
                yield Map, "other"
    monkeypatch.setattr(kh, "KeyboardInputGesture", Gesture, raising=False)
    monkeypatch.setattr(core.manager, "userGestureMap", Map(), raising=False)
    for key, passes in (("z", True), ("x", False), ("c", False)):
        env.nvda_commands.clear()
        env.chord("NVDA+control+alt+shift+" + key)
        assert bool(env.nvda_commands) is passes, key
    assert plugin.play_mode
