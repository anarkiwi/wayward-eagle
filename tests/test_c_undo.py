"""A store undone straight after a join."""

import pytest
from pycparser import c_ast

from conftest import behaves, own, reduced
from wayward_eagle.c import undo
from wayward_eagle.c.reduce import declarators

U8 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["uint8_t"]))
I8 = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int8_t"]))
VU8 = c_ast.TypeDecl(None, ["volatile"], None, c_ast.IdentifierType(["uint8_t"]))
GLOBALS = "uint8_t R0[0x80]; int8_t S0[0x80]; volatile uint8_t V0[0x80]; uint16_t H; "
SIG = GLOBALS + "void f(void)"


ARRAY = "uint8_t R0[0x80];"
STEPS = (
    "uint8_t v1 = p; uint8_t v2 = q;"
    " if (c0) { w(0xD404 + v2 + (R0[9 + v1] & 0xFE)); R0[0x1B + v1] = R0[0x1B + v1] + 1; }"
    " R0[0x1B + v1] = R0[0x1B + v1] - 1; w(R0[0x1B + v1]);"
)
GHOULS = f"{ARRAY}\nvoid f(void) {{ {STEPS} }}"
FILL = "R0[0x1B + (p & 3)] = k, R0[9 + (p & 3)] = q * 0x55, f()"


def test_ghouls_step_undone(tmp_path):
    """A file-scope byte array's element stepped at the end of an arm and stepped back after
    the ``if``: the decrement the ``else``, run over both arms with the element 0 to 3."""
    got = own(behaves(tmp_path, GHOULS, FILL))
    assert got == (
        "void f(void) { uint8_t v1 = p; uint8_t v2 = q; if (c0) {"
        " w(0xD404 + v2 + (R0[9 + v1] & 0xFE)); } else { R0[0x1B + v1] = R0[0x1B + v1] - 1; }"
        " w(R0[0x1B + v1]); }"
    )


def test_unknown_array_stays(cc):
    """Without ``outer`` the array's type is unknown and the step stays."""
    got = reduced(cc, STEPS, f"{ARRAY} void f(void)")
    assert "R0[0x1B + v1] = R0[0x1B + v1] + 1;" in got


@pytest.mark.parametrize(
    "src, want",
    [
        (
            "uint8_t v1 = p; if (c0) { w(v1); v1 = v1 + 1; } v1 = v1 - 1; w(v1);",
            "uint8_t v1 = p; if (c0) { w(v1); } else { v1 = v1 - 1; } w(v1);",
        ),
        (
            "uint8_t v1 = p; if (c0) { w(v1); v1++; } else { w(3); } --v1; w(v1);",
            "uint8_t v1 = p; if (c0) { w(v1); } else { w(3); --v1; } w(v1);",
        ),
        (
            "if (c0) { w(1); } else { R0[p] -= 3; } R0[p] = 3 + R0[p]; w(R0[p]);",
            "if (c0) { w(1); R0[p] = 3 + R0[p]; } w(R0[p]);",
        ),
        (
            "if (c0) { R0[p]++; } R0[p]--; w(R0[p]);",
            "if (!c0) { R0[p]--; } w(R0[p]);",
        ),
        (
            "if (c0) { R0[p]++; } else { R0[p]++; } R0[p]--; w(R0[p]);",
            "w(R0[p]);",
        ),
        (
            "if (c0) { R0[q] += 2; R0[p] += 1; } R0[p] -= 1; R0[q] -= 2; w(R0[p] + R0[q]);",
            "if (!c0) { R0[p] -= 1; R0[q] -= 2; } w(R0[p] + R0[q]);",
        ),
        (
            "if (c0) { H++; } else { H++; } H--; if (g()) { H += 1; } else { H += 1; } H -= 1;"
            " w(H);",
            "if (g()) { } w(H);",
        ),
    ],
)
def test_forms_undone(tmp_path, src, want):
    """``L = L + k``, ``k + L``, ``-=``, ``+=``, ``++``, ``--``, either way round, in either
    arm, both (an impure condition kept), two in turn, each run over both arms (the stepped
    byte wrapping)."""
    text = GLOBALS + f"void f(void) {{ {src} }}"
    got = own(behaves(tmp_path, text, "R0[p] = k * 0x55, R0[q] = 0xFF - k, H = k - 1, f()"))
    assert got == f"void f(void) {{ {want} }}"


@pytest.mark.parametrize(
    "src",
    [
        "if (c0) { R0[p] = R0[p] + 1; w(1); } R0[p] = R0[p] - 1;",
        "if (c0) { w(1); R0[p] = R0[p] + 1; } w(2); R0[p] = R0[p] - 1;",
        "if (c0) { w(1); R0[p] = R0[p] + 1; } R0[q] = R0[q] - 1;",
        "if (c0) { w(1); R0[p] = R0[p] + 1; } R0[p] = R0[p] - 2;",
        "if (c0) { w(1); R0[p] = R0[p] + 1; } R0[p] = R0[p] + 1;",
        "if (c0) { w(1); R0[g()] = R0[g()] + 1; } R0[g()] = R0[g()] - 1;",
        "if (c0) { w(1); R0[R0[1]]++; } R0[R0[1]]--;",
        "if (c0) { w(1); R0[R0[1] & 0]++; } R0[R0[1] & 0]--;",
        "if (c0) { w(1); S0[p]++; } S0[p]--;",
        "if (c0) { w(1); V0[p]++; } V0[p]--;",
        "if (c0) { w(1); R0[v6]++; } R0[v6]--;",
        "if (c0) { w(1); v1++; } v1--;",
        "if (c0) { w(1); v2++; } v2--;",
        "if (c0) { w(1); v3++; } v3--;",
        "if (c0) { w(1); v1 = v1 * 2; } v1 = v1 / 2;",
        "if (c0) { w(1); v1 = p + 1; } v1 = v1 - 1;",
        "if (c0) { w(1); v1 += p; } v1 -= p;",
        "if (c0) { w(1); v1 = v1 + p; } v1 = v1 - p;",
        "if (c0) { w(1); } v1--;",
        "w(1); v1--;",
    ],
)
def test_steps_that_stay(cc, src):
    """No rewrite when the step is not its arm's last, a statement lies between, the object
    or constant differs, the steps add up, an index is impure, the object is signed,
    ``volatile`` or of unknown type, a step adds no constant, or no arm steps."""
    items = cc.items(src, SIG)
    types = {"v1": I8, "v2": VU8, "v3": c_ast.PtrDecl([], U8), "v6": None}
    outer = declarators(cc.unit(GLOBALS))
    assert cc.text(undo.undone(items, types, outer)) == cc.text(items)


def test_jumping_arm_takes_nothing(cc):
    """An arm ending in a jump never reaches the undo and is given nothing."""
    items = cc.items("if (c0) { v1++; } else { w(2); return; } v1--; w(v1);")
    want = "if (!c0) { w(2); return; } w(v1);"
    assert cc.same(undo.undone(items, {"v1": U8}), want)


def test_locals_need_types(cc):
    """A local of type ``uint8_t`` given in ``types`` cancels; with no ``outer``, nested in a
    loop."""
    items = cc.items("for (;;) { if (c0) { w(1); v1++; } v1--; }")
    want = "for (;;) { if (c0) { w(1); } else { v1--; } }"
    assert cc.same(undo.undone(items, {"v1": U8}), want)
    assert cc.text(undo.undone(items, {})) == cc.text(items)


def test_step():
    """:func:`~wayward_eagle.c.undo.step` of a statement adding no integer literal is None."""
    v = c_ast.ID("v")
    assert undo.step(c_ast.Assignment("+=", v, c_ast.Constant("double", "1.0"))) is None
    one = c_ast.Constant("int", "1")
    assert undo.step(c_ast.Assignment("=", v, c_ast.BinaryOp("-", one, v))) is None
    assert undo.step(c_ast.Assignment("=", v, c_ast.BinaryOp("+", one, one))) is None
