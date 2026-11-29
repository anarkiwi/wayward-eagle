"""Stores folded into a condition with the comma operator as statements: an ``if`` with no
``else`` testing ``A && (S, B)``, or ``!(A || (S, B))``, runs ``S`` under ``A`` as
statements and tests ``B`` after them (docs/rewrites.md)."""

from __future__ import annotations

from pycparser import c_ast

from .stmt import block, braced, children, negate, rebuild


def split(items):
    """``items`` with each ``if`` with no ``else`` whose condition is ``A && (S, B)`` (or
    ``!(A || (S, B))``, ``A && !(S, B)``: :func:`parts`) as ``if (A) { S; if (B) T }``, at
    every depth."""
    out = []
    for st in items:
        if children(st):
            st = rebuild(st, [split(sub) for sub in children(st)])
        out += _split(st)
    return out


def _split(st):
    """The statements of ``st`` with its condition split (:func:`split`), else ``[st]``."""
    if not isinstance(st, c_ast.If) or block(st.iffalse):
        return [st]
    got = parts(st.cond)
    if got is None:
        return [st]
    first, steps, last = got
    inner = _split(c_ast.If(last, st.iftrue, braced([]), st.coord))
    return _split(c_ast.If(first, braced([*steps, *inner]), braced([]), st.coord))


def parts(cond):
    """``(A, [S...], B)`` when condition ``cond`` holds exactly when ``A`` does and then,
    after the expressions ``S`` are evaluated in order, ``B`` does, each evaluated as
    ``cond`` evaluates it: ``A && (S, B)``, ``A && !(S, B)``, ``!(A || (S, B))`` or
    ``!(A || !(S, B))`` (``B`` negated where the comma is); else None."""
    flip = False
    if isinstance(cond, c_ast.UnaryOp) and cond.op == "!":
        inner = cond.expr
        if not (isinstance(inner, c_ast.BinaryOp) and inner.op == "||"):
            return None
        first, rest, flip = negate(inner.left), inner.right, True
    elif isinstance(cond, c_ast.BinaryOp) and cond.op == "&&":
        first, rest = cond.left, cond.right
    else:
        return None
    if isinstance(rest, c_ast.UnaryOp) and rest.op == "!":
        rest, flip = rest.expr, not flip
    if not isinstance(rest, c_ast.ExprList) or len(rest.exprs) < 2:
        return None
    *steps, last = rest.exprs
    return first, steps, negate(last) if flip else last
