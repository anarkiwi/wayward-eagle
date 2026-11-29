"""The type of a counted loop's byte counter whose head test would wrap: ``int8_t`` when it
holds the counter's values and the value past them and nothing takes the counter out of the
loop, else a ``uint8_t`` leaving at ``v != end``, ``int`` only when neither gives a head."""

import pytest
from pycparser import c_ast, c_parser

from conftest import HEAD, behaves, deep, strict
from wayward_eagle.c import front, ints, reduce_unit, refine
from wayward_eagle.c.printer import text as render_text

DOWN = "for (;;) { BODY if (v == 0) break; v = v - 1; }"
U8 = [ints.Int(8, False)] * len(ints.MODELS)


def body(text):
    """The reduced C of function ``f`` in ``text`` (from ``f``'s definition on)."""
    return " ".join(text[text.index("\nvoid f(") :].split())


def counting(start, body_text):
    """``f`` counting byte ``v`` down from ``start`` to 0 around ``body_text``."""
    return f"void f(void) {{ uint8_t v = {start}; {DOWN.replace('BODY', body_text)} }}"


def down(start):
    """The :class:`~wayward_eagle.c.refine.Count` of ``v`` from ``start`` down to 0."""
    one = c_ast.Constant("int", "1")
    step = c_ast.Assignment("=", c_ast.ID("v"), c_ast.BinaryOp("-", c_ast.ID("v"), one))
    stop = c_ast.BinaryOp("==", c_ast.ID("v"), c_ast.Constant("int", "0"))
    return refine.Count("v", ints.constant(start), step, stop)


def test_a_counter_reaching_minus_one_is_a_signed_byte(tmp_path):
    """Counted down to 0 and read only in the body's arithmetic, ``v`` is an ``int8_t``
    leaving at -1."""
    got = body(behaves(tmp_path, counting(2, "x(); q = q + v;")))
    assert "for (int8_t v = 2; v >= 0; v = v - 1) { x(); q = q + v; }" in got


@pytest.mark.parametrize("start", [1, 2, 0x7F])
def test_narrowed_in_each_model(start):
    """:func:`~wayward_eagle.c.refine.narrowed` gives ``v >= 0`` over ``int8_t`` in both
    ``int`` models: true at each value counted, false at -1."""
    count = down(start)
    seq, end = count.sequence(U8[0], ints.MODELS[0])
    assert end == 0xFF and seq == list(range(start, -1, -1))
    cond, t = refine.narrowed(count, (seq, end), U8, count.head(seq, end, U8), False)
    assert t is refine.INT8
    signed = [refine.SBYTE] * len(ints.MODELS)
    assert [count.values(cond, x, signed) for x in seq + [-1]] == [1] * len(seq) + [0]
    assert count.stepped(0, refine.SBYTE, ints.MODELS[0], True) == -1


def test_a_counter_beyond_a_signed_byte_stays_unsigned(tmp_path):
    """From 200, ``v`` holds values no ``int8_t`` does: a ``uint8_t`` leaving at 0xFF."""
    got = body(behaves(tmp_path, counting(200, "q = q + v;")))
    assert "for (uint8_t v = 200; v != 0xFF; v = v - 1) { q = q + v; }" in got
    count = down(200)
    seq, end = count.sequence(U8[0], ints.MODELS[0])
    cond, t = refine.narrowed(count, (seq, end), U8, count.head(seq, end, U8), False)
    assert t is None and render_text(cond) == "v != 0xFF"


@pytest.mark.parametrize(
    "src,shown",
    [
        ("w(v);", True),
        ("q = q + arr[v];", True),
        ("w(k + v);", True),
        ("q = q + v; w(k);", False),
    ],
)
def test_exposed_counters(src, shown):
    """A counter read by a call's argument or an array subscript is exposed."""
    unit = c_parser.CParser().parse(f"int arr[4], q, k, v; void w(int); void g(void) {{ {src} }}")
    assert refine.exposed({"v"}, unit.ext[-1].body.block_items) is shown


@pytest.mark.parametrize(
    "decl,stmt",
    [("", "w(v);"), ("uint8_t arr[4];\n", "q = q + arr[v];")],
)
def test_a_counter_passed_out_stays_unsigned(tmp_path, decl, stmt):
    """A counter passed to a call or indexing an array stays a ``uint8_t``, leaving at
    0xFF."""
    got = body(behaves(tmp_path, decl + counting(2, stmt)))
    assert f"for (uint8_t v = 2; v != 0xFF; v = v - 1) {{ {stmt} }}" in got


def test_a_counter_a_piece_takes_stays_unsigned(tmp_path):
    """A counter that a piece cut from the loop's body takes as a parameter stays a
    ``uint8_t``, in the loop and the piece."""
    arm = "if (c0) { " + deep(5, "q = q + v; x();") + " } else { " + deep(5, "k = k + v; y();")
    got = behaves(tmp_path, counting(2, arm + " }"))
    assert "static void f_x1(uint8_t v)" in got
    assert "for (uint8_t v = 2; v != 0xFF; v = v - 1)" in got
    assert "int8_t" not in got[got.index("static void f_x1") :].replace("uint8_t", "")


def test_a_parameter_keeps_its_type(tmp_path):
    """A parameter counted down keeps its declared type and the head of that type."""
    src = "void f(uint8_t v) { v = 2; " + DOWN.replace("BODY", "x();") + " }"
    got = body(behaves(tmp_path, src, "f(7)"))
    assert "void f(uint8_t v) { for (v = 2; v < 3; v = v - 1) { x(); } }" in got


def test_a_counter_no_byte_heads_is_an_int(tmp_path):
    """Stepped by 2 from 0 to 0xFE, ``v`` would wrap to 0: no ``int8_t`` holds its values
    and no ``uint8_t`` test tells its last, so it is an ``int``."""
    got = body(
        behaves(
            tmp_path,
            "void f(void) { uint8_t v = 0; for (;;) { q = q + v; if (v == 0xFE) break;"
            " v = v + 2; } }",
        )
    )
    assert "for (int v = 0; v <= 0xFE; v = v + 2) { q = q + v; }" in got


def test_lockstep_counter_reaching_minus_one_is_a_signed_byte(tmp_path):
    """A folded loop's counter read only in arithmetic is an ``int8_t``; passed out through
    another counter's fold, it stays a ``uint8_t``."""
    loop = "for (;;) { STMT k = k + u; if (v == 0) break; v = v - 0x31; u = u - 1; }"
    src = "void f(void) {{ uint8_t v = 0x62, u = 2; {} }}"
    got = body(behaves(tmp_path, src.format(loop.replace("STMT", "q = q + v;"))))
    assert "for (int8_t u = 2; u >= 0; u = u - 1) { q = q + 0x31 * u; k = k + u; }" in got
    got = body(behaves(tmp_path, src.format(loop.replace("STMT", "w(v);"))))
    assert "for (uint8_t u = 2; u != 0xFF; u = u - 1) { w(0x31 * u); k = k + u; }" in got


def test_a_signed_byte_counter_compiles_strictly(tmp_path):
    """The file with an ``int8_t`` counter compiles under ``-Werror``."""
    path = tmp_path / "t.c"
    path.write_text(HEAD + counting(2, "q = q + v;") + "\n", encoding="utf-8")
    text = reduce_unit(front.load(path))
    assert "for (int8_t v = 2; v >= 0;" in " ".join(text.split())
    assert strict(tmp_path / "r.c", text) == ""
