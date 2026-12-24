# -*- coding: utf-8 -*-
"""The packager: everything the add-on needs is in it, nothing else is, and it
stops when something is wrong."""
import importlib.util
import os
import shutil
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = "globalPlugins/maqamKeyboard/"


def load(root):
    spec = importlib.util.spec_from_file_location("mq_build", os.path.join(ROOT, "build.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.ROOT = str(root)
    return mod


@pytest.fixture
def tree(tmp_path):
    """A small copy of the project: real text files, one-byte stand-ins for the
    binaries."""
    b = load(ROOT)
    for rel in b.TOP_FILES + ["buildVars.py", "build.py"]:
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(os.path.join(ROOT, rel), dst)
    for rel in b.REQUIRED + b.REQUIRED_FROM_4:
        dst = tmp_path / P / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"#")
    return tmp_path


def test_the_real_tree_has_every_file_of_the_release():
    b = load(ROOT)
    files = b.gather_files()
    # the folders 3.9.3 shipped and the old packager left out
    for folder, least in [("native/", 11), ("native32/", 4), ("python32/", 33), ("vst/", 1)]:
        assert sum(f.startswith(P + folder) for f in files) >= least, folder
    assert "THIRD_PARTY_LICENSES.txt" in files
    assert len(files) == len(set(files))
    assert not [f for f in files if "__pycache__" in f or "/tests/" in f]


def test_metadata_agrees():
    assert load(ROOT).check_metadata() == load(ROOT).read_manifest_version()


def test_same_sources_give_the_same_bytes(tree):
    b = load(tree)
    (tree / P / "__pycache__").mkdir()
    (tree / P / "__pycache__" / "x.pyc").write_bytes(b"x")
    out = b.build_addon("1", b.gather_files())
    first = open(out, "rb").read()
    os.utime(tree / "LICENSE", (1, 1))
    assert open(b.build_addon("1", b.gather_files()), "rb").read() == first
    names = zipfile.ZipFile(out).namelist()
    assert names[0] == "manifest.ini"
    assert P + "studio/window.py" in names and P + "engine/maqamengine.exe" in names
    assert not [n for n in names if "pycache" in n]


@pytest.mark.parametrize("victim", ["native/bass.dll", "python32/python.exe", "web/maqam.html"])
def test_a_missing_file_stops_the_build(tree, victim):
    (tree / P / victim).unlink()
    with pytest.raises(SystemExit) as e:
        load(tree).gather_files()
    assert victim in str(e.value)


def test_the_engine_is_required_from_4_0(tree):
    (tree / P / "engine/maqamengine.exe").unlink()
    b = load(tree)
    assert b.gather_files("3.9.3")
    with pytest.raises(SystemExit) as e:
        b.gather_files("4.0")
    assert "maqamengine.exe" in str(e.value)


def test_a_stray_file_stops_the_build(tree):
    (tree / P / "notes.bak").write_text("x")
    with pytest.raises(SystemExit) as e:
        load(tree).gather_files()
    assert "notes.bak" in str(e.value)


def test_different_versions_stop_the_build(tree):
    p = tree / "manifest.ini"
    b = load(tree)
    old = b.read_manifest_version()
    p.write_text(p.read_text(encoding="utf-8").replace('"%s"' % old, '"99.1"'), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        b.check_metadata()
    assert "99.1" in str(e.value)
