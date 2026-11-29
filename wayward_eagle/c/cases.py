"""Adjacent ``switch`` arms of one body ending in a jump as one arm holding all their labels
(docs/rewrites.md)."""

from __future__ import annotations

import copy

from pycparser import c_ast

from . import query as q
from .stmt import arms, braced, ends_in_jump, is_fallthrough, spliced, walk


def cased(items):
    """``items`` with the adjacent arms of each ``switch`` (at every depth) whose bodies are
    the same and leave the ``switch`` or the function (:func:`mergeable`) as one arm."""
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
    if len(groups) == len(arms(st)):
        return st
    cases = []
    for chain, items in groups:
        for i, label in enumerate(chain):
            label = copy.copy(label)
            label.stmts = [braced(items)] if i == len(chain) - 1 else []
            cases.append(label)
    return c_ast.Switch(st.cond, braced(cases), st.coord)
