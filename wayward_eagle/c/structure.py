"""Forward gotos structured away before the rewrites that follow (docs/rewrites.md).

A label whose gotos all lie before it in its own list goes: the skipped statements sunk
onto one path (:func:`~.sink.sunk`), else guarded by the paths' conditions
(:func:`~.joins.rejoined`), else by a flag (Erosa and Hendren's outward movement)."""

from __future__ import annotations

import copy

from pycparser import c_ast

from . import query as q
from .joins import rejoined
from .sink import sunk
from .stmt import children, gotos, iff, is_goto, labels, rebuild

BLOCKS = (c_ast.Switch, *q.LOOPS)


class _Held(Exception):
    """A label after a goto in its list, reached from elsewhere: no flag drops it."""


def _set(flag, value):
    return c_ast.Assignment("=", c_ast.ID(flag), c_ast.Constant("int", str(value)))


def _lowered(items, label, flag, inner):
    """``items`` with each ``goto label`` setting ``flag`` and leaving.

    Inside a loop or ``switch`` (``inner``) it breaks, and a set flag breaks out of each
    enclosing one; outside, the rest of each list runs only where ``flag`` is clear."""
    out = []
    for k, st in enumerate(items):
        if not gotos([st])[label]:
            out.append(st)
            continue
        rest = items[k + 1 :]
        if labels(rest):
            raise _Held(label)
        if is_goto(st, label):
            return [*out, _set(flag, 1), *([c_ast.Break()] if inner else [])]
        nested = inner or isinstance(st, BLOCKS)
        out.append(rebuild(st, [_lowered(sub, label, flag, nested) for sub in children(st)]))
        if inner:
            if isinstance(st, BLOCKS):
                out.append(iff(c_ast.ID(flag), [c_ast.Break()]))
            continue
        if rest:
            out.append(iff(c_ast.UnaryOp("!", c_ast.ID(flag)), _lowered(rest, label, flag, False)))
        return out
    return out


def _gone(new, label):
    return label not in labels(new) and not gotos(new)[label]


class _Structurer:
    """The labels of one function body structured away, flags recorded in ``types``."""

    def __init__(self, types, flag_type, items, outer):
        self.types, self.flag_type, self.outer = types, flag_type, outer
        ids = {n.name for n in q.walk(c_ast.Compound(items)) if isinstance(n, c_ast.ID)}
        self.taken, self.counts = set(types) | ids, gotos(items)

    def _fresh(self, label):
        name, k = f"skip_{label}", 2
        while name in self.taken:
            name, k = f"skip_{label}_{k}", k + 1
        return name

    def list(self, items):
        """``items``, nested lists first, each label it can take structured away."""
        items = [
            rebuild(st, [self.list(sub) for sub in children(st)]) if children(st) else st
            for st in items
        ]
        at = 0
        while at < len(items):
            new = self._at(items, at)
            if new is None:
                at += 1
                continue
            i, got = new
            items = [*items[:i], *got, *items[at + 1 :]]
            at = i + len(got)
        return items

    def _at(self, items, at):
        """``(start, statements)`` replacing ``items[start : at + 1]`` without the label at
        ``at``, or None when it is no label this structures."""
        st = items[at]
        if not isinstance(st, c_ast.Label) or not self.counts[st.name]:
            return None
        holders = [i for i in range(at) if gotos([items[i]])[st.name]]
        if not holders or gotos(items[:at])[st.name] != self.counts[st.name]:
            return None
        region = items[holders[0] : at + 1]
        for way in (sunk, lambda r: rejoined(r, set(self.types), self.outer)):
            new = way(region)
            if _gone(new, st.name):
                self.counts[st.name] = 0
                return holders[0], new
        flag = self._fresh(st.name)
        try:
            new = [_set(flag, 0), *_lowered(region[:-1], st.name, flag, False)]
        except _Held:
            return None
        self.taken.add(flag)
        self.types[flag] = copy.deepcopy(self.flag_type)
        self.counts[st.name] = 0
        return holders[0], new


def structured(items, types, flag_type, outer=None):
    """``items`` with each forward goto structured away; each flag a new local
    ``skip_LABEL`` of type tree ``flag_type`` recorded in ``types``; ``outer`` the
    function's file-scope declarators."""
    return _Structurer(types, flag_type, items, outer or {}).list(items)
