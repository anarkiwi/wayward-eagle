"""Gotos retargeted past what already holds (docs/rewrites.md, *Retargeted gotos*): a label
right after a copy ``x = y`` of one variable to another takes its gotos before the copy when
``x == y`` already holds at every one of them, on every path to it, so the copy runs on
them as a no-op and the label can go where :mod:`~wayward_eagle.c.sink` and
:mod:`~wayward_eagle.c.joins` take it."""

from __future__ import annotations

from pycparser import c_ast

from . import query as q
from . import volatiles
from .ints import MODELS, type_of
from .listflow import Graph, copy_of
from .stmt import braced, children, rebuild, settled


def _type(name, types, outer):
    """The type tree of variable ``name``: a local's of ``types``, or a file-scope one's of
    ``outer`` when it is a scalar; else None, and None for a volatile one."""
    if volatiles.named(name, types, outer):
        return None
    if name in types:
        return types[name]
    t = outer.get(name)
    if not isinstance(t, c_ast.TypeDecl):
        return None
    return t


def _pair(e, types, outer):
    """``frozenset({x, y})`` when expression ``e`` is the copy ``x = y`` of a variable to
    another of the same integer type in every data model (:func:`_type`), so that after
    either copy ``x = y`` and ``y = x`` change nothing; else None."""
    got = copy_of(e) if e is not None else None
    if got is None or not isinstance(got[1], str):
        return None
    ts = [_type(v, types, outer) for v in got]
    if None in ts:
        return None
    for bits in MODELS:
        a, b = (type_of(t, bits) for t in ts)
        if a is None or a != b:
            return None
    return frozenset(got)


def _opaque(e):
    """Whether evaluating ``e`` may store a file-scope variable it does not name: it calls,
    or stores through a subscript, a dereference or a member."""
    if q.calls(e):
        return True
    return any((s := q.stored(n)) is not None and not isinstance(s, c_ast.ID) for n in q.walk(e))


def _held(graph, made, local):
    """``[{pair}]`` of the pairs that hold into each node of ``graph`` (``made``: the pair
    each node's copy makes, :func:`_pair`, or None): made by a copy, lost at a store to
    either variable and, for one with a file-scope variable, at any :func:`_opaque`
    evaluation."""
    pairs = {p: bit for bit, p in enumerate(sorted({p for p in made if p}, key=sorted))}
    gen, kill = [0] * len(graph.succ), [0] * len(graph.succ)
    for n, e in enumerate(graph.expr):
        if e is None:
            continue
        hidden = _opaque(e)
        for p, bit in pairs.items():
            if graph.store[n] & graph.mask(p) or (hidden and p - local):
                kill[n] |= 1 << bit
        if made[n] is not None:
            gen[n] |= 1 << pairs[made[n]]
            kill[n] &= ~(1 << pairs[made[n]])
    ins = graph._must(gen, kill, (1 << len(pairs)) - 1)  # pylint: disable=protected-access
    return [{p for p, bit in pairs.items() if m >> bit & 1} for m in ins]


def retargeted(items, types, outer=None, stops=None):
    """``items`` with each label right after a copy ``x = y`` moved before it, where
    ``x == y`` holds (:func:`_held`) at every goto to it; ``types`` the function's
    variables' type trees (one whose address ``items`` take held as file-scope is, a store
    through memory reaching it), ``outer`` its file-scope declarators."""
    outer = outer or {}

    def once(items):
        graph = Graph(items, stops)
        made = [_pair(e, types, outer) for e in graph.expr]
        if not any(made):
            return None
        held = _held(graph, made, set(types) - q.addressed(braced(items)))
        at = {}
        for n, name in graph._gotos:  # pylint: disable=protected-access
            at.setdefault(name, []).append(held[n])
        return _moved(items, at, types, outer)

    return settled(once, items)


def _moved(items, at, types, outer):
    """``items`` with the first label that may move before the copy ahead of it moved, or
    None; ``at`` the pairs holding at each label's gotos, by label."""
    for i, st in enumerate(items):
        if isinstance(st, c_ast.Label) and i and st.name in at:
            pair = _pair(items[i - 1], types, outer)
            if pair is not None and all(pair in h for h in at[st.name]):
                return [*items[: i - 1], st, items[i - 1], *items[i + 1 :]]
        subs = children(st)
        for j, sub in enumerate(subs):
            got = _moved(sub, at, types, outer)
            if got is not None:
                lists = list(subs)
                lists[j] = got
                return [*items[:i], rebuild(st, lists), *items[i + 1 :]]
    return None
