"""Rewrites of a C function (a ``c_ast.FuncDef``) that lower its cognitive complexity and keep
what it does: sections, tails, early exits, flattened arms and extracted blocks
(docs/rewrites.md), over the statement lists of :mod:`wayward_eagle.c.stmt`."""

from __future__ import annotations

import contextvars
import copy
import re
from collections import Counter
from functools import partial
from typing import Callable, NamedTuple

from pycparser import c_ast

from . import query as q
from . import volatiles
from .carry import carried
from .consts import specialised
from .derive import derivable, derived
from .naming import named
from .recut import recut as cut_again
from .lockstep import lockstepped
from .extract import STATUS, At, Piece, _extraction, _kinds, ending, extracted
from .finish import finished
from .fold import folded
from .front import Opaque
from .listflow import Graph, unpassed
from .outline import outlined
from .refine import INT8, Rotation, refined
from .shifts import definition, helpers, is_helper
from .stmt import (
    LABELS,
    arms,
    assigned,
    assigned_first,
    block,
    braced,
    call,
    children,
    cost,
    ends_in_jump,
    first_of,
    fresh,
    gotos,
    iff,
    is_goto,
    is_site,
    labels,
    names_in,
    negate,
    nested,
    never,
    order,
    own,
    printed_else,
    rebuild,
    returning,
    settled,
    size,
    spliced,
    swap,
    unelsed,
    targets,
)


class Function(NamedTuple):
    """What the rewrites know of a C function: its parameters, its other variables, whether
    it returns nothing, whether a statement is a call that never returns, the names its
    pieces may not take, and whether it returns an exit code (:data:`STATUS`)."""

    params: list
    local: set
    void: bool
    noreturn: Callable = never
    taken: frozenset = frozenset()
    status: bool = False


def sections(items, local, stops=never):
    """``[(label, items)]`` of a function body cut at each top-level label no variable of
    ``local`` is used across, no goto crosses but into it from before, and that no return
    before it (but one after a call ``stops`` holds) skips: each section a function of its
    own (the label ending the section before it, none after the last)."""
    out, start = [], 0
    for i, st in enumerate(items):
        if not isinstance(st, c_ast.Label):
            continue
        before, rest, lab = items[start:i], items[i + 1 :], st.name
        shared = names_in(before) & names_in(rest) & local
        kinds = _kinds(before, At(stops))
        if shared or kinds is None or "return" in kinds:
            continue
        if targets(before) & (labels(rest) - {lab}):
            continue
        if targets(rest) & (labels(before) | {lab}):
            continue
        out.append((lab, before))
        start = i + 1
    return out + [(None, items[start:])]


def tails(items, local, make, stops=None):
    """``(head, [(label, items, params)])`` of a function body: from its last top-level label
    back, each label nothing after it jumps back before starts a tail taking the variables
    of ``local`` live into it; gotos to later tails and the fall into the
    next are those tails' calls (``make(label, params)``)."""
    out, refs = [], {}
    while True:
        i = next(
            (i for i in range(len(items) - 1, -1, -1) if isinstance(items[i], c_ast.Label)), None
        )
        if i is None:
            return items, out
        before, rest, lab = items[:i], items[i + 1 :], items[i].name
        if targets(rest) & (labels(before) | {lab}) or targets(before) & labels(rest):
            return items, out
        body = calling(rest, {t: make(t, ps) for t, ps in refs.items()})
        if out:
            body = [*body, make(out[0][0], refs[out[0][0]])]
        live = names_in(body) & names_in(before) & local
        params = sorted(live & Graph(body, stops).live_in(), key=order)
        if volatiles.passes(params):
            return items, out
        refs[lab] = params
        out.insert(0, (lab, rest, params))
        items = before


def _cut(body, fn):
    """Whether :func:`reduced` cuts ``body`` of :class:`Function` ``fn`` into sections."""
    return fn.void and not volatiles.passes(set(fn.params) & names_in(body))


def _cuts(body, fn):
    """The labels :func:`reduced` cuts ``body`` of :class:`Function` ``fn`` into sections at."""
    return (
        {lab for lab, _ in sections(body, fn.local, fn.noreturn)} - {None}
        if _cut(body, fn)
        else set()
    )


def weight(pieces):
    """``(gotos, cognitive complexity, statements of the largest)`` of ``pieces``, the first
    two summed."""
    return (
        sum(sum(gotos(p.items).values()) for p in pieces),
        sum(cost(p.items) for p in pieces),
        max((size(p.items) for p in pieces), default=0),
    )


def joins_outlined(body, name, fn):
    """``(body, fn, reduced)`` of function ``name`` with its joins outlined
    (:func:`~.outline.outlined`), the pieces of each outlined join extracted in turn, where
    that leaves its pieces (:func:`reduced`) better by :func:`weight` in one measure and worse
    in none; else of ``body`` and ``fn`` as they are."""
    plain = reduced(body, name, fn)
    new, joins = outlined(body, name, fn, _extraction, frozenset(_cuts(body, fn)))
    if not joins:
        return body, fn, plain
    fn2 = fn._replace(taken=fn.taken | {p.name for p in joins})
    pieces, secs, temps = reduced(new, name, fn2)
    for p in joins:
        got, more = extracted(
            p.name, p.args, p.items, fn2._replace(local=fn2.local | set(fn2.params))
        )
        pieces, temps = [*pieces, *got], temps | more
    was, now = weight(plain[0]), weight(pieces)
    if now == was or any(n > w for n, w in zip(now, was)):
        return body, fn, plain
    return new, fn2, (pieces, secs, temps)


def reduced(body, name, fn):
    """``([Piece], [section name], status variables)`` of the statements ``body`` of C
    function ``name`` (:class:`Function` ``fn``): a function returning nothing cut into
    sections (:func:`sections`, ``NAME_K``, called in turn), then each section's pieces."""
    parts = sections(body, fn.local, fn.noreturn) if _cut(body, fn) else [(None, body)]
    pieces, temps, names = [], set(), []
    for k, (lab, items) in enumerate(parts, 1):
        sec = name if len(parts) == 1 else fresh(f"{name}_{k}", fn.taken)
        got, more = _pieces(sec, returning_at(items, lab) if lab else items, fn)
        pieces += got
        temps |= more
        names.append(sec)
    return pieces, names, temps


def _chain(sec, items, fn):
    """``[(function name, parameters, items)]`` of section ``sec``: its first statements and
    its tails (:func:`tails`, ``SECTION_LABEL``) when it returns nothing, each goto to a
    tail and the fall into the next one its call."""
    params = fn.params

    def make(t, ps):
        return call(fresh(f"{sec}_{t}", fn.taken), params + ps)

    cut = fn.void and not volatiles.passes(set(params) & names_in(items))
    first, links = tails(items, fn.local, make, fn.noreturn) if cut else (items, [])
    calls = {t: make(t, ps) for t, _, ps in links}
    seq = [(sec, params, first), *((q.callee(calls[t]), params + ps, b) for t, b, ps in links)]
    out = []
    for j, (name, args, body) in enumerate(seq):
        body = calling(body, calls)
        if j < len(links) and not ends_in_jump(body):
            body = [*body, calls[links[j][0]]]
        out.append((name, args, body))
    return out


def _pieces(sec, items, fn):
    """``([Piece], status variables)`` of section ``sec``: its chain (:func:`_chain`), each
    function flattened, ended (:func:`guarded`) when it returns nothing, and its nested
    blocks extracted while above :data:`THRESHOLD` (:func:`extracted`, ``PIECE_xK``)."""
    out, temps = [], set()
    local = fn._replace(local=fn.local | set(fn.params))
    for name, args, body in _chain(sec, items, fn):
        body = guarded(flattened(body)) if fn.void else flattened(body)
        got, more = extracted(name, args, body, local, None if fn.void else STATUS)
        out += got
        temps |= more
    return out, temps


def _splice(items, f):
    """``items`` with each statement, nested ones included, replaced by the list ``f``
    gives for it."""
    return spliced(items, lambda _lst, _i, st: f(st))


def calling(items, calls):
    """``items`` with each goto to a label of ``calls`` (``{label: call}``) the call and a
    return."""

    def f(st):
        if is_goto(st) and st.name in calls:
            return [calls[st.name], returning()]
        return [st]

    return _splice(items, f)


def returning_at(items, label):
    """``items`` of a section, each goto to the ``label`` ending it a return."""
    return _splice(items, lambda st: [returning()] if is_goto(st, label) else [st])


def guarded(items):
    """``items`` ending a function that returns nothing (:func:`ending` with ``return``)."""
    return ending(items, returning)


def flattened(items, depth=0):
    """``items`` at nesting ``depth`` with each ``if`` whose ``else`` ends in a jump and whose
    ``then`` does not tested the other way, the jumping arm first, wherever that lowers the
    cost (:func:`cost`), and each loop body ending in an ``if`` continuing first."""
    out = []
    for st in items:
        if isinstance(st, c_ast.If):
            then = flattened(block(st.iftrue), depth + 1)
            els = flattened(block(st.iffalse), depth + 1)
            st = rebuild(st, [then, els])
            if els and ends_in_jump(els) and not ends_in_jump(then):
                alt = [iff(negate(st.cond), els), *then]
                if cost(alt, depth) < cost([st], depth):
                    out += alt
                    continue
        elif isinstance(st, q.LOOPS):
            body = ending(flattened(block(st.stmt), depth + 1), c_ast.Continue, depth + 1)
            st = rebuild(st, [body])
        elif isinstance(st, c_ast.Switch):
            st = nested(st, lambda b: flattened(b, depth + 1))
        out.append(st)
    return out


class Unsupported(ValueError):
    """A function the rewrites leave as it is: one whose locals cannot move between
    functions (static, an array, address taken, one name of two types), or with a
    computed ``goto``."""


def _normal(items, types):  # pylint: disable=too-many-branches
    """``items`` in the form of :mod:`wayward_eagle.c.stmt`, each local declaration an
    assignment (its type in ``types``), braces around plain blocks dropped."""
    out = []
    for st in items:
        if isinstance(st, c_ast.Decl):
            out += _hoist(st, types)
        elif isinstance(st, c_ast.DeclList):
            out += [x for d in st.decls for x in _hoist(d, types)]
        elif isinstance(st, c_ast.Compound):
            out += _normal(block(st), types)
        elif isinstance(st, c_ast.Label):
            out.append(c_ast.Label(st.name, c_ast.EmptyStatement(), st.coord))
            if not isinstance(st.stmt, c_ast.EmptyStatement):
                out += _normal([st.stmt], types)
        elif isinstance(st, c_ast.If):
            then, els = _normal(block(st.iftrue), types), _normal(block(st.iffalse), types)
            out.append(rebuild(st, [then, els]))
        elif isinstance(st, c_ast.For):
            init = st.init
            if isinstance(init, c_ast.DeclList):
                sets = [x for d in init.decls for x in _hoist(d, types)]
                init = sets[0] if len(sets) == 1 else c_ast.ExprList(sets) if sets else None
            loop = c_ast.For(init, st.cond, st.next, None, st.coord)
            out.append(rebuild(loop, [_normal(block(st.stmt), types)]))
        elif isinstance(st, q.LOOPS):
            out.append(rebuild(st, [_normal(block(st.stmt), types)]))
        elif isinstance(st, c_ast.Switch):
            out.append(_switch(st, types))
        elif isinstance(st, LABELS):
            raise Unsupported("a case label outside its switch's body")
        else:
            out.append(st)
    return out


def _switch(st, types):
    """A ``switch`` in the arms form, each arm's statements one ``Compound``, an arm falling
    into the next ending in ``__attribute__((fallthrough))``: falling off an arm's end
    leaves the switch, as :func:`_clean` makes it again with a ``break``."""
    cases, pending = [], []

    def flush():
        if pending:
            cases[-1].stmts[0].block_items += _normal(pending, types)
            pending.clear()

    for x in block(st.stmt):
        if not isinstance(x, LABELS):
            if not cases:
                raise Unsupported("statements before a switch's first label")
            if not cases[-1].stmts:
                cases[-1].stmts = [braced([])]
            pending.append(x)
            continue
        flush()
        stmts = [braced(_normal(list(x.stmts), types))] if x.stmts else []
        if isinstance(x, c_ast.Case):
            cases.append(c_ast.Case(x.expr, stmts, x.coord))
        else:
            cases.append(c_ast.Default(stmts, x.coord))
    flush()
    out = c_ast.Switch(st.cond, braced(cases), st.coord)
    for _, items in arms(out)[:-1]:
        if not ends_in_jump(items):
            items.append(fallthrough())
    return out


def fallthrough():
    """``__attribute__((fallthrough));``"""
    attr = c_ast.AttributeSpecifier([c_ast.Attribute("fallthrough", None, None)])
    return c_ast.AttributedStatement([attr], c_ast.EmptyStatement())


def _hoist(d, types):
    """Local declaration ``d`` recorded in ``types``, as the assignment of its initializer."""
    if d.name is None or isinstance(d.type, c_ast.FuncDecl):
        raise Unsupported("a local type or function declaration")
    if "static" in d.storage or "extern" in d.storage or isinstance(d.type, c_ast.ArrayDecl):
        raise Unsupported(f"{d.name} cannot move between functions")
    tree = copy.deepcopy(d.type)
    if d.name in types and q.key(types[d.name]) != q.key(tree):
        raise Unsupported(f"{d.name} has two types")
    types[d.name] = tree
    if d.init is None:
        return []
    if isinstance(d.init, c_ast.InitList):
        raise Unsupported(f"{d.name} has an initializer list")
    return [c_ast.Assignment("=", c_ast.ID(d.name), d.init, d.coord)]


def _declared(tree, name):
    """A ``Decl`` of ``name`` of type ``tree``."""
    tree = copy.deepcopy(tree)
    t = tree
    while not isinstance(t, c_ast.TypeDecl):
        t = t.type
    t.declname = name
    return c_ast.Decl(name, list(t.quals or []), None, [], [], tree, None, None)


#: Whether a loop's counter may be declared in its ``for`` (C99 and later).
LOOP_DECLS = contextvars.ContextVar("loop_decls", default=True)


def declare(items, types):
    """``items`` with each variable of ``types`` they use declared in the innermost statement
    list holding every use that sets it before each read: at its first assignment there when
    that is a statement of the list, else at the list's start."""
    used = names_in(items) & set(types)
    return _declare(items, sorted(used, key=order), types)


def _declare(items, names, types):
    """``items`` declaring variables ``names`` (:func:`declare`)."""
    here, down = [], {}
    for v in names:
        users = [st for st in items if v in names_in([st])]
        if len(users) == 1 and v not in own(users[0]):
            subs = [sub for sub in children(users[0]) if v in names_in(sub)]
            if len(subs) == 1 and assigned_first(subs[0], v):
                down.setdefault(id(users[0]), {}).setdefault(id(subs[0]), []).append(v)
                continue
        here.append(v)
    out = list(items)
    for i, st in enumerate(out):
        if id(st) in down:
            subs = down[id(st)]
            lists = [_declare(s, subs[id(s)], types) if id(s) in subs else s for s in children(st)]
            out[i] = rebuild(st, lists)
    starts = []
    for v in here:
        first = next((i for i, st in enumerate(out) if v in names_in([st])), None)
        st = out[first] if first is not None else None
        d = _declared(types[v], v)
        if _initializes(st, v) and assigned_first(out, v):
            d.init, d.coord = st.rvalue, st.coord
            out[first] = d
        elif (
            LOOP_DECLS.get()
            and isinstance(st, c_ast.For)
            and _initializes(st.init, v)
            and _alone(out, st, v)
        ):
            d.init = st.init.rvalue
            out[first] = c_ast.For(c_ast.DeclList([d]), st.cond, st.next, st.stmt, st.coord)
        else:
            starts.append(d)
        if d.init is None or _stores(out, v) > 1:
            _unqualified(d, "const")
    return starts + out


def _stores(items, v):
    """How many places in ``items`` store to variable ``v``, an initialized declaration of it
    among them."""
    return sum(
        (isinstance(c, c_ast.Decl) and c.name == v and c.init is not None)
        or getattr(q.variable(q.stored(c)), "name", None) == v
        for st in items
        for c in q.walk(st)
    )


def _unqualified(d, qual):
    """Declaration ``d`` (of a variable) without ``qual`` on the object it declares."""
    d.type.quals = [x for x in d.type.quals if x != qual]
    if isinstance(d.type, c_ast.TypeDecl):
        d.quals = [x for x in d.quals if x != qual]


def _alone(items, st, v):
    """Whether ``st`` is the only statement of ``items`` mentioning ``v``."""
    return [x for x in items if v in names_in([x])] == [st]


def _initializes(st, v):
    """Whether statement ``st`` is ``v = e`` with ``e`` not reading ``v``."""
    return assigned(st) == v and v not in q.reads(st.rvalue)


def _clean(items):
    """``items`` as plain ``c_ast``: an empty ``else`` none, one holding only an ``if`` an
    ``else if``, an arm falling off its end into the next a ``break``."""

    def plain(_lst, _i, st):
        if not children(st):
            return [st]
        if isinstance(st, c_ast.If):
            st.iffalse = printed_else(st)
        if isinstance(st, c_ast.Switch):
            for _, sub in arms(st)[:-1]:
                if not ends_in_jump(sub):
                    sub.append(c_ast.Break())
        return [st]

    return spliced(items, plain)


def _params(fd):
    """``[(name, type tree)]`` of a function definition's parameters."""
    args = fd.decl.type.args
    out = []
    for p in args.params if args is not None else ():
        if isinstance(p, c_ast.Decl) and p.name:
            out.append((p.name, copy.deepcopy(p.type)))
    return out


def _scopes(node, scope, out):
    """Walk ``node`` with ``scope`` (name to its local ``Decl``, a parameter's ``None``) in
    force, adding to ``out`` each name a reference resolves outside it or a local hides."""
    if isinstance(node, c_ast.ID):
        if node.name not in scope:
            out.add(node.name)
        return
    if isinstance(node, c_ast.StructRef):
        _scopes(node.name, scope, out)
        return
    if isinstance(node, c_ast.Decl):
        if node.name in scope:
            out.add(node.name)
        scope[node.name] = node
        for _, child in node.children():
            _scopes(child, scope, out)
        return
    inner = dict(scope) if isinstance(node, (c_ast.Compound, c_ast.For)) else scope
    for _, child in node.children():
        _scopes(child, inner, out)


def _merged(fd):
    """The local names of ``fd`` a reference or another declaration of the name would share
    once each local is one variable of its name: one hiding a parameter, an outer local or
    a global the function also reads."""
    out, names = set(), {n for n, _ in _params(fd)}
    _scopes(fd.body, dict.fromkeys(names), out)
    locals_ = {n.name for n in q.walk(fd.body) if isinstance(n, c_ast.Decl)}
    return out & (locals_ | names)


def _named_type(names, declname=None):
    return c_ast.TypeDecl(declname, [], None, c_ast.IdentifierType(names))


def _returns_void(fd):
    return q.is_void(fd.decl.type.type)


def _signature(name, args, ret, types, status):
    """A ``static`` declaration of piece ``name`` taking ``args`` and returning ``ret``."""
    if args:
        params = c_ast.ParamList([_declared(types[a], a) for a in args])
    else:
        params = c_ast.ParamList([c_ast.Typename(None, [], None, _named_type(["void"]))])
    if ret is None:
        rtype = _named_type(["void"], name)
    else:
        rtype = _declared(status if ret == STATUS else types[ret], name).type
    return c_ast.Decl(name, [], None, ["static"], [], c_ast.FuncDecl(params, rtype), None, None)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def reduce_function(
    fd,
    noreturn=frozenset(),
    status=None,
    taken=frozenset(),
    outer=None,
    *,
    carries=True,
    recut=True,
    name=None,
    volatile=frozenset(),
    loop_decls=True,
):
    """``[FuncDef]`` of C function ``fd`` rewritten (:func:`reduced`): the definitions of the
    :data:`~.shifts.HELPERS` they call first, then the functions it is cut into (each
    ``static``, none named as in ``taken``), ``fd``'s own last; ``[fd]`` when its locals cannot
    move. ``noreturn``: functions that never return; ``status``: exit codes;
    ``outer``: ``{name: declarator}`` of the file-scope objects and functions it may mention
    (:func:`declarators`), which single-use temporaries are folded by; ``carries``: whether
    add-with-carry chains become sums (:mod:`~wayward_eagle.c.carry`); ``recut``: whether
    labelled pieces are cut again (:mod:`~wayward_eagle.c.recut`); ``name``: None, or a
    callable giving a piece (``FuncDef``) of the function a name (:func:`~.naming.named`);
    ``volatile``: names whose accesses are volatile beside those its declarations and
    ``outer`` spell so (:func:`~.volatiles.scope`), all kept as they are; ``loop_decls``:
    whether a ``for`` may declare its counter (C99)."""
    context = (frozenset(noreturn), status, outer, carries)
    volatile = frozenset(volatile)
    token = LOOP_DECLS.set(loop_decls)
    try:
        with volatiles.scope(volatile | volatiles.declared(fd, outer, volatile)):
            got = _reduce(fd, taken, context)
            if recut:
                got = cut_again(got, partial(_reduce, context=context), status, taken)
            got = specialised(got, taken)
    finally:
        LOOP_DECLS.reset(token)
    if name is not None:
        got = named(got, fd.decl.name, name, taken)
    return [definition(h) for h in helpers(got)] + got


# pylint: disable-next=too-many-locals
def _reduce(fd, taken, context):
    """:func:`reduce_function`'s first cut (``context``: noreturn, status, outer, carries), with
    each ``int8_t`` counter (:func:`~.refine.narrowed`) a piece takes kept a byte."""
    noreturn, status, outer, carries = context
    status = status if status is not None else _named_type(["int"])
    params = _params(fd)

    def normal():
        types = dict(params)
        return types, _normal(block(copy.copy(fd.body)), types)

    def stops(st):
        return isinstance(st, c_ast.FuncCall) and q.callee(st) in noreturn

    try:
        types, body = normal()
        if _merged(fd):
            raise Unsupported("a local hides a name the function also means otherwise")
        if q.addressed(fd.body) & set(types):
            raise Unsupported("a local's address is taken")
        if any(isinstance(n, c_ast.Goto) and not isinstance(n.name, str) for n in q.walk(fd.body)):
            raise Unsupported("a computed goto")
        if any(isinstance(n, Opaque) and n.text is None for n in q.walk(fd.body)):
            raise Unsupported("a construct spelled by a macro that c_ast has no node for")
    except Unsupported:
        return [fd]
    names, name, shown = [n for n, _ in params], fd.decl.name, set()
    taken = frozenset(taken) | {n.name for n in q.walk(fd.body) if isinstance(n, c_ast.ID)}
    while True:
        types, body = (types, body) if not shown else normal()
        rot = Rotation(types, stops, widen=True, keep=frozenset(names), shown=frozenset(shown))
        body = lockstepped(rot(refined(body, set(types))), types, stops, set(names), shown)
        fn = Function(names, set(types) - set(names), _returns_void(fd), stops, taken)
        body, fn, (pieces, secs, temps) = joins_outlined(body, name, fn)
        defs = derivable(body, names)
        passed = {a for p in pieces if p.name != name for a in p.args if types[a] is INT8}
        if not passed:
            break
        shown |= passed
    pieces = joined(pieces, fn._replace(params=names))
    types.update({t: copy.deepcopy(status) for t in temps})
    outer = dict(outer or {})
    for p in pieces:
        if p.name != name:
            outer[p.name] = _signature(p.name, p.args, p.ret, types, status).type
    pieces = [
        p._replace(
            items=finished(
                p.items, p.ret is None, types, stops, (_returned(fd, p, types, status), outer)
            )
        )
        for p in pieces
    ]
    if carries:
        pieces = _carried(pieces, types, stops, (fd, status, outer))
    if len(secs) > 1:
        pieces.append(Piece(name, names, [call(sec, names) for sec in secs]))
    out = []
    for p in pruned(derived(pieces, name, defs), name, set(types)):
        mine = {v: t for v, t in types.items() if v not in p.args}
        items = _clean(declare(p.items, mine))
        unread = [a for a in p.args if a not in names_in(items)]
        items = [c_ast.Cast(_void(), c_ast.ID(a)) for a in unread] + items
        decl = fd.decl if p.name == name else _signature(p.name, p.args, p.ret, types, status)
        out.append(c_ast.FuncDef(decl, None, braced(items)))
    out.sort(key=lambda f: f.decl.name == name)
    return out


def _shared(pieces, seen):
    """The names more than one of ``pieces`` mentions (``seen`` each one's) or one takes."""
    counts = Counter(v for names in seen for v in names)
    return {v for v, k in counts.items() if k > 1} | {a for p in pieces for a in p.args}


def _carried(pieces, types, stops, context):
    """``pieces`` with add-with-carry chains rewritten (:func:`~wayward_eagle.c.carry.carried`),
    widening only locals one piece alone mentions and none takes, then folded again."""
    fd, status, outer = context
    seen = [names_in(p.items) for p in pieces]
    shared = _shared(pieces, seen)
    out = []
    for p, names in zip(pieces, seen):
        typed = (_returned(fd, p, types, status), outer)
        items, widened = carried(p.items, types, (names & set(types)) - shared, typed, stops)
        out.append(p._replace(items=folded(items, types, *typed, stops) if widened else items))
    return out


def _returned(fd, piece, types, status):
    """The type tree piece ``piece`` of ``fd`` returns, None for nothing."""
    if piece.ret is None:
        return None if _returns_void(fd) or piece.name != fd.decl.name else fd.decl.type.type
    return status if piece.ret == STATUS else types[piece.ret]


def declarators(unit):
    """``{name: declarator}`` of the objects and functions ``unit`` (a ``c_ast.FileAST`` or
    :class:`~wayward_eagle.c.Unit`) declares at file scope, as :func:`reduce_function`'s
    ``outer`` takes them."""
    ast = getattr(unit, "ast", unit)
    out = {}
    for n in ast.ext:
        d = n.decl if isinstance(n, c_ast.FuncDef) else n
        if isinstance(d, c_ast.Decl) and d.name and "typedef" not in d.storage:
            out[d.name] = d.type
    return out


def _status_site(st, name):
    """Whether ``st`` is ``if (name(...)) { return; }``, the test of a status piece."""
    if not isinstance(st, c_ast.If) or block(st.iffalse):
        return False
    then = block(st.iftrue)
    return (
        isinstance(st.cond, c_ast.FuncCall)
        and q.callee(st.cond) == name
        and len(then) == 1
        and isinstance(then[0], c_ast.Return)
        and then[0].expr is None
    )


def _frames(items, name):
    """``[(list, index)]`` from ``items`` in to the status site of ``name`` through ``if``
    arms alone, or None (none, or one inside a loop or ``switch``)."""
    for i, st in enumerate(items):
        if _status_site(st, name):
            return [(items, i)]
        if isinstance(st, c_ast.If):
            for sub in (block(st.iftrue), block(st.iffalse)):
                got = _frames(sub, name)
                if got is not None:
                    return [(items, i), *got]
    return None


def _continuation(frames):
    """What runs after the innermost frame's statement to the function's end: the rest of
    each list outwards, up to one ending in a jump."""
    out = []
    for items, i in reversed(frames):
        out += items[i + 1 :]
        if ends_in_jump(out):
            break
    return out


def _code(st):
    """The status ``return n;`` returns, or None for another statement."""
    if isinstance(st, c_ast.Return) and isinstance(st.expr, c_ast.Constant):
        return int(st.expr.value)
    return None


def _sole_site(pieces, x):
    """``(piece index, frames)`` of status piece ``x``'s one call, its status site reached
    through ``if`` arms (:func:`_frames`), where its returns are 0 and 1 alone; else None."""
    sites = [(j, _frames(p.items, x.name)) for j, p in enumerate(pieces)]
    sites = [(j, f) for j, f in sites if f is not None]
    calls = sum(
        isinstance(n, c_ast.FuncCall) and q.callee(n) == x.name
        for p in pieces
        for st in p.items
        for n in q.walk(st)
    )
    codes = {_code(n) for st in x.items for n in q.walk(st) if isinstance(n, c_ast.Return)}
    return sites[0] if len(sites) == 1 and calls == 1 and not codes - {0, 1} else None


def joined(pieces, fn):
    """``pieces`` with each status piece returning only "go on" (0) or "return" (1), tested
    by one site its caller (returning nothing) reaches through ``if`` arms, calling the code
    at the join instead (:func:`_join`), until none is left so."""

    def once(pieces):
        status = [k for k, x in enumerate(pieces) if x.ret == STATUS]
        return first_of(lambda k: _join(pieces, k, fn), status)

    return settled(once, list(pieces)) if fn.void else list(pieces)


def _rejoined(items, join):
    """Status piece body ``items`` with ``join`` and a return for each ``return 0``, a return
    for each ``return 1``."""

    def rejoin(st):
        code = _code(st)
        if code is None:
            return [st]
        return [returning()] if code else [*copy.deepcopy(join), returning()]

    return _splice(items, rejoin)


def _moved(items, join, inner):
    """Whether status piece body ``items`` running ``join`` (its first ``inner`` statements
    the site's own list's, the rest kept by its caller for other paths) at each ``return 0``
    puts no statement of code (not :func:`~wayward_eagle.c.stmt.is_site`) in two places."""
    goes = sum(_code(n) == 0 for st in items for n in q.walk(st))
    return not goes or all(map(is_site, join if goes > 1 else join[inner:]))


def _join(pieces, k, fn):
    """``pieces`` with status piece ``k`` calling the code at its join: what follows its site
    to its caller's end runs in place of each ``return 0``, it returns nothing and its site is
    the call and a return, the join's live variables its parameters; None where it cannot."""
    x, site = pieces[k], _sole_site(pieces, pieces[k])
    if site is None or pieces[site[0]].ret is not None:
        return None
    j, frames = site
    caller, join = pieces[j], _continuation(frames)
    lst, i = frames[-1]
    if not _moved(x.items, join, len(lst) - i - 1):
        return None
    live = Graph(join, fn.noreturn).live_in() & (fn.local | set(fn.params) | set(caller.args))
    args = [*x.args, *sorted(live - set(x.args), key=order)]
    if volatiles.passes(args):
        return None

    out = list(pieces)
    out[k] = Piece(x.name, args, _rejoined(x.items, join), None)
    new = [*lst[:i], call(x.name, args), returning(), *lst[i + 1 :]]
    out[j] = caller._replace(items=unelsed(swap(caller.items, lst, new)))
    return out


def pruned(pieces, top, local=frozenset()):
    """``pieces`` without each parameter a ``static`` piece (not ``top``) never mentions, nor
    its argument in each call of it (:func:`~.listflow.unpassed`, ``local`` the variables)."""
    pieces = list(pieces)
    while True:
        for k, p in enumerate(pieces):
            gone = {i for i, a in enumerate(p.args) if a not in names_in(p.items)}
            if gone and p.name != top:
                break
        else:
            return pieces
        pieces[k] = p._replace(args=[a for i, a in enumerate(p.args) if i not in gone])
        pieces = [x._replace(items=unpassed(x.items, p.name, gone, local)) for x in pieces]


def _void():
    return c_ast.Typename(None, [], None, _named_type(["void"]))


def prototypes(functions):
    """The declarations of the ``static`` functions of ``functions`` (``FuncDef``, as
    :func:`reduce_function` returns them) but the last, the function cut, and the helpers
    (:func:`~.shifts.is_helper`), each defined before its callers; and the function cut's,
    when a piece before it calls it."""
    out = [f.decl for f in functions[:-1] if "static" in f.decl.storage and not is_helper(f)]
    if functions and any(
        isinstance(n, c_ast.FuncCall) and q.callee(n) == functions[-1].decl.name
        for f in functions[:-1]
        for n in q.walk(f.body)
    ):
        out.append(functions[-1].decl)
    return out


def _arity(fd):
    """The number of parameters of function definition ``fd``, None when it is variadic."""
    params = fd.decl.type.args.params if fd.decl.type.args else []
    if any(isinstance(x, c_ast.EllipsisParam) for x in params):
        return None
    return sum(not (isinstance(x, c_ast.Typename) and q.is_void(x.type)) for x in params)


#: A preprocessor directive other than ``#line``: one a printed definition would lose.
DIRECTIVE = re.compile(rb"^[ \t]*#[ \t]*(?!line\b|\d)\w", re.M)


#: A macro definition, its name.
MACRO = re.compile(rb"^[ \t]*#[ \t]*define[ \t]+(\w+)", re.M)
#: The error handler :func:`reduce_unit`'s text keeps a file's bytes that are not UTF-8
#: with: written with it too, the file is as it was.
BYTES = "surrogateescape"


def _utf8(text):
    try:
        text.decode()
    except UnicodeDecodeError:
        return False
    return True


def _names(f):
    """The identifiers definition ``f`` declares or names."""
    out = {n.name for n in q.walk(f) if isinstance(n, c_ast.ID)}
    return out | {n.name for n in q.walk(f) if isinstance(n, c_ast.Decl) and n.name}


def _defined(unit):
    """The names ``unit``'s file defines a macro of."""
    return {m.decode() for m in MACRO.findall(unit.text)}


def _span(unit, f, macros):
    """``(begin, end)`` offsets of definition ``f``'s own text in ``unit``'s file: spelled
    there in UTF-8, its begin, end and name outside macros, holding no directive but
    ``#line``, its parameters of the types the function takes, naming nothing the file
    defines a macro of (``macros``: printed, the name would expand); else None."""
    info = unit.sema[f]
    b, e, loc = info.begin, info.end, info.loc
    if b is None or e is None or b.macro or e.macro or b.file != unit.path:
        return None
    if (loc is not None and loc.macro) or id(f) in unit.retyped:
        return None
    text = unit.text[b.offset : e.offset + e.toklen]
    if DIRECTIVE.search(text) or not _utf8(text) or _names(f) & macros:
        return None
    return b.offset, e.offset + e.toklen


def spliceable(unit):
    """The ids of the function definitions of ``unit`` whose text a reduction may replace:
    each with a :func:`_span` no other definition's overlaps, called with its number of
    parameters (with a prototype an old-style definition would no longer take such calls,
    nor promoted arguments)."""
    macros = _defined(unit)
    spans = {id(f): (*s, f) for f in unit.functions if (s := _span(unit, f, macros)) is not None}
    calls = {}
    for n in q.walk(unit.ast):
        if isinstance(n, c_ast.FuncCall) and isinstance(n.name, c_ast.ID):
            calls.setdefault(n.name.name, set()).add(len(n.args.exprs) if n.args else 0)
    out = set()
    for key, (lo, hi, f) in spans.items():
        shared = any(lo < h and l < hi for k, (l, h, _) in spans.items() if k != key)
        arity = _arity(f)
        if shared or (arity is not None and calls.get(f.decl.name, {arity}) - {arity}):
            continue
        out.add(key)
    return out


def reduce_unit(unit, status=None, functions=None, carries=True, recut=True):
    """The C text of :class:`~wayward_eagle.c.Unit` ``unit`` with each function definition
    (of the names ``functions``, all when None) reduced (:func:`reduce_function`, with
    ``carries`` and ``recut``) in place, each :data:`~.shifts.HELPERS` defined with the
    first that calls it, the rest of the file as written: its bytes that are not UTF-8 are
    held as :data:`BYTES` holds them."""
    from .printer import render  # pylint: disable=import-outside-toplevel

    if b"__LINE__" in unit.text:
        return unit.text.decode(errors=BYTES)
    noreturn = {s.name for s in unit.symbols.values() if s.noreturn}
    taken = {s.name for s in unit.symbols.values() if s.function is None}
    out, at, defined = [], 0, set()
    outer = declarators(unit)
    ok = spliceable(unit)
    for f in unit.functions:
        if id(f) not in ok or functions is not None and f.decl.name not in functions:
            continue
        got = reduce_function(
            f,
            noreturn,
            status,
            taken - {f.decl.name},
            outer,
            carries=carries,
            recut=recut,
            volatile=volatiles.unit_names(unit, f),
            loop_decls=unit.c99,
        )
        taken |= {g.decl.name for g in got}
        if got == [f]:
            continue
        got = [g for g in got if not (is_helper(g) and g.decl.name in defined)]
        defined.update(g.decl.name for g in got if is_helper(g))
        out.append(unit.text[at : unit.sema[f].begin.offset].decode(errors=BYTES))
        out.append(render(prototypes(got) + got, unit.macros))
        at = unit.sema[f].end.offset + unit.sema[f].end.toklen
    return "".join(out) + unit.text[at:].decode(errors=BYTES)
