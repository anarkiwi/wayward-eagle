"""Blocks of a function extracted into functions of their own while it is too complex or
too long (:func:`extracted`), and the ends of functions and loop bodies left by one arm first
(:func:`ending`); docs/rewrites.md."""

from __future__ import annotations

import copy
from collections import Counter
from itertools import count
from typing import Callable, NamedTuple

from pycparser import c_ast

from . import query as q
from . import volatiles
from .listflow import Graph
from .stmt import (
    always,
    apart,
    block,
    call,
    children,
    cost,
    ends_in_jump,
    gotos,
    iff,
    is_fallthrough,
    is_jump,
    labels,
    mentions,
    names_in,
    negate,
    nested,
    order,
    settled,
    returning,
    size,
    swap,
    voided,
    targets,
    writes,
)

#: The cognitive complexity above which nested blocks are extracted (SonarQube's default).
THRESHOLD = 25
#: The statements (a printed page) above which each block saving complexity is cut regardless.
SIZE = 60
#: What a function returning an exit code returns (:class:`Piece`).
STATUS = "status"


class Piece(NamedTuple):
    """A function of the rewritten C: its name, parameters, statements and what it returns
    (None nothing, :data:`STATUS` an exit code, else the variable it names)."""

    name: str
    args: list
    items: list
    ret: str | None = None


#: The jump each kind of exit from a block takes.
JUMPS = {"return": returning, "break": c_ast.Break, "continue": c_ast.Continue}


class At(NamedTuple):
    """Where a statement is in the block being judged: the loops and ``switch`` statements
    around it inside the block, which statements are calls that never return, and whether
    the block's function returns exit codes, each ``return`` of a constant an exit of its own."""

    noreturn: Callable
    loops: int = 0
    switches: int = 0
    codes: bool = False

    def into(self, st):
        """Where the statements nested in ``st`` are."""
        return At(
            self.noreturn,
            self.loops + isinstance(st, q.LOOPS),
            self.switches + isinstance(st, c_ast.Switch),
            self.codes,
        )


def _kind(st, k, items, at):
    """The kind of exit jump ``st`` (statement ``k`` of ``items``) takes out of the block,
    ``"stay"`` for none, None for a fall into the next case, which no extraction carries."""
    if is_fallthrough(st):
        return None
    if isinstance(st, c_ast.Return):
        if k and at.noreturn(items[k - 1]):
            return "stay"
        if at.codes and isinstance(st.expr, c_ast.Constant):
            return ("return", st.expr.value)
        return "return"
    if isinstance(st, c_ast.Break) and not at.loops + at.switches:
        return "break"
    return "continue" if isinstance(st, c_ast.Continue) and not at.loops else "stay"


def _kinds(items, at):
    """The kinds of exit control leaves ``items`` by other than their end (``return``,
    ``break``, ``continue``), or None when it may fall into the next case."""
    out = set()
    for k, st in enumerate(items):
        if is_jump(st):
            got = {_kind(st, k, items, at)}
        else:
            got = set()
            for sub in children(st):
                inner = _kinds(sub, at.into(st))
                if inner is None:
                    return None
                got |= inner
        if None in got:
            return None
        out |= got
    return out - {"stay"}


def _recode(items, codes, end, at):
    """``items`` with each exit of a kind in ``codes`` returning its code (``end()`` for
    None), and each other return (one after a call that never returns) ``end()``."""
    out = []
    for k, st in enumerate(items):
        if is_jump(st):
            kind = _kind(st, k, items, at)
            if kind in codes:
                st = end() if codes[kind] is None else returning(codes[kind])
            elif isinstance(st, c_ast.Return):
                st = end()
        else:
            st = nested(st, lambda sub, inner=at.into(st): _recode(sub, codes, end, inner))
        out.append(st)
    return out


def _blocks(items, depth=0, same=frozenset()):
    """``(block, depth, same)`` of each statement list nested in ``items`` at the nesting of
    its statements, ``same`` the kinds of exit that go where falling off its end does
    (``continue`` from a loop body, ``break`` from a case body, an arm ending ``items``)."""
    for k, st in enumerate(items):
        if isinstance(st, q.LOOPS):
            inner = frozenset({"continue"})
        elif isinstance(st, c_ast.Switch):
            inner = frozenset({"break"})
        else:
            inner = same if k == len(items) - 1 else frozenset()
        for sub in children(st):
            yield sub, depth + 1, inner
            yield from _blocks(sub, depth + 1, inner)


def _end(ret):
    """A fresh jump ending a function that returns ``ret`` (:class:`Piece`)."""
    if ret is None:
        return returning()
    return returning(0 if ret == STATUS else ret)


def _jump(kind):
    """The jump taking exit ``kind``: a ``("return", code)`` of a function returning exit
    codes returns that code."""
    return returning(kind[1]) if isinstance(kind, tuple) else JUMPS[kind]()


def _site(xname, site, codes):
    """``(call site, status variable)`` of extracted function ``xname`` (its call ``site``)
    returning exit ``codes`` (``{kind: code}``): one test of the call for one exit, else the
    status in ``NAME_k`` and a test per exit."""
    if len(codes) == 1:
        (kind,) = codes
        return [iff(site, [_jump(kind)])], None
    tmp = f"{xname}_k"
    tests = [
        iff(c_ast.BinaryOp("==", c_ast.ID(tmp), c_ast.Constant("int", str(c))), [_jump(kind)])
        for kind, c in codes.items()
    ]
    return [c_ast.Assignment("=", c_ast.ID(tmp), site), *tests], tmp


class Rest(NamedTuple):
    """What an extraction asks of the statements around its block: the variables they
    mention, the labels their gotos jump to, and the control flow graph of the whole."""

    names: set
    outside: set
    graph: Graph | None = None

    @classmethod
    def of(cls, items):
        """The :class:`Rest` that statements ``items`` are."""
        return cls(names_in(items), targets(items))


def _extraction(xname, chunk, rest, fn, same=frozenset()):  # pylint: disable=too-many-locals
    """``(call site, piece, status variable)`` of extracting ``chunk`` to ``xname`` from a
    function whose other statements are ``rest`` (:class:`Rest`, or the statements), or None:
    a goto crosses its edge, it falls into the next case, returns a value, or sets two
    variables live on leaving it, or one and leaves early to elsewhere than its end."""
    rest = rest if isinstance(rest, Rest) else Rest.of(rest)
    at = At(fn.noreturn, codes=fn.status)
    kinds = _kinds(chunk, at)
    used = rest.names if rest.graph is None else rest.graph.leaving(chunk)
    outs = sorted(writes(chunk) & used & fn.local)
    outside = rest.outside
    if kinds is None or labels(chunk) & outside or targets(chunk) - labels(chunk):
        return None
    if fn.status and not outs and _returns(kinds) and ends_in_jump(chunk, fn.noreturn):
        return _passed(xname, chunk, rest.names, fn)
    kinds -= same
    if "return" in kinds and not fn.void:
        return None
    if (kinds and outs) or len(outs) > 1:
        return None
    ret = outs[0] if outs else STATUS
    codes = {kind: c for c, kind in enumerate(sorted(kinds, key=str), 1)}
    if not kinds and not outs:
        body, ret = _recode(chunk, dict.fromkeys(same), returning, at), None
    else:
        body = _recode(chunk, {**dict.fromkeys(same), **codes}, _ender(ret), at)
        body = body if ends_in_jump(body) else [*body, _end(ret)]
    taken = always(body, codes, fn.noreturn) if not outs else None
    if taken is not None:
        body, ret = voided(body), None
    inputs = _inputs(body, rest.names, fn)
    if volatiles.passes([*inputs, *outs]):
        return None
    site, piece = call(xname, inputs), Piece(xname, inputs, body, ret)
    if outs:
        got, tmp = [c_ast.Assignment("=", c_ast.ID(ret), site)], None
    elif taken is not None:
        got, tmp = [site, _jump(taken)], None
    elif not kinds:
        got, tmp = [site], None
    else:
        got, tmp = _site(xname, site, codes)
    return got, piece, tmp


def _returns(kinds):
    """Whether exit ``kinds`` are all returns."""
    return all(isinstance(k, tuple) or k == "return" for k in kinds)


def _inputs(body, rest, fn):
    """The parameters of a piece of statements ``body``: the variables live into it that
    the rest of its function (the variables ``rest``) or the function's parameters mention."""
    shared = names_in(body) & (rest | set(fn.params)) & fn.local
    return sorted(shared & Graph(body, fn.noreturn).live_in(), key=order)


def _passed(xname, chunk, rest, fn):
    """The extraction of ``chunk`` of a function returning exit codes (the rest of it
    mentioning the variables ``rest``), every path of which returns one: ``return xname(..);``,
    the piece returning the same codes."""
    inputs = _inputs(chunk, rest, fn)
    if volatiles.passes(inputs):
        return None
    piece = Piece(xname, inputs, copy.deepcopy(chunk), STATUS)
    return [c_ast.Return(call(xname, inputs))], piece, None


def _best(name, items, fn):
    """``(block, extraction)`` of the nested block of ``items`` whose extraction
    (:func:`_extraction`) saves the most cognitive complexity, its call site counted, the
    first of those saving as much, or None when none saves any. A piece costs what its block
    does at depth 0, so a block saves at most what its depth adds: the blocks are tried from
    the most that may be saved down to what one saves."""
    blocks = list(_blocks(items, 0, frozenset({"return"} if fn.void else ())))
    most = [cost(chunk, depth) - cost(chunk) for chunk, depth, _ in blocks]
    seen, uses = Counter(id(chunk) for chunk, _, _ in blocks), (mentions(items), gotos(items))
    graph, best = None, ((0, 0), None)
    for k in sorted(range(len(blocks)), key=lambda k: -most[k]):
        if (most[k], -k) <= best[0]:
            break
        chunk, depth, _ = blocks[k]
        graph = graph or Graph(items, fn.noreturn)
        if seen[id(chunk)] == 1:
            rest = Rest(set(uses[0] - mentions(chunk)), set(uses[1] - gotos(chunk)), graph)
        else:
            rest = Rest.of(apart(items, chunk, []))._replace(graph=graph)
        got = _extraction(name, chunk, rest, fn, blocks[k][2])
        if got is not None:
            saved = cost(chunk, depth) - cost(got[1].items) - cost(got[0], depth), -k
            if saved > best[0]:
                best = saved, (chunk, got)
    return best[1]


def extracted(name, args, items, fn, ret=None):  # pylint: disable=too-many-locals
    """``([Piece], status variables)`` of function ``name`` (parameters ``args``, returning
    ``ret``) and the functions extracted from it: while above :data:`THRESHOLD`, and for one
    longer than :data:`SIZE` while one saves any, the block :func:`_best` picks becomes
    ``NAME_xK`` and its call; each in turn."""
    out, temps, k = [], set(), 0
    fn = fn._replace(void=ret is None, params=args, status=ret == STATUS)
    long = size(items) > SIZE
    while long or cost(items) > THRESHOLD:
        k = next(j for j in count(k + 1) if f"{name}_x{j}" not in fn.taken)
        best = _best(f"{name}_x{k}", items, fn)
        if best is None:
            break
        chunk, (site, piece, tmp) = best
        items = swap(items, chunk, site)
        inner, more = extracted(
            piece.name, piece.args, ending(piece.items, _ender(piece.ret)), fn, piece.ret
        )
        out += inner
        temps |= more | ({tmp} - {None})
    return [Piece(name, args, items, ret), *out], temps


def _ender(ret):
    """A maker of the jump ending a function returning ``ret``."""
    return lambda: _end(ret)


def _exits(items, i, jump):
    """The rewrites of ``if`` statement ``i`` of ``items`` that leave by ``jump()`` first."""
    st, last = items[i], i == len(items) - 1
    then, els = block(st.iftrue), block(st.iffalse)
    if last:
        pairs = [(els, then, True), (then, els, False)]
    elif not els and ends_in_jump(then):
        pairs = [(items[i + 1 :], then, True)]
    else:
        return []
    out = []
    for first, rest, flip in pairs:
        first = first if ends_in_jump(first) else [*first, jump()]
        out.append(([*items[:i], iff(negate(st.cond) if flip else st.cond, first)], rest))
    return out


def ending(items, jump, depth=0):
    """``items`` ending a function or loop body at nesting ``depth`` (``jump()`` its
    ``return`` or ``continue``), each ``if`` ending this level either way leaving first by
    one arm and the other after it, wherever that lowers the cost (:func:`cost`) once the
    statements moved up end the level in turn; each rewrite lowers it, so they end."""

    def once(items):
        low, best = cost(items, depth), None
        for i in range(len(items) - 1, -1, -1):
            for head, rest in _exits(items, i, jump) if isinstance(items[i], c_ast.If) else ():
                got = [*head, *ending(rest, jump, depth)]
                c = cost(got, depth)
                if c < low:
                    low, best = c, got
        return best

    return settled(once, items)
