"""Forward gotos by a separating test: the values each byte can hold where a path through an
``if`` statement ends, followed through its conditions and stores, so that a test of one
byte true on every path falling off the ``if`` and false on every path ending in a ``goto``
can guard the statements the ``goto`` skips (docs/rewrites.md)."""

from __future__ import annotations

import copy

import numpy as np
from pycparser import c_ast

from . import query as q
from .ints import MODELS, truth, type_of, value
from .stmt import arms, block, is_fallthrough, labels, negate

#: The most paths through one ``if`` statement followed.
PATHS = 64

_VALUES = np.arange(256)
_ALL = np.ones(256, dtype=bool)
_NAME = "__byte"


class _Held(ValueError):
    """A statement the paths are not followed through, or too many paths."""


def _never(_st):
    return False


def separating(st, name, types, context=(None, _never, frozenset())):
    """The test of one byte true where each path through ``if`` statement ``st`` falls off
    its end and false where each ending in ``goto name`` does, or None. ``types``: the locals;
    ``context``: file-scope declarators, whether a statement never returns, and the callees
    that store nothing (any other call may store to any memory)."""
    walk = _Paths(types, *context)
    if labels([st]):
        return None
    try:
        ends = list(walk.ends([st], {}, name))
    except _Held:
        return None
    jumps = [s for kind, s in ends if kind == "goto"]
    falls = [s for kind, s in ends if kind == "fall"]
    if not jumps or not falls:
        return None
    for cond in _atoms(st):
        got = walk.single(cond)
        held = None if got is None else _held(cond, got[0][0], got[1])
        if held is None:
            continue
        k = got[0][0]
        on = {_verdict(held, s.get(k, _ALL)) for s in jumps}
        off = {_verdict(held, s.get(k, _ALL)) for s in falls}
        if on == {True} and off == {False}:
            return negate(copy.deepcopy(cond))
        if on == {False} and off == {True}:
            return copy.deepcopy(cond)
    for k, (node, t) in walk.seen.items():
        if all(k in s for s in jumps + falls):
            on = np.logical_or.reduce([s[k] for s in jumps])
            off = np.logical_or.reduce([s[k] for s in falls])
            if not (on & off).any():
                return _parted(node, t, on, off)
    return None


def _parted(node, t, on, off):
    """A test of byte ``node`` (of :class:`Int` ``t``) true at each value of ``off`` and false
    at each of ``on``, the two disjoint: ``!=`` or ``==`` one value, else a bound."""
    order = _VALUES - 256 * (t.signed & (_VALUES > 127))
    yes, no = np.sort(order[off]), np.sort(order[on])
    if no.size == 1:
        return c_ast.BinaryOp("!=", copy.deepcopy(node), _constant(no[0]))
    if yes.size == 1:
        return c_ast.BinaryOp("==", copy.deepcopy(node), _constant(yes[0]))
    if yes[-1] < no[0]:
        return c_ast.BinaryOp("<", copy.deepcopy(node), _constant(no[0]))
    if yes[0] > no[-1]:
        return c_ast.BinaryOp(">", copy.deepcopy(node), _constant(no[-1]))
    return None


def _constant(x):
    """The literal ``x``: hexadecimal past 9, a negative one negated."""
    x = int(x)
    text = str(abs(x)) if abs(x) < 10 else f"0x{abs(x):X}"
    lit = c_ast.Constant("int", text)
    return c_ast.UnaryOp("-", lit) if x < 0 else lit


def _verdict(held, values):
    """True when ``held`` holds at each of ``values``, False when at none, else None."""
    got = held[values]
    if got.all():
        return True
    return False if not got.any() else None


def _atoms(st):
    """The comparisons and plain tests in the conditions of ``if`` statement ``st`` and the
    ``if`` statements nested in it."""
    out = []
    for n in q.walk(st):
        if isinstance(n, c_ast.If):
            out += _split(n.cond)
    return out


def _split(e):
    if isinstance(e, c_ast.BinaryOp) and e.op in ("&&", "||"):
        return _split(e.left) + _split(e.right)
    if isinstance(e, c_ast.UnaryOp) and e.op == "!":
        return _split(e.expr)
    return [e]


def _held(cond, k, t):
    """Whether ``cond`` holds with the byte keyed ``k`` (of :class:`Int` ``t``) at each bit
    pattern: a boolean array, or None."""
    xs = [x - 256 if t.signed and x > 127 else x for x in range(256)]
    got = truth(_swap(cond, k), _NAME, t, xs)
    return None if got is None else np.array(got, dtype=bool)


def _swap(e, k):
    """Expression ``e`` with each subtree keyed ``k`` the variable :data:`_NAME`."""
    if q.key(e) == k:
        return c_ast.ID(_NAME)
    e = copy.copy(e)
    for attr in e.__slots__:
        sub = getattr(e, attr, None)
        if isinstance(sub, c_ast.Node):
            setattr(e, attr, _swap(sub, k))
        elif isinstance(sub, list):
            setattr(e, attr, [_swap(x, k) if isinstance(x, c_ast.Node) else x for x in sub])
    return e


class _Paths:
    """Paths through statements, each with the values its bytes can hold."""

    def __init__(self, types, outer, stops, readers):
        self.types, self.outer, self.stops, self.readers = types, outer, stops, readers
        self.count, self.seen = 0, {}

    def byte(self, n):
        """``(key, Int)`` when ``n`` is a byte this follows: a local byte, or an element of a
        file-scope byte array subscripted by locals and constants alone; else None."""
        if isinstance(n, c_ast.ID):
            tree = self.types.get(n.name)
        elif (
            isinstance(n, c_ast.ArrayRef)
            and isinstance(n.name, c_ast.ID)
            and isinstance((self.outer or {}).get(n.name.name), c_ast.ArrayDecl)
            and not q.calls(n.subscript)
            and q.reads(n.subscript) <= set(self.types)
        ):
            tree = self.outer[n.name.name].type
        else:
            return None
        got = {type_of(tree, b) for b in MODELS}
        if len(got) != 1 or "volatile" in (getattr(tree, "quals", None) or ()):
            return None
        t = got.pop()
        if t is None or t.bits != 8:
            return None
        self.seen.setdefault(q.key(n), (n, t))
        return q.key(n), t

    def single(self, e):
        """``((key, node), Int)`` of the one byte expression ``e`` reads, when it reads that
        alone and calls and stores nothing; else None."""
        if q.calls(e) or any(isinstance(n, c_ast.Assignment) for n in q.walk(e)):
            return None
        found, todo = {}, [e]
        while todo:
            n = todo.pop()
            if n is None or isinstance(n, q.TYPES):
                continue
            if isinstance(n, c_ast.UnaryOp) and n.op in ("++", "--", "p++", "p--", "&"):
                return None
            if isinstance(n, (c_ast.ID, c_ast.ArrayRef)):
                got = self.byte(n)
                if got is None:
                    return None
                found[got[0]] = ((got[0], n), got[1])
                continue
            todo += q.kids(n)
        return next(iter(found.values())) if len(found) == 1 else None

    def ends(self, items, state, name):
        """``(kind, state)`` of each path through ``items`` from ``state`` (``{key: values}``):
        ``goto`` ending in ``goto name``, ``fall`` falling off their end, ``break`` leaving
        by ``break``; paths leaving otherwise, or that no values reach, left out."""
        for i, st in enumerate(items):
            if isinstance(st, c_ast.Goto):
                if st.name == name:
                    yield self._path("goto", state)
                return
            if isinstance(st, c_ast.Break):
                yield "break", state
                return
            if isinstance(st, (c_ast.Return, c_ast.Continue)) or self.stops(st):
                return
            if isinstance(st, (c_ast.If, c_ast.Switch)):
                for kind, s in self._branches(st, self._effects(st.cond, state), name):
                    if kind == "fall":
                        yield from self.ends(items[i + 1 :], s, name)
                    else:
                        yield kind, s
                return
            state = self._step(st, state)
        yield self._path("fall", state)

    def _branches(self, st, state, name):
        """``(kind, state)`` of each path through the ``if`` or ``switch`` ``st``, a
        ``break`` out of a ``switch`` falling off it."""
        if isinstance(st, c_ast.If):
            for arm, sure in ((st.iftrue, True), (st.iffalse, False)):
                got = self._assume(st.cond, sure, state)
                yield from self.ends(block(arm), got, name) if got is not None else ()
            return
        everything = [c for chain, _ in arms(st) for c in chain if isinstance(c, c_ast.Case)]
        for chain, body in arms(st):
            if body and is_fallthrough(body[-1]):
                raise _Held(st)
            tests = [_equal(st.cond, c.expr) for c in chain if isinstance(c, c_ast.Case)]
            if any(isinstance(c, c_ast.Default) for c in chain):
                tests.append(_none_of(st.cond, everything))
            got = self._assume(_any(tests), True, state) if tests else None
            for kind, s in self.ends(body, got, name) if got is not None else ():
                yield ("fall" if kind == "break" else kind), s

    def _path(self, kind, state):
        self.count += 1
        if self.count > PATHS:
            raise _Held(kind)
        return kind, state

    def _step(self, st, state):
        """``state`` after statement ``st``."""
        if isinstance(st, c_ast.EmptyStatement):
            return state
        if isinstance(st, c_ast.Decl) and isinstance(st.type, c_ast.TypeDecl):
            return state if st.init is None else self._store(c_ast.ID(st.name), st.init, state)
        if isinstance(st, c_ast.Assignment):
            rhs = st.rvalue
            if st.op != "=":
                rhs = c_ast.BinaryOp(st.op[:-1], st.lvalue, st.rvalue)
            return self._store(st.lvalue, rhs, state)
        if isinstance(st, c_ast.UnaryOp) and st.op in ("++", "--", "p++", "p--"):
            one = c_ast.Constant("int", "1")
            return self._store(st.expr, c_ast.BinaryOp(st.op[-1], st.expr, one), state)
        if isinstance(st, c_ast.FuncCall):
            return self._effects(st, state)
        raise _Held(st)

    def _effects(self, e, state):
        """``state`` after the calls in expression ``e``: memory forgotten unless each call
        is of :attr:`readers`; a store in ``e`` holds."""
        if any(isinstance(n, c_ast.Assignment) for n in q.walk(e)) or q.writes(e):
            raise _Held(e)
        if all(q.callee(c) in self.readers for c in q.calls(e)):
            return state
        return {k: v for k, v in state.items() if _local(k)}

    def _store(self, target, rhs, state):
        """``state`` after ``target = rhs``."""
        state = self._effects(rhs, state)
        got = self.byte(target)
        new = self._image(rhs, state, got[1]) if got is not None else None
        if isinstance(target, c_ast.ID):
            state = {k: v for k, v in state.items() if not _mentions(k, target.name)}
        elif isinstance(target, c_ast.ArrayRef):
            state = {k: v for k, v in state.items() if _local(k)}
        else:
            raise _Held(target)
        if new is not None:
            state[got[0]] = new
        return state

    def _image(self, rhs, state, t):
        """The values ``rhs`` can give, stored to a byte of :class:`Int` ``t``, or None."""
        if not any(isinstance(n, (c_ast.ID, c_ast.ArrayRef)) for n in q.walk(rhs)):
            return _image_of(rhs, {}, t, [None])
        got = self.single(rhs)
        if got is None:
            return None
        (k, _), u = got
        xs = [int(x) - 256 if u.signed and x > 127 else int(x) for x in _VALUES[state.get(k, _ALL)]]
        return _image_of(_swap(rhs, k), u, t, xs)

    def _assume(self, cond, sure, state):
        """``state`` where ``cond`` is ``sure``, or None when no values reach there."""
        if isinstance(cond, c_ast.BinaryOp) and cond.op == ("&&" if sure else "||"):
            got = self._assume(cond.left, sure, state)
            return None if got is None else self._assume(cond.right, sure, got)
        if isinstance(cond, c_ast.UnaryOp) and cond.op == "!":
            return self._assume(cond.expr, not sure, state)
        got = self.single(cond)
        held = None if got is None else _held(cond, got[0][0], got[1])
        if held is None:
            return state
        k = got[0][0]
        values = state.get(k, _ALL) & (held if sure else ~held)
        return {**state, k: values} if values.any() else None


def _equal(e, x):
    return c_ast.BinaryOp("==", e, x)


def _none_of(e, cases):
    """The test that ``e`` equals none of the ``case`` labels ``cases``."""
    out = c_ast.Constant("int", "1")
    for c in cases:
        out = c_ast.BinaryOp("&&", out, c_ast.BinaryOp("!=", e, c.expr))
    return out


def _any(tests):
    out = tests[0]
    for t in tests[1:]:
        out = c_ast.BinaryOp("||", out, t)
    return out


def _image_of(e, u, t, xs):
    """The bit patterns of ``e`` stored to :class:`Int` ``t``, :data:`_NAME` (of :class:`Int`
    ``u``) at each of ``xs`` (``[None]``: ``e`` reads nothing), or None."""
    out = np.zeros(256, dtype=bool)
    for x in xs:
        env = {} if x is None else {_NAME: (x, u)}
        got = [value(e, env, b) for b in MODELS]
        stored = {None if v is None else t.wrap(v[0]) & 0xFF for v in got}
        if len(stored) != 1 or None in stored:
            return None
        out[stored.pop()] = True
    return out


def _local(k):
    """Whether key ``k`` is of a plain variable."""
    return k[0] == "ID"


def _mentions(k, name):
    """Whether key ``k`` mentions the variable ``name``."""
    if isinstance(k, tuple):
        return any(_mentions(x, name) for x in k)
    return k == name
