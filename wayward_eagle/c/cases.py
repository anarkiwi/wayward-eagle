"""Adjacent ``switch`` arms of one body ending in a jump as one arm holding all their labels,
and an arm ending in the whole body of the next falling into it (docs/rewrites.md)."""

from __future__ import annotations

import copy

from pycparser import c_ast

from . import query as q
from .stmt import arms, braced, ends_in_jump, fallthrough, is_fallthrough, labels, spliced, walk


def cased(items):
    """``items`` with the adjacent arms of each ``switch`` (at every depth) whose bodies are
    the same and leave the ``switch`` or the function (:func:`mergeable`) as one arm, and an
    arm ending in the whole :func:`mergeable` body of the next falling into it (:func:`fall`)."""
    return spliced(items, lambda _lst, _i, st: [merged(st)])


def mergeable(items):
    """Whether arm body ``items`` ends in a jump and falls into no case, so one copy of it
    runs as each did."""
    return ends_in_jump(items) and not any(is_fallthrough(st) for st in walk(items))


def merged(st):
    """``st`` (any statement) with each run of adjacent arms of the same :func:`mergeable`
    body, when it is a ``switch``, as one arm: their labels in order, then that body."""
    if not isinstance(st, c_ast.Switch):
        return st
    groups = []
    for chain, items in arms(st):
        if groups and mergeable(items) and q.key(braced(groups[-1][1])) == q.key(braced(items)):
            groups[-1][0].extend(chain)
        else:
            groups.append((list(chain), items))
    fell = [
        fall(items, groups[i + 1][1]) if i + 1 < len(groups) else items
        for i, (_, items) in enumerate(groups)
    ]
    if len(groups) == len(arms(st)) and all(a is b for a, b in zip(fell, (g[1] for g in groups))):
        return st
    groups = [(chain, items) for (chain, _), items in zip(groups, fell)]
    cases = []
    for chain, items in groups:
        for i, label in enumerate(chain):
            label = copy.copy(label)
            label.stmts = [braced(items)] if i == len(chain) - 1 else []
            cases.append(label)
    return c_ast.Switch(st.cond, braced(cases), st.coord)


def fall(items, after):
    """Arm body ``items`` falling into the next arm's body ``after`` where it ends in the
    whole of ``after`` (:func:`mergeable`, holding no label, more than a jump) after other
    statements that fall off their end: those statements then
    ``__attribute__((fallthrough));``, so ``after`` runs once as each did; else ``items``
    itself."""
    n, m = len(items), len(after)
    if not mergeable(after) or m < 2 or n <= m or labels(after) or ends_in_jump(items[: n - m]):
        return items
    if any(is_fallthrough(st) for st in walk(items[: n - m])):
        return items
    if any(q.key(a) != q.key(b) for a, b in zip(items[n - m :], after)):
        return items
    return [*items[: n - m], fallthrough()]
