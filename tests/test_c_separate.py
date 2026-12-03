"""Forward gotos by a separating test of one byte: what goes, what stays, and the reduced
function behaving as the original."""

import pytest
from pycparser import c_ast

from conftest import behaves
from wayward_eagle.c import joins, separate, stmt
from wayward_eagle.c import reduce as r

ARRAY = "uint8_t R[2];\n"
SKIP = (
    "if (R[i] == 0) { v = {read}; if (v < 0x70 || v > 0x77) goto L1; R[i] = v - 0x6E; }"
    " R[i] = R[i] - 1; v = 0; L1:; w(v);"
)


def parsed(cc, body):
    """``(items, types, outer)`` of ``body`` in ``void f(uint8_t i)`` after :data:`ARRAY`."""
    unit = cc.unit(f"{ARRAY}void f(uint8_t i) {{ {body} }}")
    fd = unit.functions[-1]
    types = dict(r._params(fd))  # pylint: disable=protected-access
    items = r._normal(stmt.block(fd.body), types)  # pylint: disable=protected-access
    return items, types, r.declarators(unit)


def joined(cc, body, readers=frozenset()):
    """``body`` with its labels joined, a separating test allowed, as one line."""
    items, types, outer = parsed(cc, body)
    return cc.text(joins.rejoined(items, set(types), outer, 0, (types, None, readers)))


def test_a_goto_goes_where_one_byte_tells_its_paths_apart(tmp_path):
    """The statements a goto skips run under a test of one byte that holds on every path
    falling to them and on none ending in the goto; the function does what it did."""
    src = ARRAY + (
        "int f(void) { uint8_t i = c0; uint8_t v = 0; R[i] = p; if (R[i] == 0) { v = q + 0x6F;"
        " if (v < 0x70 || v > 0x77) goto L1; R[i] = v - 0x6E; } R[i] = R[i] - 1; v = 0; L1:;"
        " return v + R[i]; }"
    )
    out = behaves(tmp_path, src, "w(f())")
    assert "goto" not in out and "if (R[i] != 0)" in " ".join(out.split())


def test_a_call_on_the_path_forgets_memory_unless_it_stores_nothing(cc):
    """A call after the byte's test may store to it, so the goto stays; one of a callee
    that stores nothing (``readers``) leaves the byte known and the goto goes."""
    body = "uint8_t v = 0; " + SKIP.replace("{read}", "g()")
    assert "goto" in joined(cc, body)
    got = joined(cc, body, frozenset({"g"}))
    assert "goto" not in got and "if (R[i] != 0)" in got


@pytest.mark.parametrize(
    "body",
    [
        # Neither path's values of any byte tell them apart.
        "uint8_t v = 0; if (c0) { x(); if (c1) goto L1; } x(); L1:; y();",
        # The byte stored on the goto's path to a value a falling path holds too.
        "uint8_t v = 0; if (R[i] == 0) { R[i] = 3; goto L1; } R[i] = 3; L1:; w(v);",
        # A loop on the paths.
        "uint8_t v = 0; if (R[i] == 0) { while (c0) { x(); } goto L1; } x(); L1:; y();",
        # A store through something the paths do not follow.
        "uint8_t v = 0; uint8_t *s = R; if (R[i] == 0) { *s = 1; goto L1; } x(); L1:; y();",
        # A store inside a condition.
        "uint8_t v = 0; if (R[i] == 0) { if ((v = q)) goto L1; } x(); L1:; y();",
    ],
)
def test_gotos_no_byte_separates_stay(cc, body):
    """A goto whose paths no byte's values tell apart, or whose paths go through what is
    not followed, stays."""
    assert "goto" in joined(cc, body)


def test_values_follow_stores_steps_and_declarations(cc):
    """Constants, compound assignments, steps and initialised declarations carry each
    byte's values to the end of each path; the goto's path holds the others' complement."""
    body = (
        "int8_t s = 0; if (c0) { s = -1; s += 0; goto L1; } else { s = 4; s++; uint8_t u = 2;"
        " --s; } if (s < 0) { x(); } L1:; w(s);"
    )
    items, types, outer = parsed(cc, body)
    st = next(x for x in items if isinstance(x, c_ast.If) and stmt.targets([x]))
    guard = separate.separating(st, "L1", types, (outer, lambda _: False, frozenset()))
    assert guard is not None and "if (s != -1)" in cc.text([stmt.iff(guard, [])])


def test_too_many_paths_are_not_followed(cc, monkeypatch):
    """Past :data:`~wayward_eagle.c.separate.PATHS` paths through the ``if`` the goto stays."""
    monkeypatch.setattr(separate, "PATHS", 2)
    body = "uint8_t v = 0; " + SKIP.replace("{read}", "q")
    assert "goto" in joined(cc, body)
