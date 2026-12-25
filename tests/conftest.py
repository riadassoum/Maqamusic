# -*- coding: utf-8 -*-
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.join(os.path.dirname(HERE), "globalPlugins", "maqamKeyboard")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nvda_stubs  # noqa: E402

# So that a module of the add-on imported on its own already finds wx, ui and _().
nvda_stubs.install(os.path.join(HERE, "_no_config"))


@pytest.fixture
def env(tmp_path):
    """The add-on, freshly imported on top of silent stubs."""
    _mod, e = nvda_stubs.load_plugin(tmp_path)
    yield e
    for p in list(e.plugins):
        p.terminate()


@pytest.fixture
def plugin(env):
    """A GlobalPlugin that has been created but not switched on."""
    return env.new_plugin()


@pytest.fixture
def playing(env, plugin):
    """A GlobalPlugin in play mode, switched on through its real key command."""
    env.chord("NVDA+shift+p")
    assert plugin.play_mode
    env.spoken.clear()
    return plugin
