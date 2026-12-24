"""Source-preserving runtime assertion factoring over generated C."""

import pytest

from conftest import DRIVER, run, strict
from wayward_eagle.c import contracts


def rewritten(unit, *names):
    """Apply the disjoint intervals supplied for each affected definition."""
    sites = contracts.edits(unit, set(names))
    text = unit.text
    for fd in reversed(unit.functions):
        for start, end, replacement in reversed(sites.get(fd, ())):
            text = text[:start] + replacement + text[end:]
    return text.decode()


def test_shared(cc, tmp_path):
    """The helper precedes its callers, preserves macro spelling and tests the condition once."""
    unit = cc.unit("""#define LIMIT(x) ((x) & 2)
void step(void) {
  if (LIMIT(p++)) { trap(0x4); }
  w(p);
}
void f(void) {
  step();
  if (g(), q == 2) { trap(7); }
  w(k);
}""")
    result = rewritten(unit, "trap_if")
    assert result.index("void trap_if_2(") < result.index("void step(")
    assert "trap_if_2((LIMIT(p++)), 0x4);" in result
    assert "trap_if_2((g(), q == 2), 7);" in result
    assert strict(tmp_path / "guard.c", result) == ""
    driver = DRIVER.replace("RUN", "f()")
    assert run(tmp_path / "factored.c", result + driver) == run(
        tmp_path / "original.c", unit.text.decode() + driver
    )


def test_distinct_reasons(cc, tmp_path):
    """A typedef and the declared target name survive the inserted prototype."""
    unit = cc.unit("""__attribute__((noreturn,leaf)) void abort_player(uint16_t reason);
void f(void) {
  if (p) { abort_player(3); }
  if (q) { abort_player(4); }
}""")
    result = rewritten(unit, "failed", "reason")
    assert "void abort_player_if(_Bool failed_2, uint16_t reason_2)" in result
    assert "abort_player(reason_2);" in result
    assert strict(tmp_path / "reason.c", result) == ""


@pytest.mark.parametrize(
    "other",
    [
        "if (0) { trap(4); }",
        "if (1) { if (q) { trap(4); } }",
        "if (q) { trap(p++); }",
        "if (q) { trap(2); } else { x(); }",
        "if (q) { x(); trap(2); }",
        "if (q) { trap(2); /* explanation */ }",
        "if (q /* comment */) { trap(2); }",
        "if (q) { trap(REASON); }",
        "if (q) { trap(4); } w(__LINE__);",
        "if (({ q++; q; })) { trap(5); }",
        "if (q) { w(4); }",
    ],
)
def test_refusals(cc, other):
    """Unsupported and fixed branches never count as a second shared site."""
    unit = cc.unit("#define REASON 4\nvoid f(void) { if (p) { trap(1); } " + other + " }")
    assert rewritten(unit) == unit.text.decode()


@pytest.mark.parametrize(
    "signature",
    [
        "void fail(int);",
        "static _Noreturn void fail(int);",
        "_Noreturn int fail(int);",
        "_Noreturn void fail(double);",
        "_Noreturn void fail(int,...);",
    ],
)
def test_signature(cc, signature):
    """Require one external nonreturning void prototype with an integer argument."""
    unit = cc.unit(signature + "\nvoid f(void){ if(p){fail(1);} if(q){fail(2);} }")
    assert rewritten(unit) == unit.text.decode()
