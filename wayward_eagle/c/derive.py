"""Piece parameters a piece can compute from its others: a variable the function sets once,
before any jump or label, to arithmetic of parameters it never stores, is computed inside
each piece taking it with all it is computed from, and no longer passed."""

from __future__ import annotations

import copy
from collections import Counter

from pycparser import c_ast

from . import query as q
from . import volatiles
from .stmt import args_dropped, pure, settled


def derivable(items, params):
    """``{v: e}``: each variable stored once in function body ``items``, by a top-level
    ``v = e;`` before any statement holding a jump target or a ``goto``, ``e`` arithmetic
    (:func:`~.stmt.pure`) of ``params`` the body never stores."""
    stores = Counter(
        var.name for st in items for n in q.walk(st) if (var := q.variable(q.stored(n))) is not None
    )
    sources = {p for p in params if not stores[p]}
    out = {}
    for st in items:
        if any(isinstance(n, (c_ast.Label, c_ast.Goto)) for n in q.walk(st)):
            break
        v = q.variable(st.lvalue) if isinstance(st, c_ast.Assignment) else None
        if v is None or volatiles.named(v.name) or volatiles.touches(st.rvalue):
            continue
        if st.op == "=" and stores[v.name] == 1 and v.name not in params:
            if pure(st.rvalue) and q.reads(st.rvalue) <= sources:
                out[v.name] = st.rvalue
    return out


def derived(pieces, top, defs):
    """``pieces`` (:class:`~.reduce.Piece`) with each parameter of ``defs`` (:func:`derivable`)
    that a piece other than ``top`` takes beside every variable it is computed from set at
    the piece's start instead, its argument gone from each call of the piece."""

    def once(pieces):
        found = next(
            (
                (k, i)
                for k, p in enumerate(pieces)
                if p.name != top
                for i, a in enumerate(p.args)
                if a in defs and q.reads(defs[a]) <= set(p.args) - {a}
            ),
            None,
        )
        if found is None:
            return None
        k, i = found
        p = pieces[k]
        a = p.args[i]
        init = c_ast.Assignment("=", c_ast.ID(a), copy.deepcopy(defs[a]))
        order = list(defs)
        at = 0
        while at < len(p.items) and _init_of(p.items[at], defs, order[: order.index(a)]):
            at += 1
        items = [*p.items[:at], init, *p.items[at:]]
        pieces[k] = p._replace(args=p.args[:i] + p.args[i + 1 :], items=items)
        return [_unset(x._replace(items=args_dropped(x.items, p.name, {i})), a) for x in pieces]

    return settled(once, list(pieces))


def _init_of(st, defs, names):
    """Whether ``st`` stores arithmetic to one of ``names`` (of ``defs``)."""
    v = q.variable(st.lvalue) if isinstance(st, c_ast.Assignment) else None
    return v is not None and v.name in names and v.name in defs and pure(st.rvalue)


def _unset(piece, v):
    """``piece`` without its top-level stores of arithmetic to ``v`` once nothing in it reads
    ``v``."""
    if piece.ret == v or v in set().union(*(q.reads(st) for st in piece.items)):
        return piece
    keep = [
        st
        for st in piece.items
        if not (
            isinstance(st, c_ast.Assignment)
            and st.op == "="
            and q.variable(st.lvalue) is not None
            and st.lvalue.name == v
            and pure(st.rvalue)
        )
    ]
    return piece._replace(items=keep)
