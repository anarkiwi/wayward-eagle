"""A value stored in every arm and then returned, returned from each arm (:func:`returned`):
``if (c) { A; v = e; } else { B; v = f; } return v;`` is ``if (c) { A; return e; } else
{ B; return f; }`` (docs/rewrites.md, *Finishing*)."""

from __future__ import annotations

from pycparser import c_ast

from .stmt import children, rebuild


def returned(items):
    """``items`` of a function, its last statement ``return v;`` of a variable ``v`` that
    the statement before it stores last on every path (:func:`_into`), with each such store
    returning its value instead."""
    if len(items) < 2:
        return items
    last = items[-1]
    if not (isinstance(last, c_ast.Return) and isinstance(last.expr, c_ast.ID)):
        return items
    got = _into(items[-2], last.expr.name, last.coord)
    return items if got is None else [*items[:-2], *got]


def _into(st, v, coord):
    """Statement ``st`` with its last store to ``v`` on every path a return of the value it
    stores, as statements; None unless every path through it ends in such a store."""
    if isinstance(st, c_ast.Assignment) and st.op == "=" and isinstance(st.lvalue, c_ast.ID):
        return [c_ast.Return(st.rvalue, coord)] if st.lvalue.name == v else None
    if not isinstance(st, c_ast.If):
        return None
    arms = [_arm(arm, v, coord) for arm in children(st)]
    return None if None in arms else [rebuild(st, arms)]


def _arm(items, v, coord):
    """Statement list ``items`` ending in a return of ``v``'s last value (:func:`_into`), or
    None."""
    got = _into(items[-1], v, coord) if items else None
    return None if got is None else [*items[:-1], *got]
