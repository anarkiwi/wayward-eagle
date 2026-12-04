"""What extraction rounds (:func:`~wayward_eagle.c.reduce.extracted`) read of a function
once per round instead of once per nested block: where its variables, labels and gotos are,
and what extracting each block saves, kept between rounds."""

from __future__ import annotations

import bisect
from collections import Counter

from pycparser import c_ast

from . import query as q
from .stmt import apart, children, cost, gotos, names_in, own


def best(items, blocks, judge, graph, gains=None):
    """``(block, extraction)`` of the block of ``blocks`` (``(block, depth, exits going where
    its end does)`` of those nested in ``items``, control flow ``graph``) whose extraction
    ``judge(block, rest, exits, graph, outside)`` saves the most cognitive complexity, its call
    site counted, or None when none saves any; ``gains`` keeps what each saves."""
    seen = Counter(id(chunk) for chunk, _, _ in blocks)
    gains, now = gains or Gains(), _Round(items, judge, graph)
    top, gain = None, 0
    for chunk, depth, same in blocks:
        alone = seen[id(chunk)] == 1 and now.spread.holds(chunk)
        g = gains.get(chunk, (depth, same)) if alone else None
        if g is None:
            g = now.saving(chunk, depth, same, alone)
        if alone:
            gains.keep(chunk, (depth, same), g)
        if g > gain:
            top, gain = (chunk, same, alone), g
    gains.next_round()
    return None if top is None else (top[0], now.judged(*top))


class _Round:
    """One round of :func:`best`: the blocks judged off a :class:`Spread` of ``items`` where
    alone, else off ``items`` rebuilt without them."""

    def __init__(self, items, judge, graph):
        self.items, self.judge, self.graph = items, judge, graph
        self.spread, self.jumps = Spread(items), gotos(items)

    def judged(self, chunk, same, alone):
        """The extraction of ``chunk``, its exits going where its end does ``same``."""
        if alone:
            outside = set(self.jumps - self.spread.gotos(chunk))
            return self.judge(chunk, self.spread, same, self.graph, outside)
        return self.judge(chunk, apart(self.items, chunk, []), same, self.graph, None)

    def saving(self, chunk, depth, same, alone):
        """What extracting ``chunk`` at ``depth`` saves, its call site counted; 0 where it
        cannot be extracted."""
        got = self.judged(chunk, same, alone)
        return 0 if got is None else cost(chunk, depth) - cost(got[1].items) - cost(got[0], depth)


class Gains:
    """What extracting each nested block saves (:func:`best`), by the block, its depth and
    the exits going where its end does: kept while no block naming a variable it names is
    extracted, which leaves where its variables are live and named as they were."""

    def __init__(self):
        self.held, self.kept = {}, {}

    def keep(self, chunk, where, gain):
        """Keep the saving ``gain`` of ``chunk`` at ``where`` for the next round."""
        self.kept[id(chunk)] = (chunk, where, gain)

    def next_round(self):
        """Hold what this round kept, the rest forgotten."""
        self.held, self.kept = self.kept, {}

    def get(self, chunk, where):
        """The saving kept for ``chunk`` at ``where``, or None."""
        got = self.held.get(id(chunk))
        return got[2] if got is not None and got[0] is chunk and got[1] == where else None

    def extracted(self, chunk):
        """Forget the savings of the blocks naming a variable ``chunk`` names."""
        names = names_in(chunk)
        self.held = {k: v for k, v in self.held.items() if not names & names_in(v[0])}


#: Statements holding no statement.
PLAIN = (
    c_ast.Assignment,
    c_ast.FuncCall,
    c_ast.Return,
    c_ast.Decl,
    c_ast.UnaryOp,
    c_ast.EmptyStatement,
    c_ast.Break,
    c_ast.Continue,
)


class Spread:
    """Where each variable and label of statement list ``items`` is: the first and last
    statements naming a variable outside their nested lists and the statements holding each
    label and goto, in order of a walk visiting each statement before those nested in it,
    and the statements each nested list spans."""

    def __init__(self, items):
        self.first, self.last, self.span, self.n = {}, {}, {}, 0
        self.at = {"labels": {}, "gotos": {}}
        self._walk(items)

    def _walk(self, items):
        lo = self.n
        for st in items:
            k, self.n = self.n, self.n + 1
            for v in own(st):
                self.first.setdefault(v, k)
                self.last[v] = k
            if isinstance(st, c_ast.Label):
                self.at["labels"].setdefault(st.name, []).append(k)
            subs = children(st)
            if not subs and not isinstance(st, PLAIN):
                for n in q.walk(st):
                    if isinstance(n, c_ast.Goto) and isinstance(n.name, str):
                        self.at["gotos"].setdefault(n.name, []).append(k)
            for sub in subs:
                self._walk(sub)
        self.span[id(items)] = (items, lo, self.n)

    def _in(self, kind, items):
        """``{name: count}`` of the labels or gotos (``kind``) in nested list ``items``."""
        _, lo, hi = self.span[id(items)]
        got = {}
        for name, ks in self.at[kind].items():
            c = bisect.bisect_left(ks, hi) - bisect.bisect_left(ks, lo)
            if c:
                got[name] = c
        return got

    def gotos(self, items):
        """:func:`~.stmt.gotos` of nested list ``items``."""
        return Counter(self._in("gotos", items))

    def marks(self, items):
        """``(labels, targets)`` of nested list ``items``."""
        return set(self._in("labels", items)), set(self._in("gotos", items))

    def holds(self, items):
        """Whether ``items`` is a statement list of the walk."""
        got = self.span.get(id(items))
        return got is not None and got[0] is items

    def beyond(self, items, names):
        """Those of ``names`` read or written outside nested list ``items``."""
        _, lo, hi = self.span[id(items)]
        return {v for v in names if v in self.first and (self.first[v] < lo or self.last[v] >= hi)}
