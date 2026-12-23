"""Definition-level witnesses for local variable classifications."""

from wayward_eagle.c.flow import Flow


def test_occurrences(cc):
    """Repeated reads share a vertex but retain their individual syntax nodes."""
    unit = cc.unit("int f(int a) { int v = a; return v + v; }")
    fn = unit.functions[-1]
    flow = Flow(unit, fn)
    (part,) = list(flow.temporary_parts())
    decl, ret = fn.body.block_items
    vertex = flow.cfg.nodes.index(ret)
    assert part.definition.node is decl
    assert part.uses == ((vertex, ret.expr.left), (vertex, ret.expr.right))
    assert not part.merged
    assert part.reason == "multi-use"
    assert flow.temporaries() == [(part.definition, "multi-use")]


def test_merge_evidence(cc):
    """A clobbered input takes precedence over merging at a shared read."""
    unit = cc.unit("int f(int a, int b) { int v = a; if (b) v = 2; a = 0; return v; }")
    fn = unit.functions[-1]
    flow = Flow(unit, fn)
    parts = {unit.source(p.definition.node): p for p in flow.temporary_parts()}
    ret = fn.body.block_items[-1]
    assert {k: p.reason for k, p in parts.items()} == {
        "int v = a": "clobbered",
        "v = 2": "merged",
        "a = 0": "unused",
    }
    for name in ("int v = a", "v = 2"):
        assert parts[name].merged
        assert parts[name].uses == ((flow.cfg.nodes.index(ret), ret.expr),)
    assert not parts["a = 0"].merged
    assert parts["a = 0"].uses == ()
