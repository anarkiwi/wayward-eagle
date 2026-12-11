"""A value stored on every path and returned, returned from each arm."""

from conftest import behaves
from wayward_eagle.c.returns import returned


def test_a_value_every_arm_stores_last_is_returned_from_each(cc):
    """``if (c) { A; v = e; } else { v = f; } return v;`` returns ``e`` and ``f`` where they
    are stored, nested arms too."""
    items = cc.items(
        "if (p) { x(); v1 = 1; } else if (q) { v1 = 2; } else { v1 = k; } return v1;", "int f(void)"
    )
    want = "if (p) { x(); return 1; } else if (q) { return 2; } else { return k; }"
    assert cc.text(returned(items)) == cc.text(cc.items(want, "int f(void)"))


def test_a_value_some_path_does_not_store_last_stays(cc):
    """An arm ending in anything but the store, a store to another variable, or a last
    statement other than ``return v;`` keeps the statements as they are."""
    for body in (
        "if (p) { v1 = 1; x(); } else { v1 = 2; } return v1;",
        "if (p) { v1 = 1; } else { v2 = 2; } return v1;",
        "if (p) { v1 = 1; } return v1;",
        "if (p) { v1 = 1; } else { v1 = 2; } return v1 + 1;",
        "return v1;",
    ):
        items = cc.items(body, "int f(void)")
        assert returned(items) == items, body


def test_returning_from_each_arm_keeps_what_runs(tmp_path):
    """A reduced function returning from each arm computes what it did."""
    src = (
        "static int s(void) { int v1; if (p) { x(); v1 = q + 1; } else { v1 = k; } return v1; }\n"
        "void f(void) { w(s()); }"
    )
    behaves(tmp_path, src)
