"""Arithmetic right shifts of a byte under a test of its sign as ``asr8``."""

import re

import pytest
from pycparser import c_ast

from conftest import HEAD, behaves, run, strict
from wayward_eagle.c import (
    HELPERS,
    front,
    helpers,
    is_helper,
    prototypes,
    reduce_function,
    reduce_unit,
    render,
    shifts,
    unique_helpers,
)

U8 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["uint8_t"]))
U16 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["uint16_t"]))
NEG = "(v1 >> 3) ^ 0xE0"


def body(text):
    """The reduced C of function ``f`` in ``text`` (from ``f``'s definition on)."""
    return " ".join(text[text.index("\nvoid f(") :].split())


def src(test, neg=NEG, pos="v1 >> 3", decl="uint8_t"):
    """A function setting ``q`` from byte ``v1`` under ``test``, ``neg`` its negative arm's."""
    return (
        f"void f(void) {{ {decl} v1 = p * 0x47 + q * 0x29 + k * 0x11;"
        f" if ({test}) {{ w(1); q = {neg}; }} else {{ w(2); q = {pos}; }} }}"
    )


@pytest.mark.parametrize(
    "test",
    ["(int8_t)v1 < 0", "(int8_t)v1 <= -1", "v1 & 0x80", "v1 >= 0x80", "v1 > 0x7F"],
)
def test_sign_tests_give_asr8(tmp_path, test):
    """Each test true exactly when the byte is negative, its arms then both ``asr8``."""
    got = body(behaves(tmp_path, src(test)))
    assert got.count("asr8(v1, 3)") == 2


@pytest.mark.parametrize("n", range(1, 8))
@pytest.mark.parametrize("op", ["^", "|"])
def test_each_shift_behaves(tmp_path, n, op):
    """Every shift count, its top bits set by ``^`` or ``|``, under a test of a clear top
    bit (the negative arm the ``else``)."""
    m = (0xFF << (8 - n)) & 0xFF
    text = src("(int8_t)v1 > -1", f"v1 >> {n}", f"(v1 >> {n}) {op} 0x{m:X}")
    assert body(behaves(tmp_path, text)).count(f"asr8(v1, {n})") == 2


@pytest.mark.parametrize(
    "text",
    [
        src("(int8_t)v1 < 0", "(v1 >> 3) ^ 0xF0"),
        src("(int8_t)v1 < 1"),
        src("(int8_t)v1 < p"),
        src("(int8_t)v1 < 0", "(v1 >> 3) ^ 0xE0, v1 = 1"),
        src("(int8_t)v1 < 0", "*&v1 >> 3 ^ 0xE0"),
        src("(int8_t)v1 < 0", "(v1 >> 0) ^ 0"),
        src("(int8_t)v1 < 0", "(v1 >> p) ^ 0xE0"),
        src("(int8_t)v1 < 0", "v1 >> 3", "(v1 >> 3) ^ 0xE0"),
    ],
)
def test_shifts_that_stay(tmp_path, text):
    """No ``asr8`` when the mask is not the shift's top bits, the test is no sign test, the
    byte is stored or addressed, the count is not 1 to 7, or the masked shift is in the
    arm where the byte is not negative."""
    assert "asr8" not in body(behaves(tmp_path, text))


def test_wider_variables_stay(cc):
    """A ``uint16_t`` under a test of its low byte's sign stays."""
    items = cc.items("if ((int8_t)v1 < 0) { q = (v1 >> 3) ^ 0xE0; }")
    assert cc.same(
        shifts.shifted(items, {"v1": U16}), "if ((int8_t)v1 < 0) { q = (v1 >> 3) ^ 0xE0; }"
    )


def test_nested_arms_rewrite(cc):
    """A sign test nested in a loop and in another ``if`` arm rewrites."""
    items = cc.items("for (;;) { if (p) { if ((int8_t)v1 < 0) { q = (v1 >> 1) | 0x80; } } }")
    want = "{ for (;;) { if (p) { if ((int8_t)v1 < 0) { q = asr8(v1, 1); } else { } } else { } } }"
    assert cc.text(shifts.shifted(items, {"v1": U8})) == want


def test_helper_is_an_arithmetic_shift(tmp_path):
    """``asr8(x, n)`` is ``x`` shifted right ``n`` with its sign bit copied in, every byte
    and count from 0 to 7."""
    prog = (
        HEAD
        + HELPERS["asr8"]
        + "#include <stdio.h>\nint main(void) { for (int x = 0; x < 256; x++)"
        " for (int n = 0; n < 8; n++) { int s = x >= 0x80 ? x - 0x100 : x;"
        ' if (asr8(x, n) != (uint8_t)(s >> n)) printf("%d %d\\n", x, n); } return 0; }\n'
    )
    assert run(tmp_path / "asr8.c", prog) == ""


def test_helpers_named_in_calls(cc):
    """:func:`helpers` names the helpers a function's statements call."""
    items = cc.items("if ((int8_t)v1 < 0) { q = (v1 >> 1) | 0x80; } w(p);")
    assert helpers(shifts.shifted(items, {"v1": U8})) == ["asr8"]
    assert not helpers(items)


#: The definition of ``asr8`` in C text.
DEFINED = re.compile(r"\buint8_t\s+asr8\s*\(\s*uint8_t")


def _sign_fn(name):
    """:func:`src` under the sign test ``(int8_t)v1 < 0`` as function ``name``."""
    return src("(int8_t)v1 < 0").replace("void f(", f"void {name}(", 1)


def _two(tmp_path):
    """The unit of two functions, ``s1`` and ``s2``, each :func:`_sign_fn`'s."""
    path = tmp_path / "two.c"
    path.write_text(HEAD + _sign_fn("s1") + "\n" + _sign_fn("s2") + "\n", encoding="utf-8")
    return front.load(path)


def test_reduce_function_defines_its_helpers(cc, tmp_path):
    """The functions :func:`reduce_function` gives compile alone, ``asr8`` defined once and
    before its callers, given no prototype."""
    got = reduce_function(cc.unit(_sign_fn("f")).functions[-1], {"trap"})
    assert is_helper(got[0]) and got[0].decl.name == "asr8"
    assert not any(is_helper(f) for f in got[1:])
    assert all(d.name != "asr8" for d in prototypes(got))
    text = render(prototypes(got) + got)
    assert len(DEFINED.findall(text)) == 1
    assert "asr8(v1, 3)" in text
    assert strict(tmp_path / "alone.c", HEAD + text) == ""


def test_joined_reductions_define_helpers_once(tmp_path):
    """The functions of several :func:`reduce_function` calls over one unit, joined with
    :func:`unique_helpers`, define ``asr8`` once and compile."""
    unit = _two(tmp_path)
    nodes = []
    for f in unit.functions:
        got = reduce_function(f, {"trap"}, taken={g.decl.name for g in unit.functions})
        assert any(is_helper(g) for g in got)
        nodes += [*prototypes(got), *got]
    assert len(DEFINED.findall(render(nodes))) == 2
    text = render(unique_helpers(nodes))
    assert len(DEFINED.findall(text)) == 1
    assert strict(tmp_path / "joined.c", HEAD + text) == ""


def test_reduce_unit_defines_helpers_once(tmp_path):
    """:func:`reduce_unit` over a unit two functions of which call ``asr8`` defines it once,
    the file compiling alone."""
    text = reduce_unit(_two(tmp_path))
    assert text.count("asr8(v1, 3)") == 4
    assert len(DEFINED.findall(text)) == 1
    assert strict(tmp_path / "out.c", text) == ""


def test_unique_helpers_keeps_the_rest():
    """:func:`unique_helpers` drops only repeated helper definitions."""
    a, b = shifts.definition("asr8"), shifts.definition("asr8")
    decl = c_ast.Decl("v", [], [], [], [], U8, None, None)
    assert unique_helpers([a, decl, b, decl]) == [a, decl, decl]
    assert a is not b and not is_helper(decl)
