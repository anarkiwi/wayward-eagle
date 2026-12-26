"""A C function body as nested statement lists of ``c_ast`` nodes, and what they read, write
and jump to: the form :mod:`wayward_eagle.c.reduce` rewrites. Every nested body is a
``Compound`` whose ``block_items`` is the list, labels hold an empty statement, and a
``switch`` body is its arms, each a chain of labels, the last holding one ``Compound``."""

from __future__ import annotations

import weakref
from collections import Counter
from itertools import count

from pycparser import c_ast

from . import query as q
from . import volatiles

LOOPS = q.LOOPS
LABELS = (c_ast.Case, c_ast.Default)
COMPARISONS = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}


def block(n):
    """The statement list ``n`` holds: a ``Compound``'s own list, else a new list of it."""
    if n is None:
        return []
    if isinstance(n, c_ast.Compound):
        if n.block_items is None:
            n.block_items = []
        return n.block_items
    return [n]


def braced(items):
    """A ``Compound`` holding statement list ``items`` itself."""
    return c_ast.Compound(items)


def is_fallthrough(st):
    """Whether ``st`` is ``__attribute__((fallthrough));``."""
    return isinstance(st, c_ast.AttributedStatement) and any(
        a.name.strip("_") == "fallthrough" for s in st.attributes for a in s.attributes
    )


def fallthrough():
    """``__attribute__((fallthrough));``"""
    attr = c_ast.AttributeSpecifier([c_ast.Attribute("fallthrough", None, None)])
    return c_ast.AttributedStatement([attr], c_ast.EmptyStatement())


def is_jump(st):
    """Whether ``st`` leaves the statement list it is in: a ``goto``, ``break``,
    ``continue``, ``return`` or a fall into the next case."""
    return isinstance(st, q.JUMPS) or is_fallthrough(st)


def is_goto(st, label=None):
    """Whether ``st`` is a ``goto`` (to ``label`` when given)."""
    return isinstance(st, c_ast.Goto) and (label is None or st.name == label)


def arms(sw):
    """``[(labels, items)]`` of a ``switch``: each arm's chain of labels and the statement
    list its last label holds."""
    out, chain = [], []
    for st in block(sw.stmt):
        chain.append(st)
        if st.stmts:
            out.append((chain, block(st.stmts[0])))
            chain = []
    if chain:
        chain[-1].stmts = [braced([])]
        out.append((chain, block(chain[-1].stmts[0])))
    return out


def children(st):
    """The statement lists nested in ``st``: a ``switch``'s arms, or its body as written
    while a statement of it is not under a label."""
    if isinstance(st, c_ast.If):
        return [block(st.iftrue), block(st.iffalse)]
    if isinstance(st, LOOPS):
        return [block(st.stmt)]
    if isinstance(st, c_ast.Switch):
        body = block(st.stmt)
        if not all(isinstance(x, LABELS) for x in body):
            return [body]
        return [b for _, b in arms(st)]
    return []


def rebuild(st, lists):
    """A copy of ``st`` holding statement lists ``lists`` (as :func:`children` lists them)."""
    if isinstance(st, c_ast.If):
        return c_ast.If(st.cond, braced(lists[0]), braced(lists[1]), st.coord)
    if isinstance(st, c_ast.While):
        return c_ast.While(st.cond, braced(lists[0]), st.coord)
    if isinstance(st, c_ast.DoWhile):
        return c_ast.DoWhile(st.cond, braced(lists[0]), st.coord)
    if isinstance(st, c_ast.For):
        return c_ast.For(st.init, st.cond, st.next, braced(lists[0]), st.coord)
    if isinstance(st, c_ast.Switch):
        cases = []
        for (chain, _), items in zip(arms(st), lists):
            *first, last = chain
            cases += [_label(x, []) for x in first] + [_label(last, [braced(items)])]
        return c_ast.Switch(st.cond, braced(cases), st.coord)
    return st


def _label(label, stmts):
    if isinstance(label, c_ast.Case):
        return c_ast.Case(label.expr, stmts, label.coord)
    return c_ast.Default(stmts, label.coord)


def nested(st, f):
    """``st`` holding ``f`` of each statement list nested in it in that list's place
    (:func:`rebuild`); ``st`` itself when it holds none."""
    subs = children(st)
    return rebuild(st, [f(sub) for sub in subs]) if subs else st


def mapped(items, f):
    """``items`` with each nested statement list replaced by ``f`` of it."""
    return [nested(st, f) for st in items]


def heads(st):
    """The expressions ``st`` evaluates outside its nested statement lists."""
    if isinstance(st, (c_ast.If, c_ast.While, c_ast.DoWhile, c_ast.Switch)):
        return [st.cond]
    if isinstance(st, c_ast.For):
        return [x for x in (st.init, st.cond, st.next) if x is not None]
    if isinstance(st, (c_ast.Label, c_ast.Goto)) or is_fallthrough(st):
        return []
    return [st]


def _facts(st):
    """``(reads, writes)`` of ``st`` outside its nested statement lists, memoized: nodes are
    never changed once built."""
    got = _FACTS.get(st)
    if got is None:
        r, w = set(), set()
        for e in heads(st):
            r |= q.reads(e)
            w |= q.writes(e)
        got = _FACTS[st] = (frozenset(r), frozenset(w))
    return got


def _tree(st):
    """``(reads, writes)`` of ``st`` with its nested statements, memoized."""
    got = _TREE.get(st)
    if got is None:
        r, w = _facts(st)
        for sub in children(st):
            for x in sub:
                xr, xw = _tree(x)
                r, w = r | xr, w | xw
        got = _TREE[st] = (r, w)
    return got


def _counts(st):
    """How many statements of ``st``, itself and its nested ones, mention each variable
    outside their nested statement lists, memoized."""
    got = _COUNTS.get(st)
    if got is None:
        got = Counter(own(st))
        for sub in children(st):
            for x in sub:
                got.update(_counts(x))
        _COUNTS[st] = got
    return got


_FACTS = weakref.WeakKeyDictionary()
_TREE = weakref.WeakKeyDictionary()
_COUNTS = weakref.WeakKeyDictionary()
_COSTS = weakref.WeakKeyDictionary()
_JUMPS = weakref.WeakKeyDictionary()


def own(st):
    """The variables ``st`` reads or writes outside its nested statement lists."""
    r, w = _facts(st)
    return r | w


def reads(st):
    """The variables ``st`` reads outside its nested statement lists."""
    return _facts(st)[0]


def own_writes(st):
    """The variables ``st`` writes outside its nested statement lists."""
    return _facts(st)[1]


def positions(items, skip=()):
    """``(list, index, statement)`` of every statement of ``items`` in order, nested ones
    included but those in a statement of a type of ``skip``."""
    for i, st in enumerate(items):
        yield items, i, st
        if not isinstance(st, skip):
            for sub in children(st):
                yield from positions(sub, skip)


def walk(items, skip=()):
    """Every statement of ``items`` in order, nested ones included but those in a statement
    of a type of ``skip``."""
    return (st for _, _, st in positions(items, skip))


def names_in(items):
    """Every variable ``items`` read or write."""
    out = set()
    for st in items:
        r, w = _tree(st)
        out |= r | w
    return out


def mentions(items):
    """How many statements of ``items``, nested ones included, mention each variable (a
    ``Counter``): less those of a list nested once in them, the variables of
    :func:`names_in` of ``items`` without that list (:func:`apart`)."""
    out = Counter()
    for st in items:
        out.update(_counts(st))
    return out


def _union(items, k):
    """The union of fact ``k`` of :func:`_tree` over statements ``items``."""
    return set().union(*(_tree(st)[k] for st in items))


def reads_in(items):
    """Every variable ``items`` read, nested statements included."""
    return _union(items, 0)


def writes(items):
    """Every variable ``items`` set, in an assignment, increment or decrement anywhere in
    them (a loop's condition, a comma expression) included."""
    return _union(items, 1)


def targets(items):
    """The labels the gotos of ``items`` jump to, nested ones included."""
    return set().union(*(_jumps(st)[0] for st in items))


def gotos(items):
    """How many gotos of ``items``, nested ones included, jump to each label."""
    out = Counter()
    for st in items:
        out.update(_jumps(st)[0])
    return out


def labels(items):
    """The labels of ``items``, nested ones included."""
    return set().union(*(_jumps(st)[1] for st in items))


def _jumps(st):
    """``(gotos to each label, labels)`` of ``st`` with its nested statements, memoized."""
    got = _JUMPS.get(st)
    if got is None:
        subs = children(st)
        to = Counter(
            n.name
            for e in (heads(st) if subs else [st])
            for n in q.walk(e)
            if isinstance(n, c_ast.Goto) and isinstance(n.name, str)
        )
        at = {st.name} if isinstance(st, c_ast.Label) else set()
        for sub in subs:
            to.update(gotos(sub))
            at |= labels(sub)
        got = _JUMPS[st] = to, frozenset(at)
    return got


def order(name):
    """A variable's sort key: its number after the prefix letter."""
    return (len(name), name)


def assigned_first(items, v, stops=None):
    """Whether every read of ``v`` in ``items`` follows an assignment on every path, a path
    ending at a statement ``stops`` holds (a call that never returns)."""
    return v not in reads_in(items) or _da(items, v, False, stops or never)[1]


def never(_st):
    """No statement is a call that never returns."""
    return False


def _leaf(e, v, done):
    """``(done after, ok)`` of evaluating ``e``, a statement with no nested lists."""
    if v in reads(e) and not done:
        return done, False
    return done or v in own_writes(e), True


def _da(  # pylint: disable=too-many-return-statements,too-many-branches,too-many-locals
    items, v, done, stops
):
    """``(definitely assigned after, no read before assignment)`` over ``items``; control
    reaching a label may come from anywhere, so nothing is assigned there."""
    gone = False
    last = max((k for k, st in enumerate(items) if _jumps(st)[1]), default=-1)
    for k, st in enumerate(items):
        if done and k > last:
            return True, True
        if isinstance(st, c_ast.Label):
            done, gone = False, False
            continue
        if gone:
            continue
        if isinstance(st, c_ast.If):
            start, ok = _leaf(st.cond, v, done)
            if not ok:
                return done, False
            a, ok = _da(block(st.iftrue), v, start, stops)
            b, ok2 = _da(block(st.iffalse), v, start, stops)
            if not (ok and ok2):
                return done, False
            done = a and b
        elif isinstance(st, LOOPS):
            if isinstance(st, c_ast.For) and st.init is not None:
                done, ok = _leaf(st.init, v, done)
                if not ok:
                    return done, False
            cond = q.reads(st.cond) if st.cond is not None else set()
            if v in cond and not done and not isinstance(st, c_ast.DoWhile):
                return done, False
            set_after, ok = _da(block(st.stmt), v, done, stops)
            late = cond | (q.reads(st.next) if getattr(st, "next", None) is not None else set())
            if not ok or (v in late and not set_after and not isinstance(st, c_ast.While)):
                return done, False
        elif isinstance(st, c_ast.Switch):
            if v in q.reads(st.cond) and not done:
                return done, False
            got = [(chain, _da(b, v, done, stops)) for chain, b in arms(st)]
            if not all(ok for _, (_, ok) in got):
                return done, False
            dflt = any(isinstance(x, c_ast.Default) for chain, _ in got for x in chain)
            done = done or (dflt and all(a for _, (a, _) in got))
        else:
            done, ok = _leaf(st, v, done)
            if not ok:
                return done, False
            if is_jump(st) or stops(st):
                done, gone = True, True
    return done, True


def ends_in_jump(items, stops=never):
    """Whether control never falls off the end of ``items`` (a statement ``stops`` holds, such
    as a call that never returns, ends them)."""
    if not items:
        return False
    last = items[-1]
    if is_jump(last) or stops(last):
        return True
    if isinstance(last, c_ast.If):
        els = block(last.iffalse)
        return bool(els) and ends_in_jump(block(last.iftrue), stops) and ends_in_jump(els, stops)
    return isinstance(last, c_ast.For) and last.cond is None and not _breaks(block(last.stmt))


def _breaks(items):
    """Whether ``items`` break out of their loop."""
    return any(isinstance(st, c_ast.Break) for st in walk(items, LOOPS))


def cost(items, depth=0):
    """The cognitive complexity of ``items`` at nesting ``depth`` (SonarSource's rules as
    clang-tidy's ``readability-function-cognitive-complexity`` counts them on statements):
    an ``if``, loop or ``switch`` one plus its depth, an ``else if``, ``else`` and ``goto``
    one; a statement's arms one level deeper. Conditions count the same either way."""
    return sum(flat + depth * nests for flat, nests in map(_cost, items))


def _cost(st):
    """``(flat, nests)`` of ``st``: its cost at depth 0, and what each level of depth adds,
    memoized."""
    got = _COSTS.get(st)
    if got is None:
        if isinstance(st, c_ast.If):
            ifs, els = else_chain(st)
            own_, subs = len(ifs) + bool(els), [*(block(x.iftrue) for x in ifs), els]
        elif isinstance(st, (*LOOPS, c_ast.Switch)):
            own_, subs = 1, children(st)
        else:
            return int(is_goto(st)), 0
        parts = [_cost(x) for sub in subs for x in sub]
        inner = sum(nests for _, nests in parts)
        got = _COSTS[st] = own_ + inner + sum(flat for flat, _ in parts), 1 + inner
    return got


def size(items):
    """The number of statements of ``items``, nested ones included, as clang counts them:
    blocks, labels and empty statements none."""
    out = 0
    for st in items:
        if isinstance(st, c_ast.Label):
            out += size([] if st.stmt is None else [st.stmt])
        elif isinstance(st, c_ast.Compound):
            out += size(block(st))
        elif st is not None and not isinstance(st, c_ast.EmptyStatement):
            out += 1 + sum(size(sub) for sub in children(st))
    return out


def negate(e):
    """The condition true exactly when ``e`` is false: ``!`` removed, a comparison (of
    integers or pointers) turned round, else ``!e``."""
    if isinstance(e, c_ast.UnaryOp) and e.op == "!":
        return e.expr
    if isinstance(e, c_ast.BinaryOp) and e.op in COMPARISONS:
        return c_ast.BinaryOp(COMPARISONS[e.op], e.left, e.right, e.coord)
    return c_ast.UnaryOp("!", e, e.coord)


def call(name, args):
    """The call ``name(args...)`` of variables ``args``."""
    return c_ast.FuncCall(
        c_ast.ID(name), c_ast.ExprList([c_ast.ID(a) for a in args]) if args else None
    )


def is_site(st):
    """Whether ``st`` holds no code of its own to copy: a ``break``, ``continue``, fall into
    the next case, ``return`` of nothing, a variable or a constant, or a call of variables
    and constants (its value possibly put in a variable), as a shared tail's call is."""
    if isinstance(st, c_ast.Assignment) and st.op == "=" and isinstance(st.lvalue, c_ast.ID):
        st = st.rvalue
    if isinstance(st, c_ast.Return):
        return st.expr is None or isinstance(st.expr, (c_ast.ID, c_ast.Constant))
    if isinstance(st, c_ast.FuncCall):
        return isinstance(st.name, c_ast.ID) and all(
            isinstance(a, (c_ast.ID, c_ast.Constant)) for a in q.arguments(st)
        )
    return isinstance(st, (c_ast.Break, c_ast.Continue)) or is_fallthrough(st)


def returning(value=None):
    """``return value;`` (``value`` an expression, an int, a variable's name, or None)."""
    if isinstance(value, int):
        value = c_ast.Constant("int", str(value))
    elif isinstance(value, str):
        value = c_ast.ID(value)
    return c_ast.Return(value)


def iff(cond, then, els=()):
    """``if (cond) { then } else { els }``."""
    return c_ast.If(cond, braced(list(then)), braced(list(els)))


def unelsed(items, stops=never):
    """``items`` with the ``else`` of each ``if`` whose then arm ends in a jump (or a statement
    ``stops`` holds) dropped, its statements following the ``if`` in the same list, at every
    depth."""
    out = []
    for st in mapped(items, lambda sub: unelsed(sub, stops)):
        if isinstance(st, c_ast.If) and block(st.iffalse) and ends_in_jump(block(st.iftrue), stops):
            out += [c_ast.If(st.cond, st.iftrue, braced([])), *block(st.iffalse)]
        else:
            out.append(st)
    return out


def swap(items, old, new):
    """``items`` with the statement list ``old`` (``items`` itself, or one nested in it, by
    identity) replaced by ``new``."""
    if items is old:
        return new
    return mapped(items, lambda sub: swap(sub, old, new))


def apart(items, old, new):
    """:func:`swap` for reading only: the statements not holding ``old`` shared, not
    rebuilt, and ``items`` itself when it holds no ``old``."""
    if items is old:
        return new
    out, hit = [], False
    for st in items:
        subs = children(st)
        if subs:
            got = [apart(sub, old, new) for sub in subs]
            if any(g is not sub for g, sub in zip(got, subs)):
                st, hit = rebuild(st, got), True
        out.append(st)
    return out if hit else items


#: Expression nodes that compute a value from variables and constants alone.
PURE = (
    c_ast.ID,
    c_ast.Constant,
    c_ast.BinaryOp,
    c_ast.TernaryOp,
    c_ast.Cast,
    c_ast.Typename,
    *q.TYPES,
)


def pure(e):
    """Whether expression ``e`` is computed from variables and constants alone, none
    volatile."""
    return not volatiles.touches(e) and all(
        isinstance(n, PURE) or (isinstance(n, c_ast.UnaryOp) and n.op in "-+~!") for n in q.walk(e)
    )


def dropped(items, spots):
    """``items`` without the statements at ``spots`` (``{(id(list), index)}``)."""
    return put(items, dict.fromkeys(spots, []))


def put(items, new):
    """``items`` with the statement at each position ``(id(list), index)`` of ``new``
    replaced by the statement list ``new`` maps it to."""
    return spliced(items, lambda lst, i, st: new.get((id(lst), i), [st]))


def reheaded(st, exprs):
    """A copy of ``st`` evaluating ``exprs`` in place of its :func:`heads`."""
    if isinstance(st, c_ast.If):
        return c_ast.If(exprs[0], st.iftrue, st.iffalse, st.coord)
    if isinstance(st, (c_ast.While, c_ast.DoWhile, c_ast.Switch)):
        return type(st)(exprs[0], st.stmt, st.coord)
    if isinstance(st, c_ast.For):
        it = iter(exprs)
        init, cond, nxt = (None if x is None else next(it) for x in (st.init, st.cond, st.next))
        return c_ast.For(init, cond, nxt, st.stmt, st.coord)
    return exprs[0] if exprs else st


def assigned(st):
    """The variable ``st`` (a statement or expression) is ``v = e`` to, else None."""
    if isinstance(st, c_ast.Assignment) and st.op == "=" and isinstance(st.lvalue, c_ast.ID):
        return st.lvalue.name
    return None


def rehead(st, exprs):
    """``st`` evaluating ``exprs`` in place of its :func:`heads`: ``st`` itself when each is
    the one it evaluates, else :func:`reheaded`."""
    return reheaded(st, exprs) if any(a is not b for a, b in zip(exprs, heads(st))) else st


def spliced(items, f, skip=()):
    """``items`` with each statement ``st`` at ``(list, index)``, its nested lists spliced
    first (but those of a statement of a type of ``skip``), replaced by the list
    ``f(list, index, st)`` gives."""
    out = []
    for i, st in enumerate(items):
        if not isinstance(st, skip):
            st = nested(st, lambda sub: spliced(sub, f, skip))
        out += f(items, i, st)
    return out


def exprs_replaced(items, f):
    """``items`` with each node of their expressions for which ``f`` gives one replaced."""

    def fix(_lst, _i, st):
        return rehead(st, [q.replaced(e, f) for e in heads(st)])

    return remap(items, fix)


def remap(items, f):
    """``items`` with each statement ``st`` at ``(list, index)`` replaced by
    ``f(list, index, st)``, its nested lists remapped first."""
    out = []
    for i, st in enumerate(items):
        new = f(items, i, st)
        if children(st):
            new = rebuild(new, [remap(sub, f) for sub in children(st)])
        out.append(new)
    return out


def args_dropped(items, name, gone):
    """``items`` with the arguments at the positions ``gone`` left out of each call of
    ``name``."""

    def drop(n):
        if isinstance(n, c_ast.FuncCall) and q.callee(n) == name:
            args = [a for i, a in enumerate(q.arguments(n)) if i not in gone]
            return c_ast.FuncCall(n.name, c_ast.ExprList(args) if args else None, n.coord)
        return None

    return exprs_replaced(items, drop)


def fresh(base, taken):
    """``base``, or ``BASE_K`` for the least ``K`` from 2 when ``base`` is in ``taken``."""
    if base not in taken:
        return base
    return next(n for n in (f"{base}_{k}" for k in count(2)) if n not in taken)


def guarded(items, f):
    """``items`` with each ``if`` statement ``st``, outermost first and at every depth, and
    ``rest`` (the statements after it when its then arm ends in a jump and it has no
    ``else``, its other arm; else None) as ``f(st, rest)`` gives them back."""

    def go(items):
        out = list(items)
        for i, st in enumerate(out):
            if isinstance(st, c_ast.If):
                rest = (
                    None
                    if block(st.iffalse) or not ends_in_jump(block(st.iftrue))
                    else out[i + 1 :]
                )
                out[i], rest = f(st, rest)
                out[i + 1 :] = out[i + 1 :] if rest is None else rest
        return [visit(st) for st in out]

    def visit(st):
        if isinstance(st, c_ast.If):
            els = None if st.iffalse is None else braced(go(block(st.iffalse)))
            return c_ast.If(st.cond, braced(go(block(st.iftrue))), els, st.coord)
        return nested(st, go)

    return go(items)


def _reached_returns(items, stops):
    """The ``return`` statements of ``items`` at every depth but those right after a
    statement ``stops`` holds (a call that never returns)."""
    for lst, i, st in positions(items):
        if isinstance(st, c_ast.Return) and not (i and stops(lst[i - 1])):
            yield st


def always(body, codes, stops=never):
    """The kind of exit of ``codes`` (``{kind: code}``) that every path through the recoded
    function ``body`` leaves by, each reached ``return`` of it (not one after a statement
    ``stops`` holds) giving that one code; else None."""
    if len(codes) != 1:
        return None
    ((kind, code),) = codes.items()
    rets = list(_reached_returns(body, stops))
    every = all(isinstance(n.expr, c_ast.Constant) and n.expr.value == str(code) for n in rets)
    return kind if rets and every and ends_in_jump(body, stops) else None


def voided(body):
    """``body`` with each ``return`` of a value a ``return;``."""
    return spliced(body, lambda _l, _i, st: [returning()] if isinstance(st, c_ast.Return) else [st])


def settled(once, items):
    """``items`` rewritten by ``once`` (the rewritten items, or None for none) until it
    rewrites nothing."""
    while True:
        got = once(items)
        if got is None:
            return items
        items = got


def first_of(f, xs):
    """The first ``f(x)`` of ``x`` in ``xs`` that is not None, or None."""
    return next((got for x in xs if (got := f(x)) is not None), None)


def else_chain(st):
    """``(ifs, els)`` of ``if`` statement ``st``: the ``if`` statements of the ``else if``
    chain it heads, then the statements of its last ``else``."""
    ifs, els = [st], block(st.iffalse)
    while len(els) == 1 and isinstance(els[0], c_ast.If):
        ifs.append(els[0])
        els = block(els[0].iffalse)
    return ifs, els


def printed_else(st):
    """The ``else`` of ``if`` statement ``st`` as printed: None when empty, the ``if`` it
    holds alone (an ``else if``), else as it is."""
    els = block(st.iffalse)
    if not els:
        return None
    return els[0] if len(els) == 1 and isinstance(els[0], c_ast.If) else st.iffalse
