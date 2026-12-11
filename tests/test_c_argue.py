"""Stores folded into the tail call after them."""

from conftest import behaves, own
from wayward_eagle.c import reduce as r, stmt
from wayward_eagle.c.argue import argued

SIGS = "void t1(int a, int b); void t2(long a);\n"


def folded(cc, body, void=True):
    """``(before, after)``: ``body`` of ``f`` (after :data:`SIGS`) as one line, then with
    :func:`argued` applied."""
    unit = cc.unit(SIGS + "void f(void) { int v1, v2; " + body + " }")
    types = {}
    body = stmt.block(unit.functions[-1].body)
    items = r._normal(body, types)  # pylint: disable=protected-access
    return cc.text(items), cc.text(argued(items, void, types, r.declarators(unit)))


def test_a_store_read_by_the_tail_call_after_it_is_its_argument(cc):
    """``v = e; t(.., v, ..); return;`` and a call ending the function pass ``e``; ``e`` may
    read ``v`` itself, the value it had; a fold may open none further."""
    assert folded(cc, "v1 = p + 1; t1(q, v1); return;")[1] == "{ t1(q, p + 1); return; }"
    assert folded(cc, "v1 = v1 + 1; t1(q, v1); return;")[1] == "{ t1(q, v1 + 1); return; }"
    assert folded(cc, "v2 = q; v1 = v2 + 1; t1(p, v1);")[1] == "{ v2 = q; t1(p, v2 + 1); }"
    assert folded(cc, "if (p) { v1 = q; t1(k, v1); return; } x();")[1] == (
        "{ if (p) { t1(k, q); return; } else { } x(); }"
    )


def test_a_store_stays_unless_the_call_is_a_tail_call_taking_it_alone(cc):
    """No fold when something runs after the call, the call reads the local elsewhere too,
    the parameter's type is another, or the value or another argument has an effect."""
    for body in (
        "v1 = p; t1(q, v1); x();",
        "v1 = p; t1(v1, v1); return;",
        "v1 = p; t1(q, v1 + 1); return;",
        "v1 = p; t2(v1); return;",
        "v1 = g(); t1(q, v1); return;",
        "v1 = p; t1(g(), v1); return;",
    ):
        before, after = folded(cc, body)
        assert before == after, body
    before, after = folded(cc, "v1 = p; t1(q, v1);", void=False)
    assert before == after


def test_folding_into_a_tail_call_keeps_what_runs(tmp_path):
    """A reduced function whose tail call takes a store's value does what it did."""
    src = (
        "static void s(int a, int b) { w(a); w(b); }\n"
        "void f(void) { int v1 = p; if (q) { v1 = v1 + 1; s(k, v1); return; } x(); }"
    )
    assert "s(k, p + 1); return;" in own(behaves(tmp_path, src))
