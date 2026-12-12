"""Accesses to volatile objects survive reduction: none dropped, added, merged or moved."""

import pytest
from pycparser import c_ast

from conftest import HEAD, steady
from wayward_eagle.c import argue, front, stmt, volatiles
from wayward_eagle.c import reduce as r


def code(text):
    """The functions of :func:`steady`'s reduced program ``text``, up to its driver."""
    return text[len(HEAD) : text.index("#include")]


@pytest.mark.parametrize(
    "src, call",
    [
        ("int f(int a) { volatile int v; v = a; return v + 1; }", "w(f(p))"),
        ("int f(void) { volatile int v = -9; return v; }", "w(f())"),
        ("void f(void) { volatile int v; v = p; x(); }", "f()"),
        ("void f(void) { volatile int v; v = p; if (q) w(v); else y(); }", "f()"),
        ("typedef volatile int vint;\nvoid f(void) { vint v; v = p; x(); }", "f()"),
    ],
)
def test_a_volatile_local_is_neither_folded_propagated_nor_dropped(tmp_path, src, call):
    """A store to a volatile local (through a typedef too) and each read of it stay, though
    it is read once, holds a constant or is never read."""
    steady(tmp_path, src, call)


def test_a_volatile_local_is_not_passed_to_a_piece(tmp_path):
    """A block reading and setting a volatile local live around it is not extracted, which
    would read it to pass it and store what the piece returns."""
    inner = "if (c2) { if (c3) { v = v + 1; w(v); } else { while (q--) { if (c4) v++; } } }"
    src = (
        "void f(void) { volatile int v = 0; if (c0) { if (c1) { "
        + inner
        + " else { if (c5) { for (int i = 0; i < 3; i++) { if (i == p) v = 3; } } } }"
        " else { if (c6) { w(v); } else { w(4); } } } w(v); }"
    )
    assert "f_x" not in code(steady(tmp_path, src))


def test_a_volatile_parameter_is_not_passed_to_a_section(tmp_path):
    """A function whose volatile parameter a section after a label would take stays one."""
    src = (
        "void f(volatile int a) { if (c0) { if (c1) { if (c2) { w(a); } } } L1:;"
        " if (c3) { if (c4) { if (c5) { w(2); } } } w(a); }"
    )
    got = code(steady(tmp_path, src, "f(p)"))
    assert "f_1" not in got and "f_L1" not in got


def test_a_volatile_local_is_not_passed_to_a_tail(tmp_path):
    """The statements from a label a volatile local is live into are no function taking it."""
    src = (
        "void f(void) { volatile int v = p; if (c0) goto L1; x(); v = 2; L1: w(v);"
        " if (c1) { if (c2) { y(); } } }"
    )
    assert "f_L1" not in code(steady(tmp_path, src))


@pytest.mark.parametrize(
    "src",
    [
        "volatile int ra, rb;\nvoid f(void) { volatile int *a = &ra, *b = &rb; int t, u;"
        " ra = p; rb = q; t = *a; u = *b; w(t); w(u); }",
        "struct S { volatile int f, g; } s;\nvoid f(void) { int t, u;"
        " s.f = p; s.g = q; t = s.f; u = s.g; w(t); w(u); }",
    ],
)
def test_volatile_reads_keep_their_order(tmp_path, src):
    """Reads through pointers to volatile, and of volatile members, are not folded past one
    another."""
    steady(tmp_path, src)


def test_a_common_statement_reading_a_volatile_stays_after_a_volatile_test(tmp_path):
    """A statement leading both arms of an ``if`` testing a volatile is not run before the
    test when it reads a volatile too."""
    src = "void f(void) { volatile int a = p, b = q; int t;"
    src += " if (a) { t = b; w(t); x(); } else { t = b; w(t); y(); } }"
    steady(tmp_path, src)


def test_a_volatile_read_in_a_condition_stays(tmp_path):
    """A loop condition's comma operand and an empty ``if``'s condition, each reading a
    volatile, are still evaluated."""
    src = "void f(void) { volatile int a = p; int n = 2; while (a, n) { n--; } if (a) {} }"
    steady(tmp_path, src)


@pytest.mark.parametrize(
    "src",
    [
        "void f(void) { volatile int v; v = 2; for (;;) { w(1); if (v == 0) break;"
        " v = v - 1; } }",
        "void f(void) { volatile int v; int n; n = 0; for (v = 0; v != 3; v++, n = n + 2)"
        " { w(n); } }",
    ],
)
def test_a_volatile_counter_is_not_rewritten(tmp_path, src):
    """A volatile loop counter is neither rotated nor folded into another counter, either
    of which reads it another number of times."""
    steady(tmp_path, src)


def test_a_store_into_a_tail_call_keeps_a_volatile_local(cc):
    """``v = e; t(v);`` of a volatile ``v`` is no fold into the call, though the parameter is
    volatile too."""
    unit = cc.unit("void t1(volatile int a); void f(void) { volatile int v; v = p; t1(v); }")
    types = {}
    items = r._normal(stmt.block(unit.functions[-1].body), types)  # pylint: disable=W0212
    got = argue.argued(items, True, types, r.declarators(unit))
    assert cc.text(got) == cc.text(items)


def test_same_type_respects_qualifiers():
    """A volatile type and a plain one are not the same type."""
    plain = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int"]))
    vol = c_ast.TypeDecl(None, ["volatile"], None, c_ast.IdentifierType(["int"]))
    assert argue.same_type(plain, plain)
    assert not argue.same_type(plain, vol) and not argue.same_type(vol, plain)


def test_volatile_names_and_kinds(tmp_path):
    """Typedefs and tags that hold ``volatile`` and the variables of such types."""
    path = tmp_path / "k.c"
    path.write_text(
        "typedef volatile int vint; typedef vint *pv; typedef int plain;\n"
        "struct S { volatile int f; }; struct T { struct S s; }; struct U { int f; };\n"
        "struct T t; struct U u; vint g; plain h;\n"
        "void f(pv a, int b) { volatile int c; int d; }\n"
        "void e(void) { int c; }\n",
        encoding="utf-8",
    )
    unit = front.load(path)
    assert volatiles.kinds(unit.ast) == {"vint", "pv", "struct S", "struct T"}
    f = unit.functions[0]
    names = volatiles.unit_names(unit, f)
    assert {"t", "g", "a", "c"} <= names
    assert not {"u", "h", "b", "d"} & names
    assert "c" not in volatiles.unit_names(unit, unit.functions[1])
    outer = r.declarators(unit)
    assert volatiles.declared(f, outer) == {"c"}
    assert volatiles.declared(f, outer, volatiles.kinds(unit.ast)) == {"a", "c", "g", "t"}
    with volatiles.scope({"d"}):
        assert volatiles.named("d") and volatiles.touches(c_ast.ID("d"))
    assert not volatiles.named("d")
    cast = c_ast.Cast(c_ast.Typename(None, [], None, f.decl.type.args.params[0].type), None)
    with volatiles.scope(volatiles.kinds(unit.ast)):
        assert volatiles.touches(c_ast.UnaryOp("*", cast))
    assert not volatiles.touches(None) and not volatiles.involves(None)
