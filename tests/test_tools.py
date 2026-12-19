"""The scripts under ``tools/`` run as their docs say."""

import importlib.util
import shutil

import pytest

from conftest import TOOLS

_SPEC = importlib.util.spec_from_file_location("ioccc_score", TOOLS / "ioccc_score.py")
SCORE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(SCORE)


@pytest.mark.skipif(shutil.which("gcc") is None, reason="needs gcc")
def test_a_build_past_its_timeout_is_no_build(tmp_path):
    """An IOCCC build that compiles is one; one gcc does not finish in time is not, so the
    score goes on to the next entry."""
    src = tmp_path / "t.c"
    src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    flags = ([], [])
    assert SCORE.build(src, flags, tmp_path / "a.out", tmp_path)
    assert not SCORE.build(src, flags, tmp_path / "b.out", tmp_path, timeout=1e-4)
    assert not (tmp_path / "b.out").exists()


@pytest.mark.skipif(shutil.which("gcc") is None, reason="needs gcc")
def test_main_falling_off_is_found_and_assumed_when_gcc_is_slow(tmp_path):
    """``main`` running off its end is found; one gcc does not judge in time is taken to, so
    its exit status is not compared."""
    (tmp_path / "ok.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    (tmp_path / "off.c").write_text("int main(int c) { if (c) return 1; }\n", encoding="utf-8")
    flags = (["-std=c89"], [])
    assert SCORE.main_falls_off(tmp_path / "off.c", flags, tmp_path)
    assert not SCORE.main_falls_off(tmp_path / "ok.c", flags, tmp_path)
    assert SCORE.main_falls_off(tmp_path / "ok.c", flags, tmp_path, timeout=1e-4)
