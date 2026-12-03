"""Forward gotos structured away before reduction (:mod:`wayward_eagle.c.structure`)."""

import pytest

from conftest import LOCAL, behaves, own
from wayward_eagle.c import structure
from wayward_eagle.c.reduce import _named_type  # pylint: disable=protected-access

FLAG = _named_type(["int"])


def test_rest_two_paths_need_runs_where_a_flag_is_clear(cc, tmp_path):
    """Statements a goto skips that two paths fall to run where a flag the goto sets is
    clear; reduced, they are a function called on both paths instead, no flag, no goto or
    label left, and the function does what it did."""
    src = "if (p) { x(); } else { if (q) goto L1; y(); } z(); k = 1; L1:; w(k);"
    types = {v: FLAG for v in LOCAL}
    got, _ = structure.structured(cc.items(src), types, FLAG)
    text = cc.text(got)
    assert "goto" not in text and "L1:" not in text and "skip_L1" in types
    assert "if (!skip_L1)" in text
    reduced = own(behaves(tmp_path, "void f(void) { " + src + " }"))
    assert "goto" not in reduced and "skip_" not in reduced and "f_x1(" in reduced


def test_rest_one_path_needs_moves_into_it_without_a_flag(cc):
    """Statements a goto skips that one path alone falls to move onto it: no flag."""
    src = "if (p) { if (q) goto L1; y(); } else { goto L1; } z(); L1:; w(k);"
    types = {}
    got, _ = structure.structured(cc.items(src), types, FLAG)
    assert "goto" not in cc.text(got) and not types


@pytest.mark.parametrize(
    "body",
    [
        "int v1; for (v1 = 0; v1 < 3; v1++) { if (g()) goto L1; w(v1); } z(); L1:; w(9);",
        "int v1; for (v1 = 0; v1 < 3; v1++) { switch (g()) { case 1: goto L1;"
        " default: w(v1); } x(); } z(); L1:; w(9);",
        "int v1; for (v1 = 0; v1 < 2; v1++) { while (g()) { if (k == 3) goto L1; w(k); }"
        " y(); } z(); L1:; w(9);",
    ],
)
def test_a_goto_out_of_loops_and_switches_breaks_by_the_flag(tmp_path, body):
    """A goto inside loops or a ``switch`` sets the flag and breaks, each loop or
    ``switch`` holding it breaks again on the flag, and what follows runs where it is
    clear: no goto left, and the function does what it did."""
    assert "goto" not in own(behaves(tmp_path, "void f(void) { " + body + " }"))


def test_a_goto_backward_or_into_a_block_stays(cc):
    """A goto to a label before it, or into a block, keeps its label."""
    for src in (
        "L1:; w(k); k = k + 1; if (k < 3) goto L1;",
        "if (p) goto L1; if (q) { x(); L1:; y(); }",
    ):
        items = cc.items(src)
        assert cc.text(structure.structured(items, {}, FLAG)[0]) == cc.text(items), src
