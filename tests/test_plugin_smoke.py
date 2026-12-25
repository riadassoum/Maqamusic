# -*- coding: utf-8 -*-


def test_every_optional_module_loads(env):
    missing = [n for n in dir(env.mod) if n.isupper() and getattr(env.mod, n) is None]
    assert missing == []


def test_on_play_off(env, plugin):
    env.chord("NVDA+shift+p")
    assert plugin.play_mode
    assert not env.press("z")
    assert len(plugin.synth.log) == 1
    env.release("z")
    env.tap("escape")
    assert not plugin.play_mode
    assert env.press("z") and env.release("z")


def test_off_means_the_keyboard_is_untouched(env, plugin):
    for k in "q w 1 f2 leftarrow space escape".split():
        assert env.press(k) and env.release(k)


def test_terminate_releases_everything(env, plugin):
    env.chord("NVDA+shift+p")
    plugin.terminate()
    assert env.decider.handlers == []
    assert env.gui.settingsDialogs.NVDASettingsDialog.categoryClasses == []


def test_every_gesture_has_a_script(env, plugin):
    for g, name in plugin._FEATURE_GESTURES.items():
        assert hasattr(plugin, name), g


def test_launch_key_is_free_in_nvda(env, plugin):
    """NVDA+Shift+M hid a command of NVDA's laptop layout, so the key is P now."""
    env.chord("NVDA+shift+m")
    assert not plugin.play_mode
    env.chord("NVDA+shift+p")
    assert plugin.play_mode
    env.chord("NVDA+shift+p")
    assert not plugin.play_mode
