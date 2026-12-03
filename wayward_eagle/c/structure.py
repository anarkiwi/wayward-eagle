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
from .stmt import children, gotos, iff, is_goto, is_jump, is_site, labels, names_in, rebuild

BLOCKS = (c_ast.Switch, *q.LOOPS)


class _Held(Exception):
    """A label after a goto in its list, reached from elsewhere: no flag drops it."""


def _set(flag, value):
    return c_ast.Assignment("=", c_ast.ID(flag), c_ast.Constant("int", str(value)))


def _falls(items, stops):
    """Whether a path through ``items`` falls off their end: none ends in a jump or a
    statement ``stops`` holds."""
    if not items:
        return True
    last = items[-1]
    if is_jump(last) or stops(last):
        return False
    if isinstance(last, c_ast.If):
        return any(_falls(sub, stops) for sub in children(last))
    return True


class _Lowering:
    """Each ``goto label`` of a list jumping to its end, by ``flag`` where it must;
    ``stops`` holds of calls that never return."""

    def __init__(self, label, flag, stops):
        self.label, self.flag, self.stops, self.used = label, flag, stops, False

    def _leave(self, need, inner):
        if need or inner:
            self.used = True
        return [
            *([_set(self.flag, 1)] if need or inner else []),
            *([c_ast.Break()] if inner else []),
        ]

    def inner(self, items):
        """``items`` inside a loop or ``switch``: each goto sets the flag and breaks, and
        a set flag breaks out of each loop or ``switch`` holding one."""
        out = []
        for k, st in enumerate(items):
            if not gotos([st])[self.label]:
                out.append(st)
                continue
            if is_goto(st, self.label):
                if labels(items[k + 1 :]):
                    raise _Held(self.label)
                return [*out, *self._leave(True, True)]
            out.append(rebuild(st, [self.inner(sub) for sub in children(st)]))
            if isinstance(st, BLOCKS):
                out.append(iff(c_ast.ID(self.flag), [c_ast.Break()]))
        return out

    def to_end(self, items, need=False):
        """``items`` with each goto going to their end; it sets the flag when ``need``."""
        for k, st in enumerate(items):
            if not gotos([st])[self.label]:
                continue
            head, rest = items[:k], items[k + 1 :]
            if is_goto(st, self.label):
                if labels(rest):
                    raise _Held(self.label)
                return [*head, *self._leave(need, False)]
            if isinstance(st, c_ast.If):
                arms = children(st)
                falling = [_falls(a, self.stops) for a in arms]
                if not rest or sum(falling) <= 1:
                    if not any(falling) and labels(rest):
                        raise _Held(self.label)
                    lists = [self.to_end(a + rest if f else a, need) for a, f in zip(arms, falling)]
                    return [*head, rebuild(st, lists)]
                lists = [self.to_end(a, True) for a in arms]
            else:
                lists = [self.inner(sub) for sub in children(st)]
                self.used = True
            if labels(rest):
                raise _Held(self.label)
            more = [iff(c_ast.UnaryOp("!", c_ast.ID(self.flag)), self.to_end(rest, need))]
            return [*head, rebuild(st, lists), *(more if rest else [])]
        return items


def _gone(new, label):
    return label not in labels(new) and not gotos(new)[label]


class _Structurer:  # pylint: disable=too-few-public-methods
    """The labels of one function body structured away, flags recorded in ``types``."""

    def __init__(self, types, flag_type, items, context):
        self.types, self.flag_type = types, flag_type
        self.outer, self.stops, self.extract = context
        ids = {n.name for n in q.walk(c_ast.Compound(items)) if isinstance(n, c_ast.ID)}
        self.taken, self.counts, self.helpers = set(types) | ids, gotos(items), []

    def _fresh(self, label):
        name, k = f"skip_{label}", 2
        while name in self.taken:
            name, k = f"skip_{label}_{k}", k + 1
        return name

    def list(self, items, around=frozenset()):
        """``items``, nested lists first, each label it can take structured away;
        ``around`` the names the statements outside ``items`` mention."""
        out = []
        for j, st in enumerate(items):
            if children(st):
                outside = around | names_in(items[:j] + items[j + 1 :])
                outside |= names_in([rebuild(st, [[] for _ in children(st)])])
                subs = children(st)
                st = rebuild(
                    st,
                    [
                        self.list(
                            sub, outside | names_in([x for o in subs if o is not sub for x in o])
                        )
                        for sub in subs
                    ],
                )
            out.append(st)
        items, at = out, 0
        while at < len(items):
            new = self._at(items, at, around)
            if new is None:
                at += 1
                continue
            i, got = new
            items = [*items[:i], *got, *items[at + 1 :]]
            at = i + len(got)
        return items

    def _outlined(self, items, at, around):
        """The statements from the one holding every goto to the label at ``at`` through
        the label, the code between made a function whose call is sunk onto each path
        falling to the label; None where that does not take the label away."""
        name = items[at].name
        holders = [i for i in range(at) if gotos([items[i]])[name]]
        tail = items[holders[-1] + 1 : at]
        if self.extract is None or len(holders) != 1 or not tail or labels(tail):
            return None
        if all(map(is_site, tail)):
            return None
        rest = [
            *items[: holders[0] + 1],
            *items[at:],
            c_ast.Compound([c_ast.ID(n) for n in around]),
        ]
        made = self.extract(tail, rest, self.taken)
        if made is None:
            return None
        site, piece = made
        new = sunk([items[holders[0]], *site, items[at]])
        if not _gone(new, name):
            return None
        self.taken.add(piece.name)
        self.helpers.append(piece)
        return new

    def _at(self, items, at, around):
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
        new = self._outlined(items, at, around)
        if new is not None:
            self.counts[st.name] = 0
            return holders[0], new
        low = _Lowering(st.name, self._fresh(st.name), self.stops)
        try:
            new = low.to_end(region[:-1])
        except _Held:
            return None
        if low.used:
            new = [_set(low.flag, 0), *new]
            self.taken.add(low.flag)
            self.types[low.flag] = copy.deepcopy(self.flag_type)
        self.counts[st.name] = 0
        return holders[0], new


def structured(items, types, flag_type, context=(None, None, None)):
    """``(items, helpers)``: ``items`` with each forward goto structured away, and the
    functions made of code that paths share (``Piece``); each flag a new local ``skip_LABEL``
    of type tree ``flag_type`` recorded in ``types``.

    ``context``: the function's file-scope declarators, a test of calls that never return,
    and ``extract(chunk, rest, taken)`` giving ``(call site, Piece)`` of a chunk, or None."""
    outer, stops, extract = context
    s = _Structurer(types, flag_type, items, (outer or {}, stops or (lambda _st: False), extract))
    return s.list(items), s.helpers
