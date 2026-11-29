"""Byte tests simplified under the test of the same byte that encloses them."""

import pytest
from pycparser import c_ast

from conftest import behaves
from wayward_eagle.c import ranges
from wayward_eagle.c.ints import MODELS, Int, value

U8 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["uint8_t"]))
I8 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int8_t"]))
U16 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["uint16_t"]))
VOLATILE = c_ast.TypeDecl(None, ["volatile"], None, c_ast.IdentifierType(["uint8_t"]))
INNER = "(uint8_t)(v1 - 0x10) <= 0xDF"


def body(text):
    """The reduced C of function ``f`` in ``text`` (from ``f``'s definition on), one line."""
    return " ".join(text[text.index("\nvoid f(") :].split())


def every(test, els="w(-v1);", decl="uint8_t"):
    """A function testing byte ``v1`` at each of its values under ``v1 > 0xF``."""
    return (
        f"void f(void) {{ for (int i = 0; i < 256; i++) {{ {decl} v1 = i + p;"
        f" if (v1 > 0xF) {{ if ({test}) {{ w(v1); }} }} else {{ {els} }} }} }}"
    )


def test_real_shape_narrows(tmp_path):
    """Under ``v20 > 0xF`` the byte ``(uint8_t)(v20 - 0x10) <= 0xDF`` is ``v20 <= 0xEF``,
    the ``else`` kept."""
    src = (
        "uint8_t R1[0x200];\nvoid f(void) { uint8_t v1 = p * 0x47 + q * 0x29 + k;"
        " uint8_t v20 = p * 0x53 + q * 0x3B + k * 0x11; if (v20 > 0xF) {"
        " if ((uint8_t)(v20 - 0x10) <= 0xDF) { R1[0x30 + v1] = v20 - 0x10; } }"
        " else { w(v20); } w(R1[0x30 + v1]); }"
    )
    got = body(behaves(tmp_path, src))
    assert "if (v20 > 0xF) { if (v20 <= 0xEF) { R1[0x30 + v1] = v20 - 0x10; } }" in got
    assert "else { w(v20); }" in got


def test_every_value_behaves(tmp_path):
    """Run over all 256 values of the byte, the narrowed test in either arm takes the same
    branches, the ``else``'s test narrowed under ``v1 <= 0xF``."""
    got = body(behaves(tmp_path, every(INNER, "if ((uint8_t)(v1 + 0x10) >= 0x18) w(-v1);")))
    assert "if (v1 <= 0xEF)" in got and "if (v1 >= 8)" in got


def test_signed_byte_behaves(tmp_path):
    """An ``int8_t`` under ``v1 < 0``: ``(uint8_t)v1 >= 0xF0`` is ``v1 >= -0x10``."""
    src = (
        "void f(void) { for (int i = 0; i < 256; i++) { int8_t v1 = i + p;"
        " if (v1 < 0) { if ((uint8_t)v1 >= 0xF0) { w(v1); } } } }"
    )
    assert "if (v1 >= -0x10)" in body(behaves(tmp_path, src))


BYTES = {"v1": U8, "v2": U8}
#: An outer test of ``v1`` around :data:`INNER`.
AROUND = f"if (v1 > 0xF) {{ if ({INNER}) w(2); }}"


def narrows(cc, src, want, types=None):
    """Whether the statements of C ``src`` with their byte tests narrowed, ``types``
    :data:`BYTES` by default, are those of C ``want``."""
    return cc.same(ranges.ranged(cc.items(src), BYTES if types is None else types), want)


@pytest.mark.parametrize(
    "src, want",
    [
        (
            "if (v1 > 0xF) { w(1); } else { if ((uint8_t)(v1 + 0x10) >= 0x18) w(2); }",
            "if (v1 > 0xF) { w(1); } else { if (v1 >= 8) w(2); }",
        ),
        (
            f"if (v1 <= 0xF) {{ w(1); return; }} if ({INNER}) w(2); w(3);",
            "if (v1 <= 0xF) { w(1); return; } if (v1 <= 0xEF) w(2); w(3);",
        ),
        (
            f"if (v1 > 0xF) {{ while (p) {{ if (q) {{ if ({INNER}) w(2); }} x(); }} }}",
            "if (v1 > 0xF) { while (p) { if (q) { if (v1 <= 0xEF) w(2); } x(); } }",
        ),
        (
            "if (v1 > 0) { if (v1 != 0 && v1 < 0x40) w(2); }",
            "if (v1 > 0) { if (v1 < 0x40) w(2); }",
        ),
        (
            "if (v1 != 0x7F) { if ((int8_t)v1 <= -1) w(2); }",
            "if (v1 != 0x7F) { if (v1 > 0x7F) w(2); }",
        ),
    ],
)
def test_arms_narrow(cc, src, want):
    """A test in the ``else`` narrows to the values failing the outer test; the statements
    after an ``if`` whose arm leaves, with no ``else``, are its other arm; a test inside a
    loop and an ``if`` of another variable narrows, the loop storing nothing to the byte; of
    the comparisons agreeing, the one with a literal of the test wins; one agreeing at every
    value of the byte beats one agreeing only where the outer test lets it in."""
    assert narrows(cc, src, want)


def _outer(inner):
    """``inner`` under ``v1 > 0xF``, a ``goto`` to its label after when it has one."""
    return f"if (v1 > 0xF) {{ {inner} }}" + (" if (p) goto L;" if "L:" in inner else "")


@pytest.mark.parametrize(
    "src, types",
    [
        (_outer("if (v1 & 1) w(2);"), None),
        (_outer("if (v1 <= 0xEF) w(2);"), None),
        (_outer("if (v1 < 0xF0) w(2);"), None),
        (_outer("if (v1 > 3) w(2);"), None),
        (_outer("if (v1 < 3) w(2);"), None),
        (_outer("if ((uint8_t)(v1 - 0x10) > 0xFF) w(2);"), None),
        (_outer(f"v1 = q; if ({INNER}) w(2);"), None),
        (_outer(f"if (p) v1 = q; if ({INNER}) w(2);"), None),
        (_outer(f"L: if ({INNER}) w(2);"), None),
        (_outer(f"while (p) {{ if ({INNER}) w(2); L: x(); }}"), None),
        (_outer(f"if ({INNER.replace('v1', 'v2')}) w(2);"), None),
        (_outer(f"if ({INNER} && g()) w(2);"), None),
        ("if (v1 < 0x10) { if (v1 - 1u > 0xFFFF) w(2); }", None),
        (f"w(*&v1); {AROUND}", None),
        (f"if (v1 > 0xF && v2) {{ if ({INNER}) w(2); }}", None),
        (f"if (v1 > g()) {{ if ({INNER}) w(2); }}", None),
        (f"if (v1 << 8 > 0) {{ if ({INNER}) w(2); }}", None),
        (AROUND, {"v1": U16}),
        (AROUND, {"v1": VOLATILE}),
        (AROUND, {}),
    ],
)
def test_tests_that_stay(cc, src, types):
    """No change for a test no comparison matches, one already as small, one holding for all
    or none of the values (left for dead branches to drop), a byte stored or a label reached
    first, a different byte, a test that calls, one the data models disagree on (``v1 - 1u``
    wraps to a 16-bit or a 32-bit ``unsigned``); under an addressed byte, an outer test
    reading another variable, calling or undefined in a data model; nor for a variable that
    is no byte, is ``volatile`` or is of no known type."""
    assert narrows(cc, src, src, types)


@pytest.mark.parametrize("t", [Int(8, False), Int(8, True)])
def test_simplest_agrees_in_both_models(cc, t):
    """:func:`~wayward_eagle.c.ranges.simplest` of a byte test gives a comparison taking each
    value of a range as the test does in both data models, or None where they differ."""
    xs = list(range(-128, 0)) if t.signed else list(range(0x10, 0x100))
    (st,) = cc.items(f"if ({INNER}) w(1);")
    got = ranges.simplest(st.cond, "v1", t, xs)
    assert isinstance(got, c_ast.BinaryOp) and got.left.name == "v1"
    for b in MODELS:
        for x in xs:
            env = {"v1": (x, t)}
            assert bool(value(got, env, b)[0]) == bool(value(st.cond, env, b)[0])
    (wide,) = cc.items("if (v1 - 1u > 0xFFFF) w(1);")
    assert ranges.simplest(wide.cond, "v1", t, range(0x10)) is None
