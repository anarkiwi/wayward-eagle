"""Statement lists read with their unchanged statements shared, and goto counts."""

from wayward_eagle.c import extract as ex
from wayward_eagle.c import stmt

BODY = """
    if (p) { x(); if (q) { goto a; } y(); }
    else { goto b; }
    while (k) { if (c0) { goto a; } z(); }
    a: x();
    b: y();
"""


def _blocks(items):
    return [chunk for chunk, _, _ in ex._blocks(items)]  # pylint: disable=protected-access


def test_apart_matches_swap(cc):
    """Each nested list taken out reads as :func:`stmt.swap` writes it."""
    items = cc.items(BODY)
    for chunk in _blocks(items):
        new = cc.items("w(1);")
        assert cc.text(stmt.apart(items, chunk, new)) == cc.text(stmt.swap(items, chunk, new))


def test_apart_shares_statements_without_the_list(cc):
    """Statements not holding the list are the same objects; one holding it is rebuilt."""
    items = cc.items(BODY)
    loop = next(st for st in items if st.__class__.__name__ == "While")
    inner = stmt.children(loop)[0]
    got = stmt.apart(items, inner, [])
    assert [a is b for a, b in zip(got, items)] == [st is not loop for st in items]
    assert stmt.apart(items, [], []) is items
    assert stmt.apart(items, items, inner) is inner


def test_gotos_counts_each_jump(cc):
    """Two gotos to ``a`` and one to ``b``, nested ones included."""
    assert stmt.gotos(cc.items(BODY)) == {"a": 2, "b": 1}
    assert not stmt.gotos(cc.items("x();"))


def test_gotos_outside_a_list_are_the_rest_s_targets(cc):
    """The counts less a list's are the labels the statements around it jump to."""
    items = cc.items(BODY)
    for chunk in _blocks(items):
        outside = set(stmt.gotos(items) - stmt.gotos(chunk))
        assert outside == stmt.targets(stmt.swap(items, chunk, []))


def test_positions_index_each_statement_and_skip_nested_lists(cc):
    """Each position holds its statement; ``skip`` leaves out what a loop holds alone."""
    items = cc.items(BODY)
    every = list(stmt.positions(items))
    assert all(lst[i] is st for lst, i, st in every)
    assert [type(st).__name__ for st in stmt.walk(items)].count("Goto") == 3
    outside = [type(st).__name__ for st in stmt.walk(items, stmt.LOOPS)]
    assert outside.count("Goto") == 2 and "While" in outside and "If" in outside


def test_put_and_nested(cc):
    """Statements put at positions replace theirs; ``nested`` copies only a holder."""
    items = cc.items(BODY)
    gone = {(id(lst), i): [] for lst, i, st in stmt.positions(items) if stmt.is_goto(st)}
    assert not stmt.gotos(stmt.put(items, gone))
    assert stmt.labels(stmt.put(items, gone)) == {"a", "b"}
    call = items[-1]
    assert stmt.nested(call, lambda sub: []) is call
    loop = next(st for st in items if st.__class__.__name__ == "While")
    emptied = stmt.nested(loop, lambda sub: [])
    assert emptied is not loop and stmt.children(emptied) == [[]] and stmt.children(loop)[0]
