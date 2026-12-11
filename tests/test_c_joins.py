"""Forward gotos by their reaching condition, and labelled tails cut again: what goes, what
stays, and the reduced functions behaving as the originals."""

import pytest

from conftest import behaves, own
from wayward_eagle.c import finish, joins, retarget
from wayward_eagle.c.recut import measures, recut
from wayward_eagle.c import reduce as r

LOCALS = {"v1", "v2", "v3", "v4"}
SIG = "void f(uint8_t *R)"


def joined(cc, body):
    """``body`` with its labels joined (:func:`~wayward_eagle.c.joins.rejoined`), one line."""
    return cc.text(joins.rejoined(cc.items(body, SIG), LOCALS))


@pytest.mark.parametrize(
    "body, want",
    [
        (
            "if (v1 == 0) { v4 = v2; } else { if (v3) goto L1; v4 = v3; }"
            " R[0] = 0; R[1] = v4; L1:; x();",
            "if (v1 == 0) { v4 = v2; } else if (!v3) { v4 = v3; }"
            " if (v1 == 0 || !v3) { R[0] = 0; R[1] = v4; } x();",
        ),
        (
            "if (v4 != 0) { if (v4 == 0x3F) goto L4; if (v4 < 0x3F) goto L6; }"
            " v4 = R[0x4C]; L6:; w(v4); L4:; y();",
            "if (v4 == 0 || v4 != 0x3F) { if (v4 == 0 || v4 >= 0x3F) { v4 = R[0x4C]; }"
            " w(v4); } y();",
        ),
        # A loop left by gotos and one break to a tail ending in a jump: the tail at the
        # break, each goto a break, the goto after the loop joined.
        (
            "if (v1) { for (;;) { x(); if (v2) { v4 = 0; goto L5; } if (R[0]) break;"
            " if (R[1]) goto L5; y(); } w(v4); return; } else { v4 = 1; } L5:; w(v4);",
            "if (v1) { for (;;) { x(); if (v2) { v4 = 0; break; } if (R[0]) { w(v4); return; }"
            " if (R[1]) break; y(); } } else { v4 = 1; } w(v4);",
        ),
    ],
)
def test_gotos_go_by_their_reaching_condition(cc, body, want):
    """A label every goto to which ends a path through the ``if`` before it goes, the
    statements between guarded by the negated path condition; a loop left by ``break``."""
    assert joined(cc, body) == cc.text(cc.items(want, SIG))


@pytest.mark.parametrize(
    "body",
    [
        # The tested variable stored after its test.
        "if (v1) { v1 = 0; goto L; } y(); L:; z();",
        # A test reading memory a call after it may change.
        "if (R[0]) { x(); if (v2) goto L; } y(); L:; z();",
        # A test with an effect.
        "if (g()) goto L; y(); L:; z();",
        # Gotos to the label from two statements.
        "if (v1) goto L; x(); if (v2) goto L; y(); L:; z();",
        # A goto not last on its path.
        "if (v1) { if (v2) { goto L; } x(); } y(); L:; z();",
    ],
)
def test_gotos_whose_condition_does_not_hold_stay(cc, body):
    """A goto whose path condition could not be tested again after the ``if`` stays."""
    assert "goto" in joined(cc, body)


def test_held_paths(cc):
    """Paths through an ``if`` ending in the goto, each condition unchanged after it."""
    # pylint: disable=protected-access
    items = cc.items("if (v1) { if (v2) goto L; } else { goto L; } L:;")
    jn = joins._Joiner(LOCALS, set(), {"L": 2})
    assert len(jn._paths(joins._tailed(items[0], "L"), "L")) == 2
    held = cc.items("if (v1) { v1 = 0; goto L; } L:;")
    with pytest.raises(joins._Held):
        jn._paths(held[0], "L")


@pytest.mark.parametrize(
    "src",
    [
        "void f(void) { int a; if (c0) { a = p; } else { if (q) goto L1; a = k; }"
        " w(a); x(); L1:; y(); }",
        "void f(void) { int a = p, b = q; if (a) { if (b) goto L; x(); } else { goto L; }"
        " y(); L:; z(); }",
        "void f(void) { if (p) { if (q) { x(); goto L; } g(); } y(); L:; z(); }",
    ],
)
def test_joined_functions_behave(tmp_path, src):
    """Reduced functions whose labels join print what the originals do."""
    behaves(tmp_path, src)


def test_tails_cut_again(cc):
    """A function returning nothing with top-level labels is cut again where that leaves
    fewer gotos and a lower cognitive complexity; one with none stays."""
    # pylint: disable=protected-access
    fd = cc.fn(
        "if (p) { if (q) { x(); goto L4; } y(); goto L3; } if (k) goto L4; z(); return;"
        " L3:; if (c0) { y(); } else { z(); } L4:; if (c1) { x(); } else { w(p); }"
    )

    def again(f, names):
        return r._reduce(f, names, (frozenset(), None, None, False))

    got = recut([fd], again, None, set())
    assert len(got) > 1 and got[-1].decl.name == "f"
    assert measures(got, None) < measures([fd], None)
    plain = cc.fn("x(); y();")
    assert recut([plain], again, None, set()) == [plain]


@pytest.mark.parametrize(
    "body",
    [
        # Two breaks.
        "if (v1) { for (;;) { if (v2) goto L5; if (R[0]) break; if (R[1]) break; }"
        " return; } L5:; z();",
        # A goto inside a nested switch.
        "if (v1) { for (;;) { switch (v2) { case 1: goto L5; } if (R[0]) break; }"
        " return; } L5:; z();",
        # A tail falling off its end.
        "if (v1) { for (;;) { if (v2) goto L5; if (R[0]) break; } x(); } L5:; z();",
        # A loop with a condition.
        "if (v1) { while (v3) { if (v2) goto L5; if (R[0]) break; } return; } L5:; z();",
    ],
)
def test_loops_whose_exits_do_not_fit_stay(cc, body):
    """Loops the rewrite cannot leave by ``break`` alone keep their gotos."""
    assert "goto" in joined(cc, body)


@pytest.mark.parametrize(
    "src",
    [
        "void f(void) { int a = p; if (k) { for (;;) { x(); if (a) { a = 0; goto L5; }"
        " if (q) break; if (c0) goto L5; a = 1; } y(); return; } else { a = 1; } L5:; w(a); }",
    ],
)
def test_loops_left_by_break_alone_behave(tmp_path, src):
    """Reduced functions whose loops are left by ``break`` alone print what the originals
    do."""
    behaves(tmp_path, src)


def test_a_goto_past_a_copy_that_holds_takes_the_copy(cc, tmp_path):
    """A label right after ``x = y`` takes its gotos before the copy where ``x == y``
    already holds at each (a copy of one type to the other on every path, neither stored
    since, and for a global no call or store through memory between), so the goto goes;
    a call, a store to either (through memory too, for a local whose address is taken), a
    ``volatile`` global, a copy of another type, or one goto where it does not hold, keeps
    the label where it is."""
    src = (
        "void f(void) { int v1 = 0; if (p) { v1 = q + 1; k = v1; if (q) goto L1; w(1); }"
        " v1 = k; L1:; w(v1); }"
    )
    assert "goto" not in own(behaves(tmp_path, src))
    head = "volatile int vk; char c; int *pp;\n"
    unit = cc.unit(head + "void f(void) { int v1; v1 = 0; }")
    outer, types = r.declarators(unit), {"v1": unit.functions[-1].body.block_items[0].type}
    moved = retarget.retargeted(
        cc.items("if (q) { k = v1; goto L1; } v1 = k; L1:; w(v1);"), types, outer
    )
    assert cc.same(moved, "if (q) { k = v1; goto L1; } L1:; v1 = k; w(v1);")
    types["v2"] = types["v1"]
    pointed = "pp = &v1; if (q) { v2 = v1; k = 3; goto L1; } v1 = v2; L1:; w(v1);"
    moved = retarget.retargeted(cc.items(pointed, head + "void f(void)"), types, outer)
    want = cc.items(pointed.replace("v1 = v2; L1:;", "L1:; v1 = v2;"), head + "void f(void)")
    assert cc.text(moved) == cc.text(want)
    for kept in (
        "if (q) { k = v1; x(); goto L1; } v1 = k; L1:; w(v1);",
        "if (q) { k = v1; v1 = 2; goto L1; } v1 = k; L1:; w(v1);",
        "if (q) { k = v1; goto L1; } if (p) goto L1; v1 = k; L1:; w(v1);",
        "if (q) { vk = v1; goto L1; } v1 = vk; L1:; w(v1);",
        "if (q) { c = v1; goto L1; } v1 = c; L1:; w(v1);",
        "pp = &v1; if (q) { v2 = v1; *pp = 3; goto L1; } v1 = v2; L1:; w(v1);",
        "pp = &v1; if (q) { v2 = v1; pp[0] = 3; goto L1; } v1 = v2; L1:; w(v1);",
    ):
        items = cc.items(kept, head + "void f(void)")
        assert retarget.retargeted(items, types, outer) == items, kept


def test_temporaries_a_moved_goto_leaves_single_use_are_folded(cc):
    """Once the gotos to a label go, a copy they skipped and the store before them hold one
    value each, read once: both fold into their reads."""
    unit = cc.unit("void f(void) { int v1; v1 = 0; }")
    outer, types = r.declarators(unit), {"v1": unit.functions[-1].body.block_items[0].type}
    items = cc.items(
        "if (p) { v1 = q + 1; k = v1; if (q) goto L1; w(1); } v1 = k; L1:; w(v1); x();"
    )
    got = finish.finished(items, True, types, None, (None, outer))
    assert cc.same(got, "if (p) { k = q + 1; if (!q) { w(1); } } w(k); x();")
