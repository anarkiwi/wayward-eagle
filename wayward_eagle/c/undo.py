"""A store undone straight after a join: an ``if`` one arm of which ends in ``L = L + k``,
followed by ``L = L - k``, has both go, the undo at the end of each other arm control falls
off (docs/rewrites.md)."""

from __future__ import annotations

import copy

from pycparser import c_ast

from . import query as q
from .ints import MODELS, literal, type_of
from .stmt import block, braced, ends_in_jump, mapped, negate, pure


def undone(items, types, outer=None):
    """``items`` with each ``if`` followed by a statement undoing a :func:`step` ending one of
    its arms (on an unsigned, non-``volatile`` object: :func:`safe`) rid of both, the undo
    put at the end of each other arm falling off its end, at every depth; ``types``: the
    locals' type trees, ``outer``: file-scope declarators (``{name: declarator}``) or None."""
    known = {**(outer or {}), **types}
    out = []
    for st in mapped(items, lambda sub: undone(sub, types, outer)):
        got = _cancelled(out[-1], st, known) if out and isinstance(out[-1], c_ast.If) else None
        if got is None:
            out.append(st)
        else:
            out[-1:] = got
    return out


def _cancelled(st, after, known):
    """The statements of ``st`` (an ``if``) with ``after`` moved into its arms
    (:func:`undone`): its condition negated when that leaves only the ``else`` arm, none when
    it leaves no arm and a pure condition; else None."""
    undo = step(after)
    if undo is None or not safe(undo[0], known):
        return None
    arms = [block(st.iftrue), block(st.iffalse)]
    ends = [step(arm[-1]) if arm else None for arm in arms]
    hits = [e is not None and q.equal(e[0], undo[0]) and e[1] == -undo[1] for e in ends]
    if not any(hits):
        return None
    new, used = [], False
    for arm, hit in zip(arms, hits):
        if hit or ends_in_jump(arm):
            new.append(arm[:-1] if hit else arm)
        else:
            new.append([*arm, copy.deepcopy(after) if used else after])
            used = True
    if not new[0] and new[1]:
        return [c_ast.If(negate(st.cond), braced(new[1]), braced([]), st.coord)]
    if not new[0] and pure(st.cond):
        return []
    return [c_ast.If(st.cond, braced(new[0]), braced(new[1]), st.coord)]


def step(st):
    """``(L, d)`` when statement ``st`` adds the integer constant ``d`` to lvalue ``L``:
    ``L = L + k``, ``L = k + L``, ``L = L - k``, ``L += k``, ``L -= k``, ``++L``, ``L++``,
    ``--L``, ``L--``; else None."""
    if isinstance(st, c_ast.UnaryOp) and st.op in q.INC_DEC:
        return st.expr, 1 if "+" in st.op else -1
    if not isinstance(st, c_ast.Assignment):
        return None
    if st.op in ("+=", "-="):
        k = _constant(st.rvalue)
        return None if k is None else (st.lvalue, k if st.op == "+=" else -k)
    e = st.rvalue
    if st.op != "=" or not isinstance(e, c_ast.BinaryOp) or e.op not in ("+", "-"):
        return None
    pairs = [(e.left, e.right)] + ([(e.right, e.left)] if e.op == "+" else [])
    for lv, kn in pairs:
        k = _constant(kn)
        if k is not None and q.equal(lv, st.lvalue):
            return st.lvalue, k if e.op == "+" else -k
    return None


def _constant(e):
    """The value of integer literal ``e``, the same in both data models, else None."""
    if not isinstance(e, c_ast.Constant):
        return None
    vals = {None if g is None else g[0] for g in (literal(e, b) for b in MODELS)}
    return vals.pop() if len(vals) == 1 else None


def safe(lv, known):
    """Whether lvalue ``lv`` is a variable of an unsigned integer type, or an element of an
    array of one indexed by expressions of other variables and constants, each name in it
    declared (``known``: ``{name: type tree}``) and none ``volatile``."""
    tree = _declared(lv, known)
    names = [n.name for n in q.walk(lv) if isinstance(n, c_ast.ID)]
    if tree is None or any(_volatile(known.get(n)) for n in names):
        return False
    return all((t := type_of(tree, b)) is not None and not t.signed for b in MODELS)


def _declared(lv, known):
    """The type tree of the object lvalue ``lv`` (a variable, or an array element of one
    with pure indexes not reading the array) is, else None."""
    if isinstance(lv, c_ast.ID):
        return known.get(lv.name)
    if not isinstance(lv, c_ast.ArrayRef) or not pure(lv.subscript):
        return None
    base = _declared(lv.name, known)
    if not isinstance(base, c_ast.ArrayDecl) or _base(lv) in q.reads(lv.subscript):
        return None
    return base.type


def _base(lv):
    """The name of the array lvalue ``lv`` is an element of."""
    while isinstance(lv, c_ast.ArrayRef):
        lv = lv.name
    return lv.name


def _volatile(tree):
    """Whether type tree ``tree`` is unknown (None) or ``volatile`` anywhere in it."""
    if tree is None:
        return True
    return any(
        "volatile" in [*(getattr(n, "quals", None) or ()), *(getattr(n, "dim_quals", None) or ())]
        for n in q.walk(tree)
    )
