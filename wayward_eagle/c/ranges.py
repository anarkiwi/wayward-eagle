"""Byte tests under an enclosing test of the same byte as the simplest comparison of it that
agrees on every value the enclosing test lets through (docs/rewrites.md)."""

from __future__ import annotations

from pycparser import c_ast

from . import query as q
from .ints import COMPARE, MODELS, constant, truth, type_of
from .refine import bound, literals
from .stmt import block, braced, children, guarded, labels, rebuild, writes


def ranged(items, types):
    """``items`` with each test of a byte variable inside an arm of an ``if`` testing it alone
    (an arm ending in a jump with no ``else`` having the statements after the ``if`` as its
    other arm) replaced by the smallest comparison of it agreeing there; ``types`` the
    variables' type trees."""
    taken = q.addressed(braced(items))
    return guarded(items, lambda st, rest: _under(st, rest, types, taken))


def _values(t):
    """Every value of byte type ``t``."""
    return range(-128, 128) if t.signed else range(256)


def _under(st, rest, types, taken):
    """``(st, rest)`` with the tests of the byte ``if`` statement ``st`` tests in its arms (the
    ``else``, or ``rest`` when not None) simplified for the values reaching them."""
    got = _byte(st.cond, types, taken)
    if got is None:
        return st, rest
    v, t = got
    held = truth(st.cond, v, t, _values(t))
    if held is None:
        return st, rest
    yes = [x for x, h in zip(_values(t), held) if h]
    no = [x for x, h in zip(_values(t), held) if not h]
    then = _arm(block(st.iftrue), v, t, yes)
    if rest is not None:
        return c_ast.If(st.cond, braced(then), st.iffalse, st.coord), _arm(rest, v, t, no)
    els = braced(_arm(block(st.iffalse), v, t, no))
    return c_ast.If(st.cond, braced(then), els, st.coord), None


def _byte(cond, types, taken):
    """``(v, Int)`` when ``cond`` reads variable ``v`` alone, calls and stores nothing, and
    ``v`` is a byte, the same in every model, never addressed and not ``volatile``."""
    read = q.reads(cond)
    if len(read) != 1 or q.calls(cond) or q.writes(cond):
        return None
    v = next(iter(read))
    tree = types.get(v)
    got = {type_of(tree, b) for b in MODELS}
    if v in taken or len(got) != 1 or "volatile" in (getattr(tree, "quals", None) or ()):
        return None
    t = got.pop()
    return (v, t) if t is not None and t.bits == 8 else None


def _arm(items, v, t, xs):
    """Statement list ``items``, reached with ``v`` at one of ``xs``, with each test of ``v``
    alone before ``v`` is stored or a label reached simplified (:func:`simplest`)."""
    out = list(items)
    for i, st in enumerate(out):
        if isinstance(st, c_ast.Label):
            return out
        if isinstance(st, c_ast.If) and q.reads(st.cond) == {v}:
            cond = simplest(st.cond, v, t, xs)
            if cond is not None:
                st = out[i] = c_ast.If(cond, st.iftrue, st.iffalse, st.coord)
        if v in writes([st]) or labels([st]):
            return out
        if children(st):
            out[i] = rebuild(st, [_arm(sub, v, t, xs) for sub in children(st)])
    return out


def simplest(cond, v, t, xs):
    """The comparison ``v OP k`` of fewer nodes than ``cond``, a test of byte ``v`` (type
    ``t``) alone, agreeing with it at each of ``xs`` in every model: one agreeing at every
    value of ``t`` first, then ranked by :func:`~wayward_eagle.c.refine.bound` with
    ``cond``'s operator kept where it can be;
    None when there is none or ``cond`` holds at all of ``xs`` or at none."""
    if q.calls(cond) or q.writes(cond):
        return None
    every = _values(t)
    everywhere = truth(cond, v, t, every)
    want = truth(cond, v, t, xs) if everywhere is None else [everywhere[x - every[0]] for x in xs]
    if want is None or all(want) or not any(want):
        return None
    size = sum(1 for _ in q.walk(cond))
    consts = literals(cond)
    like = cond.op if isinstance(cond, c_ast.BinaryOp) else None
    found = []
    for op, k in _agreeing(xs, want, every):
        exact = everywhere is not None and _agrees(COMPARE[op], k, every, everywhere)
        found.append(((not exact, bound(op, k, consts, like=like)), op, k))
    for _, op, k in sorted(found):
        got = c_ast.BinaryOp(op, c_ast.ID(v), constant(k))
        if sum(1 for _ in q.walk(got)) < size and truth(got, v, t, xs) == want:
            return got
    return None


def _agreeing(xs, want, every):
    """``(op, k)`` of each comparison ``x OP k``, ``k`` one of ``every``, holding at each of
    ``xs`` as ``want`` says."""
    return [(op, k) for op, f in COMPARE.items() for k in every if _agrees(f, k, xs, want)]


def _agrees(f, k, xs, want):
    """Whether ``f(x, k)`` is ``want``'s entry at each of ``xs``."""
    return all(f(x, k) == w for x, w in zip(xs, want))
