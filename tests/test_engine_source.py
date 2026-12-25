# -*- coding: utf-8 -*-
"""The engine programs in the add-on are the ones their sources make."""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import engine_source  # noqa: E402


def being_edited():
    """Somebody is working on the sources here: the programs come later."""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", "engine/src", "engine/cmake",
                              "engine/third_party", "engine/CMakeLists.txt"],
                             cwd=ROOT, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and bool(out.stdout.strip())


@pytest.mark.skipif(being_edited(), reason="the engine's sources have uncommitted changes")
def test_the_shipped_engines_match_their_sources():
    assert engine_source.stale() == []


@pytest.fixture
def tree(tmp_path):
    for sub in ("src/core", "cmake", "third_party"):
        os.makedirs(tmp_path / "engine" / sub)
    (tmp_path / "engine/CMakeLists.txt").write_bytes(b"project(x)\n")
    (tmp_path / "engine/src/core/a.cpp").write_bytes(b"int a;\nint b;\n")
    for rel in engine_source.PROGRAMS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"MZ.." + (engine_source.MARK + engine_source.source_mark(tmp_path)).encode() + b"\0..")
    return tmp_path


def test_a_change_is_noticed_and_line_ends_are_not(tree):
    assert engine_source.stale(tree) == []
    code = tree / "engine/src/core/a.cpp"
    code.write_bytes(b"int a;\r\nint b;\r\n")
    assert engine_source.stale(tree) == []
    code.write_bytes(b"int a;\nint c;\n")
    assert len(engine_source.stale(tree)) == 2
    code.write_bytes(b"int a;\nint b;\n")
    (tree / "engine/src/new.h").write_bytes(b"\n")
    assert len(engine_source.stale(tree)) == 2


def test_tests_and_build_folders_do_not_count(tree):
    for sub in ("tests", "build-64"):
        os.makedirs(tree / "engine" / sub)
        (tree / "engine" / sub / "x.cpp").write_bytes(b"x")
    assert engine_source.stale(tree) == []


def test_a_program_without_a_mark_is_refused(tree):
    (tree / engine_source.PROGRAMS[1]).write_bytes(b"MZ")
    assert len(engine_source.stale(tree)) == 1


def test_the_packager_stops(tree):
    import importlib.util
    spec = importlib.util.spec_from_file_location("mq_build_mark", os.path.join(ROOT, "build.py"))
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.ROOT = str(tree)
    shutil.copytree(os.path.join(ROOT, "tools"), tree / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    b.check_engine()
    (tree / "engine/src/core/a.cpp").write_bytes(b"changed")
    with pytest.raises(SystemExit) as e:
        b.check_engine()
    assert "build.sh" in str(e.value)
