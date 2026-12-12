"""Stores folded into the tail call after them (:func:`argued`): ``v = e; f(.., v, ..);`` where
nothing runs after the call is ``f(.., e, ..);`` (docs/rewrites.md, *Finishing*)."""

from __future__ import annotations

from pycparser import c_ast

from . import query as q
from . import volatiles
from .fold import facts
from .stmt import positions, settled, swap


def argued(items, void, types, outer=None):
    """``items`` of a function (returning nothing when ``void``) with each store ``v = e;``
    to a local of ``types`` dropped and ``e`` passed for ``v`` to a tail call after it
    (:func:`_fold`); ``outer``: ``{name: declarator}`` of the functions it may call."""
    outer = outer or {}

    def once(items):
        for lst, k, _ in positions(items):
            if k + 1 < len(lst) and _tail(lst, k + 1, void and lst is items):
                got = _fold(lst[k], lst[k + 1], types, outer)
                if got is not None:
                    return swap(items, lst, [*lst[:k], got, *lst[k + 2 :]])
        return None

    return settled(once, items)


def _tail(items, k, end):
    """Whether statement ``k`` of ``items`` is a call nothing runs after: a ``return;``
    follows it, or it ends the function's own list (``end``)."""
    if not isinstance(items[k], c_ast.FuncCall):
        return False
    if k + 1 < len(items):
        nxt = items[k + 1]
        return isinstance(nxt, c_ast.Return) and nxt.expr is None
    return end


def _fold(st, call, types, outer):
    """``call`` taking the value store ``st`` gives in place of the local it stores, or None
    unless it takes that local alone as one argument, of the parameter's own type, and reads
    it nowhere else, and neither the value nor the other arguments have an effect."""
    if not (isinstance(st, c_ast.Assignment) and st.op == "=" and isinstance(st.lvalue, c_ast.ID)):
        return None
    v, args = st.lvalue.name, q.arguments(call)
    spots = [i for i, a in enumerate(args) if isinstance(a, c_ast.ID) and a.name == v]
    if v not in types or len(spots) != 1 or q.callee(call) is None or volatiles.named(v, types):
        return None
    i = spots[0]
    others = args[:i] + args[i + 1 :]
    if any(isinstance(n, c_ast.ID) and n.name == v for a in others for n in q.walk(a)):
        return None
    if not same_type(types[v], _param(outer.get(q.callee(call)), i)):
        return None
    for e in [st.rvalue, *others]:
        got = facts(e, set(types))
        if got.effect or got.stores or q.commas(e) or volatiles.touches(e):
            return None
    return c_ast.FuncCall(
        call.name, c_ast.ExprList([*args[:i], st.rvalue, *args[i + 1 :]]), call.coord
    )


def _param(decl, i):
    """The type tree of parameter ``i`` of function declarator ``decl``, or None."""
    if not isinstance(decl, c_ast.FuncDecl) or decl.args is None:
        return None
    params = decl.args.params
    return params[i].type if i < len(params) and isinstance(params[i], c_ast.Decl) else None


def same_type(a, b):
    """Whether type trees ``a`` and ``b`` both name one plain type, the same, with the same
    qualifiers."""
    if not (isinstance(a, c_ast.TypeDecl) and isinstance(b, c_ast.TypeDecl)):
        return False
    if sorted(a.quals or ()) != sorted(b.quals or ()):
        return False
    names = [getattr(t.type, "names", None) for t in (a, b)]
    return names[0] is not None and names[0] == names[1]
