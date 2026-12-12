"""A value stored in every arm and then returned, returned from each arm (:func:`returned`):
``if (c) { A; v = e; } else { B; v = f; } return v;`` is ``if (c) { A; return e; } else
{ B; return f; }`` (docs/rewrites.md, *Finishing*)."""

from __future__ import annotations

import copy

from pycparser import c_ast

from . import volatiles
from .argue import same_type
from .ints import MODELS, literal, type_of
from .stmt import children, rebuild


def returned(items, types, ret):
    """``items`` of a function returning type tree ``ret``, its last statement ``return v;``
    of a local ``v`` of ``types`` (``{name: type tree}``) that the statement before it stores
    last on every path (:func:`_into`), with each such store returning its value, converted
    to ``v``'s type where that is not ``ret``, instead."""
    if len(items) < 2:
        return items
    last = items[-1]
    if not (isinstance(last, c_ast.Return) and isinstance(last.expr, c_ast.ID)):
        return items
    if volatiles.named(last.expr.name, types):
        return items
    conv = _conversion(types.get(last.expr.name), ret)
    if conv is None:
        return items
    got = _into(items[-2], last.expr.name, (last.coord, conv))
    return items if got is None else [*items[:-2], *got]


def _conversion(tree, ret):
    """A function giving a value stored to a variable of type tree ``tree`` as returning that
    variable from a function returning ``ret`` gives it: the value itself when the types are
    one, else cast to ``tree``'s named type (bare when a literal it holds); None when ``tree``
    is unknown or names no type."""
    if not isinstance(tree, c_ast.TypeDecl):
        return None
    if same_type(tree, ret):
        return lambda e: e
    if not isinstance(tree.type, c_ast.IdentifierType):
        return None
    to = c_ast.TypeDecl(None, [], None, copy.deepcopy(tree.type))

    def conv(e):
        if _held(e, tree):
            return e
        return c_ast.Cast(c_ast.Typename(None, [], None, copy.deepcopy(to)), e)

    return conv


def _held(e, tree):
    """Whether ``e`` is an integer literal every value of which, in each data model
    (:data:`~.ints.MODELS`), integer type tree ``tree`` holds."""
    if not isinstance(e, c_ast.Constant):
        return False
    for bits in MODELS:
        lit, t = literal(e, bits), type_of(tree, bits)
        if lit is None or t is None or not t.holds(lit[0]):
            return False
    return True


def _into(st, v, ending):
    """Statement ``st`` with its last store to ``v`` on every path a return of the value it
    stores (``ending``: the return's coord and the value's conversion), as statements; None
    unless every path through it ends in such a store."""
    if isinstance(st, c_ast.Assignment) and st.op == "=" and isinstance(st.lvalue, c_ast.ID):
        coord, conv = ending
        return [c_ast.Return(conv(st.rvalue), coord)] if st.lvalue.name == v else None
    if not isinstance(st, c_ast.If):
        return None
    arms = [_arm(arm, v, ending) for arm in children(st)]
    return None if None in arms else [rebuild(st, arms)]


def _arm(items, v, ending):
    """Statement list ``items`` ending in a return of ``v``'s last value (:func:`_into`), or
    None."""
    got = _into(items[-1], v, ending) if items else None
    return None if got is None else [*items[:-1], *got]
