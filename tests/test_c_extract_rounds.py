"""Extraction rounds over a large function: blocks judged without rebuilding the function,
savings kept between rounds, and the same pieces as judging every block afresh."""

from conftest import LOCAL, deep
from wayward_eagle.c import listflow as flow, stmt
from wayward_eagle.c import reduce as r
from wayward_eagle.c import rounds

# pylint: disable=protected-access

BODY = (
    "v1 = p; switch (k) { case 1: if (p) { v2 = q; L1:; x(); } break; default: goto L1; }"
    " while (c6) { if (q) { v3 = v1; " + deep(3, "w(v3);") + " } }"
    " if (k) { " + deep(4, "v4 = v2; goto L2;") + " } L2:; w(v4);"
)


def siblings(cc, n):
    """``n`` sibling blocks, each above the threshold alone, the odd ones sharing ``v1``."""
    parts = [
        f"if (c6 == {k}) {{ " + deep(6, f"w(v{1 if k % 2 else 2 + k % 4});") + " }"
        for k in range(n)
    ]
    return cc.items("v1 = p; v2 = q; v3 = q; v4 = q; v5 = q; " + " ".join(parts) + " w(v1);")


def test_where_a_block_names_and_jumps_is_read_off_one_walk(cc):
    """For every nested block, the variables named outside it, its labels, gotos and the
    gotos to each label are those of the function rebuilt without it."""
    items = cc.items(BODY)
    spread = rounds.Spread(items)
    blocks = [chunk for chunk, _, _ in r._blocks(items)]
    assert len(blocks) > 10
    for chunk in blocks:
        rest = stmt.apart(items, chunk, [])
        named = stmt.names_in(chunk) | {"v5"}
        assert spread.holds(chunk)
        assert spread.beyond(chunk, named) == named & stmt.names_in(rest)
        assert spread.marks(chunk) == (stmt.labels(chunk), stmt.targets(chunk))
        assert spread.gotos(chunk) == stmt.gotos(chunk)
    assert not spread.holds(list(blocks[0]))


def test_a_saving_is_kept_until_a_block_naming_its_variables_goes(cc):
    """A block's saving is kept for it at its depth and exits until a block naming one of
    its variables is extracted; one naming none of them leaves it kept."""
    items = cc.items("if (p) { v1 = q; } if (p) { v2 = q; } if (p) { w(v1); }")
    first, second, third = (stmt.children(st)[0] for st in items)
    gains = rounds.Gains()
    gains.held = {id(c): (c, (1, frozenset()), 4) for c in (first, second)}
    assert gains.get(first, (1, frozenset())) == 4
    assert gains.get(first, (2, frozenset())) is None
    assert gains.get(list(first), (1, frozenset())) is None
    gains.extracted(third)
    assert gains.get(first, (1, frozenset())) is None
    assert gains.get(second, (1, frozenset())) == 4


def test_rounds_keeping_savings_extract_what_judging_afresh_does(cc, monkeypatch):
    """Extraction keeping savings between rounds gives the pieces judging every block in
    every round gives, and keeps some."""
    fn = r.Function([], LOCAL | {"p"}, True)
    kept = []
    real = rounds.Gains.get

    def counted(self, chunk, where):
        got = real(self, chunk, where)
        kept.append(got is not None)
        return got

    monkeypatch.setattr(rounds.Gains, "get", counted)
    got, _ = r.extracted("f", [], siblings(cc, 8), fn)
    monkeypatch.setattr(rounds.Gains, "get", lambda *_: None)
    fresh, _ = r.extracted("f", [], siblings(cc, 8), fn)
    assert len(got) > 4 and any(kept)
    assert [(x.name, x.args, x.ret, cc.text(x.items)) for x in got] == [
        (x.name, x.args, x.ret, cc.text(x.items)) for x in fresh
    ]


def test_a_mask_names_its_variables(cc):
    """The variables of a mask are those whose bits it holds, past any word size."""
    graph = flow.Graph(cc.items("w(v1);"))
    names = [f"n{k}" for k in range(200)]
    mask = graph.mask(names[::7])
    assert graph.names(mask) == set(names[::7])
    assert graph.names(0) == set()
