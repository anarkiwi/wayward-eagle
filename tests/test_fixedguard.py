"""Prove constant guards on the parsed source and retain live scopes."""

import pytest

from wayward_eagle.c import fixedguard


def rewritten(unit):
    """Apply byte edits in reverse source order, checking disjointness."""
    data = unit.text
    limit = len(data)
    for start, end, replacement in reversed(list(fixedguard.edits(unit, unit.functions[0]))):
        assert 0 <= start < end <= limit
        data = data[:start] + replacement + data[end:]
        limit = start
    return data.decode()


def test_macro_header(cc):
    """Specialise two fixed header guards without flattening the selected scope."""
    (cc.dir / "settings.h").write_text("#define K_20 0x03\n#define K_21 3\n", encoding="utf8")
    unit = cc.unit("""#include "settings.h"
void f(void) {
  if (K_20 != K_21) { trap(2); }
  if (K_21 == 3) { int p = 2; w(p); } else { trap(3); }
  w(p);
}""")
    result = rewritten(unit)
    assert "void f(void) {\n  { int p" in result
    assert result.split("void f(void)")[1].split() == "{ { int p = 2; w(p); } w(p); }".split()


def test_nested(cc):
    """A selected outer block covers the inner replacement; the other branch is discarded."""
    unit = cc.unit("void f(void) { if (p) { if (0) { x(); } else { if (1) { y(); } } } }")
    assert "if (p) { { if (1) { y(); } } }" in rewritten(unit)


@pytest.mark.parametrize(
    "body",
    [
        "if (p) { x(); }",
        "if (g() || 1) { x(); }",
        "if (0xffff == -1) { x(); }",
        "if (0) { k++; /* explanation */ }",
        "if (0) { goto out; } out: ;",
        "goto in; if (0) { in: x(); }",
        "switch (k) { case 0: if (0) { case 1: x(); } }",
        "if (p) if (0) { x(); }",
        "if (1) x();",
        "if (0) {\n#ifdef X\nx();\n#endif\n}",
        "if (0) { x(); } w(__LINE__);",
        "BRANCH",
        "if (1) ARM",
    ],
)
def test_refusals(cc, body):
    """Runtime conditions, model disagreement and unsafe source boundaries stay intact."""
    unit = cc.unit("#define ARM { x(); }\n#define BRANCH if(1) ARM\nvoid f(void) {" + body + "}")
    assert rewritten(unit) == unit.text.decode()


def test_private_references(cc):
    """Dropping guards must not make internal names unused."""
    unit = cc.unit("""static int counter;
static void helper(void);
void f(int arg) {
    int local = 0;
    if (0) { w(arg); }
    if (0) { w(local); }
    if (0) { w(counter); }
    if (0) { helper(); }
}
static void helper(void) { x(); }""")
    assert rewritten(unit) == unit.text.decode()
