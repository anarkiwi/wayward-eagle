"""Stores folded into a condition with the comma operator as statements."""

import pytest

from conftest import behaves, own
from wayward_eagle.c import split

GHOULS = (
    "uint8_t R0[0x80];\n"
    "void f(void) { uint8_t v1 = p; uint8_t v6 = R0[0x5D + v1];"
    " if (!(v6 == 0 || (R0[0x5D + v1] = v6 - 1, v6 == 1))) { trap(6); }"
    " w(R0[0x5D + v1]); }"
)


def test_ghouls_counter_test_splits(tmp_path):
    """A byte counter's test for zero, its decrement and its test for one: the decrement a
    statement under the first test, the trap under the second; run with the counter 0 to 3."""
    got = own(behaves(tmp_path, GHOULS, "R0[0x5D + (p & 3)] = q, f()"))
    assert got == (
        "void f(void) { uint8_t v1 = p; uint8_t v6 = R0[0x5D + v1]; if (v6 != 0) {"
        " R0[0x5D + v1] = v6 - 1; if (v6 != 1) { trap(6); } } w(R0[0x5D + v1]); }"
    )


@pytest.mark.parametrize(
    "cond, want",
    [
        ("c0 && (q = q + 1, c1)", "if (c0) { q = q + 1; if (c1) { w(1); } }"),
        ("!(c0 || (q = q + 1, c1))", "if (!c0) { q = q + 1; if (!c1) { w(1); } }"),
        ("c0 && !(x(), c1)", "if (c0) { x(); if (!c1) { w(1); } }"),
        ("!(c0 || !(x(), g()))", "if (!c0) { x(); if (g()) { w(1); } }"),
        ("p == 1 && (x(), y(), q < 2)", "if (p == 1) { x(); y(); if (q < 2) { w(1); } }"),
        (
            "g() && (x(), g()) && (y(), c2)",
            "if (g()) { x(); if (g()) { y(); if (c2) { w(1); } } }",
        ),
    ],
)
def test_forms_split(tmp_path, cond, want):
    """``&&`` and the negated ``||`` of a comma, with the comma's value negated or not, its
    steps several, or a chain of them, each evaluated once and in order."""
    got = own(behaves(tmp_path, f"void f(void) {{ if ({cond}) {{ w(1); }} }}"))
    assert got == f"void f(void) {{ {want} }}"


@pytest.mark.parametrize(
    "src",
    [
        "if (c0 && (x(), c1)) { w(1); } else { w(2); }",
        "if (c0 || (x(), c1)) { w(1); }",
        "if (!(c0 && (x(), c1))) { w(1); }",
        "if ((x(), c1) && c0) { w(1); }",
        "if (c0 && c1) { w(1); }",
        "if (!c0) { w(1); }",
    ],
)
def test_conditions_that_stay(cc, src):
    """An ``if`` with an ``else``, a comma under ``||`` or a negated ``&&``, one first, or
    none, stays."""
    items = cc.items(src)
    assert cc.text(split.split(items)) == cc.text(items)


def test_nested_ifs_split(cc):
    """An ``if`` in a loop and in another ``if`` arm splits."""
    items = cc.items("for (;;) { if (p) { if (c0 && (x(), c1)) { w(1); } } else { y(); } }")
    want = "for (;;) { if (p) { if (c0) { x(); if (c1) { w(1); } } } else { y(); } }"
    assert cc.same(split.split(items), want)
