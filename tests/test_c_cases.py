"""Adjacent ``switch`` arms of one body ending in a jump merged into one arm."""

import re

import pytest
from pycparser import c_ast

from conftest import behaves
from wayward_eagle.c import cases


def body(text):
    """The reduced C of function ``f`` in ``text`` (from ``f``'s definition on), one line."""
    return " ".join(text[re.search(r"\n\w+ f\(", text).start() :].split())


def test_empty_breaking_arms_merge(tmp_path):
    """Two arms that only ``break`` become one arm with both labels, the ``default`` doing
    something else and the arms around them kept."""
    src = (
        "void f(void) { switch (p) { case 1: w(1); break; case 3: { break; } case 4: { break; }"
        " default: w(2); } w(9); }"
    )
    got = body(behaves(tmp_path, src))
    assert "case 3: case 4: { break; }" in got
    assert "case 1: { w(1); break; }" in got
    assert "default: { w(2); }" in got


def test_runs_merge_in_order(tmp_path):
    """Three returning arms of one body, then a different one, then the same body again: the
    run of three is one arm, labels in order, and the arm after the different one stays."""
    src = (
        "int f(void) { switch (q) { case 2: w(p); return 5; case 0: w(p); return 5;"
        " case 1: w(p); return 5; case 3: return 6; case 7: w(p); return 5; } return 1; }"
    )
    got = body(behaves(tmp_path, src, call="w(f())"))
    assert "case 2: case 0: case 1: { w(p); return 5; }" in got
    assert "case 3: { return 6; }" in got
    assert "case 7: { w(p); return 5; }" in got


def test_default_of_the_same_body_joins(tmp_path):
    """A ``default`` whose body is the arm before it joins that arm."""
    src = "void f(void) { switch (p) { case 1: w(1); break; default: w(1); break; } w(q); }"
    assert "case 1: default: { w(1); break; }" in body(behaves(tmp_path, src))


@pytest.mark.parametrize(
    "src",
    [
        "void f(void) { switch (p) { case 1: w(1); break; case 2: w(2); break; } }",
        "void f(void) { switch (p) { case 1: w(1); case 2: w(1); } w(q); }",
        "void f(void) { switch (p) { case 1: w(1); __attribute__((fallthrough));"
        " case 2: w(1); __attribute__((fallthrough)); case 3: w(3); } }",
        "void f(void) { switch (p) { case 1: w(1); break; case 2: w(2); break;"
        " case 3: w(1); break; } }",
    ],
)
def test_arms_that_stay(tmp_path, src):
    """Arms of different bodies, bodies falling into the next arm (so the first runs twice),
    and the same body in arms that are not adjacent keep their own labels."""
    got = body(behaves(tmp_path, src))
    assert "case 1: {" in got and "case 2: {" in got


def test_nested_switches_merge(cc):
    """A ``switch`` inside a loop and another ``switch``'s arm merges too."""
    items = cc.items(
        "for (;;) { switch (p) { case 0: switch (q) { case 1: continue; case 2: continue; }"
        " break; default: return; } }"
    )
    got = cc.text(cases.cased(items))
    assert "case 1: case 2: { continue; }" in got
    assert "case 0: {" in got and "default: { return; }" in got


def test_other_statements_pass(cc):
    """Statements other than ``switch`` are left as they are."""
    items = cc.items("w(1); if (p) { x(); }")
    assert cc.same(cases.cased(items), "w(1); if (p) { x(); }")
    assert cases.merged(items[0]) is items[0]


def test_unmerged_switch_is_itself(cc):
    """A ``switch`` with nothing to merge is the same node."""
    (st,) = cc.items("switch (p) { case 1: w(1); break; case 2: w(2); break; }")
    assert cases.merged(st) is st


def test_an_arm_ending_in_the_next_falls_into_it(tmp_path):
    """An arm whose last statements are the whole body of the next arm keeps its own
    statements and falls into that arm, which runs as each did."""
    src = (
        "void f(void) { switch (p) { case 1: w(1); w(q); break; case 3: w(q); break;"
        " default: w(2); } w(9); }"
    )
    got = body(behaves(tmp_path, src))
    assert "case 1: { w(1); __attribute__((fallthrough)); }" in got
    assert "case 3: { w(q); break; }" in got
    assert got.count("w(q)") == 1


@pytest.mark.parametrize(
    "src",
    [
        "void f(void) { switch (p) { case 1: w(1); w(q); break; case 2: w(2); break;"
        " case 3: w(q); break; } }",
        "void f(void) { switch (p) { case 1: w(1); w(q); break; case 3: w(3); w(q); break; } }",
        "void f(void) { switch (p) { case 1: w(1); w(q); break; case 3: w(q); w(9); } w(9); }",
    ],
)
def test_arms_that_do_not_fall(tmp_path, src):
    """An arm ending in another arm's body that does not follow it, in only part of the next
    arm's body, or in a body falling off its end keeps its statements."""
    got = body(behaves(tmp_path, src))
    assert "fallthrough" not in got and got.count("w(q)") == 2


def test_fall_keeps_a_body_holding_a_label():
    """A next arm holding a label is never the end of the arm before it."""
    after = [c_ast.Label("L", c_ast.EmptyStatement()), c_ast.Break()]
    items = [c_ast.FuncCall(c_ast.ID("w"), None), *after]
    assert cases.fall(items, after) is items
