"""Forward gotos sunk into the paths falling to their label (:mod:`wayward_eagle.c.sink`)."""

from conftest import behaves, deep
from wayward_eagle.c import sink, stmt


def test_a_goto_past_one_statement_guards_it(cc):
    """A ``goto`` past the statement before its label: that statement on the path the test
    does not take, the label gone."""
    got = sink.sunk(cc.items("if (p) { x(); } else { y(); if (q) goto L1; } z(); L1:; w(1);"))
    assert cc.same(got, "if (p) { x(); z(); } else { y(); if (!q) { z(); } } w(1);")


def test_a_goto_in_a_case_breaks_and_the_breaks_take_the_tail(cc):
    """A ``goto`` in a case past what follows the ``switch`` breaks; the other cases' breaks
    and the last case's end run that first."""
    got = sink.sunk(
        cc.items(
            "switch (p) { case 0: break; case 1: v1 = 1; goto L2; default: v1 = 2; }"
            " z(); L2:; w(v1);"
        )
    )
    want = "switch (p) { case 0: z(); break; case 1: v1 = 1; break; default: v1 = 2; z(); } w(v1);"
    assert cc.same(got, want)


def test_a_goto_left_in_place(cc):
    """A label also reached from after it, a ``goto`` out of a loop, and a rewrite that
    would cost more stay as they are."""
    back = cc.items("L1:; x(); if (p) goto L1;")
    loop = cc.items("while (p) { if (q) goto L1; x(); } y(); L1:; z();")
    dear = cc.items("if (p) goto L1; if (q) { if (k) { x(); } } L1:; z();")
    for items in (back, loop, dear):
        assert cc.same(sink.sunk(items), cc.text(items))


def test_a_tail_of_code_stays_in_one_place(cc):
    """A tail with a statement of code sinks onto the one path falling to its label, but a
    ``goto`` whose tail of code would go on two paths stays; a call of variables goes on
    both."""
    once = sink.sunk(cc.items("if (q) goto L1; v1 = p + 1; L1:; w(v1);"))
    assert cc.same(once, "if (!q) { v1 = p + 1; } w(v1);")
    twice = cc.items("if (p) { x(); } else { if (q) goto L1; y(); } v1 = p + 1; L1:; w(v1);")
    assert cc.same(sink.sunk(twice), cc.text(twice))
    arms = cc.items(
        "switch (p) { case 0: break; case 1: goto L2; default: v1 = 2; } v1 = q + 1; L2:; w(v1);"
    )
    assert cc.same(sink.sunk(arms), cc.text(arms))
    calls = sink.sunk(cc.items("if (p) { x(); } else { if (q) goto L1; y(); } w(v1); L1:; z();"))
    assert cc.same(calls, "if (p) { x(); w(v1); } else { if (!q) { y(); w(v1); } } z();")


def test_sites_hold_no_code(cc):
    """Jumps, returns of a variable or constant and calls of variables and constants (their
    value possibly assigned) hold no code; other statements and a ``goto`` do."""
    sites = cc.items("for (;;) { break; } v1 = g(); w(v1); w(2); return;")
    assert all(map(stmt.is_site, [sites[0].stmt.block_items[0], *sites[1:]]))
    code = cc.items("v1 = p + 1; w(v1 + 1); L1:; goto L1;")
    assert not any(map(stmt.is_site, code))


def test_a_label_after_a_goto_keeps_what_follows_it(cc, tmp_path):
    """Statements after an unconditional ``goto`` that hold a label another ``goto`` takes
    are reached: the ``goto`` before them is not sunk past them, every label a ``goto``
    names stays, and the function does what it did."""
    src = (
        "if (p) { for (;;) { if (q) goto L3; w(4); if (g()) break; } } w(1); goto L5;"
        " L3:; x(); if (q == 2) goto L5; w(3); L5:; y();"
    )
    got = sink.sunk(cc.items(src))
    assert set(stmt.gotos(got)) <= stmt.labels(got)
    behaves(tmp_path, "void f(void) { " + src + " }")


def test_an_arm_falling_off_its_end_leaves_the_switch_and_takes_the_tail(cc, tmp_path):
    """An arm falling off its end (no ``break``: one an extraction left) leaves the
    ``switch`` as a ``break`` does, so the tail after the ``switch`` that a ``goto`` in
    another arm skips is on its path too: a tail of code for two such arms keeps the
    ``goto``, and a site goes on both."""
    src = "switch (p) { case 0: v1 = 1; break; case 1: v1 = 2; break; case 2: goto L9; }"
    for tail, kept in (("k = v1 + 1;", True), ("w(v1);", False)):
        items = cc.items(f"{src} {tail} L9:; w(k);")
        stmt.arms(items[0])[1][1].pop()
        got = sink.sunk(items)
        if kept:
            assert cc.text(got) == cc.text(items)
        else:
            body = {k: cc.text(b) for k, (_, b) in enumerate(stmt.arms(got[0]))}
            assert "w(v1)" in body[0] and "w(v1)" in body[1] and not stmt.labels(got)
    arm = deep(5, "w(c6); v1 = q + 1;")
    behaves(
        tmp_path,
        "void f(void) { int v1 = 0; switch (p) { case 0: v1 = 1; break;"
        f" case 1: {arm} break; case 2: {arm} break; case 3: w(9); goto L9; }}"
        " k = v1 + k; L9:; w(k); }",
    )


def test_switch_tail_entered_by_goto(cc, tmp_path):
    """An arm and an outside jump both enter the tail of a switch with no fallthrough."""
    src = (
        "if (p) { switch (p) { default: goto L3; case 1: goto L4; }"
        " L3:; k = 9; L4:; w(k); return; } goto L3;"
    )
    got = sink.sunk(cc.items(src))
    assert set(stmt.gotos(got)) <= stmt.labels(got)
    behaves(tmp_path, "void f(void) { " + src + " }")
