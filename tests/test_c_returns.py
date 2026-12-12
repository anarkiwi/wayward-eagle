"""A value stored on every path and returned, returned from each arm."""

from conftest import LOCALS, behaves
from wayward_eagle.c import reduce as r
from wayward_eagle.c import stmt
from wayward_eagle.c.returns import returned


def typed(cc, body, locals_=LOCALS):
    """The statements of ``int f(void)`` with ``locals_`` and ``body``, its locals' types and
    the type tree it returns."""
    fd = cc.fn(locals_ + body, "int f(void)")
    types = {}
    items = r._normal(stmt.block(fd.body), types)  # pylint: disable=protected-access
    return items, types, fd.decl.type.type


def test_a_value_every_arm_stores_last_is_returned_from_each(cc):
    """``if (c) { A; v = e; } else { v = f; } return v;`` returns ``e`` and ``f`` where they
    are stored, nested arms too."""
    items, types, ret = typed(
        cc, "if (p) { x(); v1 = 1; } else if (q) { v1 = 2; } else { v1 = k; } return v1;"
    )
    want = "if (p) { x(); return 1; } else if (q) { return 2; } else { return k; }"
    assert cc.text(returned(items, types, ret)) == cc.text(cc.items(want, "int f(void)"))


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
        items, types, ret = typed(cc, body)
        assert returned(items, types, ret) == items, body


def test_a_store_to_a_global_or_a_volatile_local_stays(cc):
    """A store to a file-scope variable, which outlives the function, or to a ``volatile``
    local is not dropped for a return of its value."""
    for body, locals_ in (
        ("if (p) { k = 1; } else { k = 2; } return k;", LOCALS),
        ("k = q; return k;", LOCALS),
        ("if (p) { v1 = 1; } else { v1 = 2; } return v1;", "volatile int v1;"),
    ):
        items, types, ret = typed(cc, body, locals_)
        assert returned(items, types, ret) == items, body


def test_a_narrower_local_is_returned_converted_to_its_type(cc):
    """A value stored to a local of a type other than the function's is returned cast to
    the local's type, a literal it holds bare."""
    items, types, ret = typed(
        cc, "if (p) { v1 = q + 300; } else { v1 = 1; } return v1;", "uint8_t v1;"
    )
    want = "if (p) { return (uint8_t) (q + 300); } else { return 1; }"
    assert cc.text(returned(items, types, ret)) == cc.text(cc.items(want, "int f(void)"))


def test_returning_from_each_arm_keeps_what_runs(tmp_path):
    """A reduced function returning from each arm computes what it did."""
    src = (
        "static int s(void) { int v1; if (p) { x(); v1 = q + 1; } else { v1 = k; } return v1; }\n"
        "void f(void) { w(s()); }"
    )
    behaves(tmp_path, src)


def test_a_global_stored_then_returned_keeps_its_store(tmp_path):
    """A file-scope variable stored and then returned keeps the value stored after the
    function returns."""
    for src in (
        "int f(void) { k = q + 1; return k; }",
        "int f(void) { if (p) { k = q; } else { k = 3; } return k; }",
    ):
        got = behaves(tmp_path, src, "w(f())")
        assert "k =" in got, src


def test_a_narrower_local_returned_from_each_arm_keeps_its_conversion(tmp_path):
    """A value stored to a narrower local and then returned is returned as the local holds
    it."""
    src = "int f(void) { uint8_t v; if (p) { v = q + 254; } else { v = k + 1; } return v; }"
    behaves(tmp_path, src, "w(f())")
