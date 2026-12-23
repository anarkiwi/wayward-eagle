"""End-to-end graph charges against the census of the same translation unit."""

import sys
from collections import Counter

from wayward_eagle.attribution import charges
from wayward_eagle.census import Unit
from wayward_eagle.c import front


def test_reconstruction(tmp_path):
    """Charge each definition once, including a merged read and a repeated store."""
    path = tmp_path / "sample.c"
    path.write_text(
        "int f(int a, int b){ int v=a; int t=v+b; if(b){ if(a) t=2; }"
        "else { t+=a; } a=0; return t; }\n"
        "int g(void){for(;;) return 1;}"
    )
    unit = Unit(path)
    unit.census()
    assert unit.complexity()[1] == {"f": 4, "g": 1}
    for function in unit.functions:
        name = function.decl.name
        events = list(charges(unit.flow(function)))
        points = [e for e in events if e.metric == "cognitive"]
        stores = [e for e in events if e.metric == "temporary"]
        assert sum(e.cost for e in points) == unit.complexity()[1][name]
        assert Counter(e.reason for e in stores) == Counter(unit.reasons[name])
        assert all(unit.c.line(e.node) > 0 for e in events)
        if name == "f":
            assert len(stores) == 4
            assert [e.node.name for e in stores if e.replaceable] == ["v"]
            assert points[1].motif == ("If", "if", "ID")


def test_deep_dump(tmp_path, monkeypatch):
    """The standard decoder can read a clang dump beyond the fast decoder's depth."""
    path = tmp_path / "sample.c"
    path.write_text("int f(int x){return x;}")
    raw = front.dump(str(path), [], front.HOST)
    monkeypatch.setattr(
        front, "dump", lambda *_: b'{"extra":' + b"[" * 1100 + b"]" * 1100 + b"," + raw.lstrip()[1:]
    )
    limit = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(4000)
        assert front.load(path).functions[0].decl.name == "f"
    finally:
        sys.setrecursionlimit(limit)
