"""Piece parameters computed inside the piece from the others it takes."""

import re

import pytest
from pycparser import c_ast, c_parser

from conftest import HEAD, behaves, deep, strict
from wayward_eagle.c import derive, front, reduce_unit
from wayward_eagle.c import reduce as r


def arms(expr, own=None):
    """Two arms nested deep enough that one is cut into a piece: the piece reading
    ``expr``, the arm the caller keeps ``own`` (``expr`` by default)."""
    return (
        "if (c0) { "
        + deep(5, f"q = q + {expr if own is None else own}; x();")
        + " } else { "
        + deep(5, f"k = k + {expr}; y();")
        + " }"
    )


def params(text):
    """The parameter names of every piece prototype in ``text``."""
    got = re.findall(r"static void \w+\(([^)]*)\);", text)
    return {p.split()[-1] for ps in got for p in ps.split(",")}


def test_arithmetic_of_a_parameter_is_computed_in_the_piece(tmp_path):
    """``v2 = 7 * a`` and ``v3 = 2 * a``, set once before any jump from parameter ``a``,
    are computed by the piece taking ``a`` rather than passed to it, in the order set, and
    the caller keeps what it reads itself."""
    head = "uint8_t v2 = 7 * a; uint8_t v3 = 2 * a; w(v2);"
    src = f"void f(uint8_t a) {{ {head} {arms('v2 + v3 + a')} }}"
    got = behaves(tmp_path, src, "f(p)")
    flat = " ".join(got.split())
    assert "static void f_x1(uint8_t a);" in flat
    assert "static void f_x1(uint8_t a) { uint8_t v2 = 7 * a; uint8_t v3 = 2 * a;" in flat
    assert "f_x1(a);" in flat
    assert "void f(uint8_t a) { uint8_t v2 = 7 * a; uint8_t v3 = 2 * a; w(v2);" in flat
    assert strict(tmp_path / "strict.c", got) == ""


def test_a_caller_drops_what_only_the_piece_read(tmp_path):
    """A derived variable the caller no longer reads is set in the piece alone."""
    src = f"void f(uint8_t a) {{ uint8_t v2 = 7 * a; w(a); {arms('v2 + a', 'a')} }}"
    got = behaves(tmp_path, src, "f(p)")
    caller = " ".join(got[got.index("\nvoid f(") :].split())
    assert "f_x1(a);" in caller and "v2" not in caller
    assert params(got) == {"a"}
    assert strict(tmp_path / "strict.c", got) == ""


@pytest.mark.parametrize(
    "head",
    [
        "uint8_t v2 = 7 * a; a = a + 1;",
        "uint8_t v2 = 7 * a; v2 = v2 + 1;",
        "uint8_t v2 = g() + a;",
        "uint8_t v2 = 7 * p;",
        "if (p) { goto L1; } L1:; uint8_t v2 = 7 * a;",
    ],
)
def test_parameters_that_stay(tmp_path, head):
    """A source stored, a variable stored twice, a call, a global, or a set after a jump
    target leaves the parameter passed."""
    src = f"void f(uint8_t a) {{ {head} w(v2); {arms('v2 + a')} }}"
    assert "v2" in params(behaves(tmp_path, src, "f(p)"))


def test_derivable_reads():
    """:func:`~wayward_eagle.c.derive.derivable` maps each once-set arithmetic of
    never-stored parameters to its expression, and stops at a label."""
    unit = c_parser.CParser().parse(
        "void f(int a, int b) { v = a * 3 + b; u = a; b = 1; t = a; L: s = a; }"
    )
    items = unit.ext[-1].body.block_items
    got = derive.derivable(items, ["a", "b"])
    assert set(got) == {"u", "t"}
    assert isinstance(got["u"], c_ast.ID)


def test_derived_keeps_the_function_cut():
    """The function cut keeps its parameters; a piece missing a source keeps its own."""
    a, b = c_ast.ID("a"), c_ast.ID("b")
    defs = {"v": c_ast.BinaryOp("*", a, c_ast.Constant("int", "7")), "u": c_ast.BinaryOp("+", a, b)}
    pieces = [
        r.Piece(
            "f_x1",
            ["a", "v", "u"],
            [c_ast.FuncCall(c_ast.ID("w"), c_ast.ExprList([c_ast.ID("u")]))],
        ),
        r.Piece(
            "f",
            ["a", "v"],
            [c_ast.FuncCall(c_ast.ID("f_x1"), c_ast.ExprList([a, c_ast.ID("v"), c_ast.ID("u")]))],
        ),
    ]
    got = {p.name: p for p in derive.derived(pieces, "f", defs)}
    assert got["f"].args == ["a", "v"]
    assert got["f_x1"].args == ["a", "u"]
    call = got["f"].items[0]
    assert [x.name for x in call.args.exprs] == ["a", "u"]


def test_reduce_unit_compiles(tmp_path):
    """The derived file compiles under ``-Werror``."""
    path = tmp_path / "t.c"
    src = f"void f(uint8_t a) {{ uint8_t v2 = 7 * a; {arms('v2')} }}"
    path.write_text(HEAD + src + "\n", encoding="utf-8")
    assert strict(tmp_path / "r.c", reduce_unit(front.load(path))) == ""
