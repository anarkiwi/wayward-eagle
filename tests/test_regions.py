"""Independent loops, state updates and conditional exits in generated C."""

import pytest

from conftest import HEAD, run
from wayward_eagle import cli
from wayward_eagle.c import load, query as q, regions


def test_loop(tmp_path, capsysbinary):
    """A worker with a private temporary and early returns preserves the execution trace."""
    src = tmp_path / "voice.c"
    src.write_text(
        """extern int putchar(int);
static void play(unsigned char limit) {
  unsigned char out;
  for (unsigned char i=0; i<limit; ++i) {
    if (i == 6) { return; }
    if (i & 1) { out = 65; } else { out = 97; }
    if (i != 3) { putchar(out + i); }
  }
  putchar(10);
}
int main(void) { play(4); play(12); }
""",
        encoding="utf8",
    )
    cli.main(["regions", str(src)])
    data = capsysbinary.readouterr().out.decode()
    assert "int play_step(unsigned char i)" in data
    assert "if (play_step(i))" in data
    assert data.index("unsigned char out;") < data.index("static void play(")
    out = tmp_path / "out.c"
    assert run(out, data) == run(src, src.read_text(encoding="utf8")) == "aBc\naBceF"

    def score(path):
        return sum(q.cognitive(fd.body) for fd in load(path).functions)

    assert score(out) < score(src)


def test_disjoint(cc):
    """Two regions with different dependencies get distinct names."""
    unit = cc.unit("""void f(int n) {
  if (p) { if (n) { w(n); } }
  if (q) { if (c1) { x(); } }
}""")
    result = regions.rewrite(unit)
    assert b"void f_branch(int n)" in result
    assert b"void f_branch_2(void)" in result
    assert b"f_branch_2();" in result


def test_inner(cc):
    """A nested region can save more nesting than the enclosing one."""
    unit = cc.unit("""void f(void) {
  if (p) { if (q) { if(k) x(); if(c1) y(); if(c2) z(); } }
}""")
    result = regions.rewrite(unit)
    assert result.count(b"static inline") == 1
    assert b"if (p) { if (q)" in result


@pytest.mark.parametrize(
    "body",
    [
        "if(k){ if(p) return; }",
        "for(;;){ if(p) break; }",
        "do { if(p) continue; } while(q);",
        "if(k){ if(p) goto out; } out: ;",
        "if(k){ static int i; if(p) i++; }",
        "int i=1; if(k){ if(p) i++; } w(i);",
        "volatile int i=1; if(k){ if(p) w(i); }",
        "int i=1; int *j=&i; if(k){ if(p) w(i); } w(*j);",
        "int i; if(k){ if(p) i=1; }",
        "int i;\nfor(int j=0;j<4;++j){ if(j) w(i); i=j; }",
        "if(k){ if(p) w(__LINE__); }",
        "if(k){ if(p) w(__func__[0]); }",
        "int i; if(k){ if(p) w(i); }",
        "if(k){ if(p) return 1; } return 0;",
    ],
)
def test_skip(cc, body):
    """Reject changing the lifetime of locals and crossing jumps."""
    ret = "int" if "return 1" in body else "void"
    unit = cc.unit(ret + " f(void) {\n" + body + "\n}")
    assert regions.rewrite(unit) == unit.text


def test_cli_file(tmp_path):
    """The requested output file contains a specialised source."""
    src = tmp_path / "f.c"
    src.write_bytes(b"void f(void){if(0){return;} }\n")
    dst = tmp_path / "o.c"
    assert cli.main(["regions", str(src), "-o", str(dst)]) == 0
    assert dst.read_bytes() == b"void f(void){ }\n"


def test_guard_composition(cc):
    """An outlined body can use a check introduced at the same insertion point."""
    unit = cc.unit("""void f(int n) {
  for (int i=0;i<n;i++) {
    if (p) { trap(1); }
    if (q) { trap(2); }
    if (k) { w(i); }
  }
}""")
    result = regions.rewrite(unit)
    assert result.index(b"void trap_if(") < result.index(b"void f_step(")
    assert b"trap_if((p), 1);" in result
    assert q.cognitive(cc.unit(result.decode().removeprefix(HEAD)).functions[-1].body) == 1


def test_dead_control(cc):
    """Do not introduce a helper just for nesting that a guard edit removes."""
    unit = cc.unit("void f(void) { if (q) { if (0) { trap(1); } } }")
    assert regions.rewrite(unit).endswith(b"void f(void) { if (q) {  } }\n")


def test_skipped_initializer(cc):
    """Control can bypass the initializer even if the declaration has one."""
    unit = cc.unit("""void f(int ready) {
  if (!ready) goto next;
  int saved = g();
next:
  if (p) { if (ready) w(saved); }
}""")
    assert regions.rewrite(unit) == unit.text


def test_read_after_loop(cc):
    """A final result used outside the body cannot become private scratch."""
    unit = cc.unit("""void f(void) {
  int temp;
  for (int i=0;i<3;i++) {
    temp = i;
    if (p) { w(temp); }
  }
  w(temp);
}""")
    assert regions.rewrite(unit) == unit.text
