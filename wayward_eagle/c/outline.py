"""Code tails a goto skips on two paths outlined (docs/rewrites.md, *Outlined joins*): the
statements between the one statement holding every goto to a top-level label and the label,
which :func:`~.sink.sunk` cannot put on both paths falling to the label, made a function
returning nothing whose call it can, so the label goes and what follows it stays inline."""

from __future__ import annotations

from itertools import count

from pycparser import c_ast

from .sink import sunk
from .stmt import cost, gotos, is_site, labels


def _tail(items, at, keep):
    """``(index, tail)`` of the one statement of ``items`` before the label at ``at`` (not
    of ``keep``) that holds every goto to it and the statements between, when they are
    code holding no label that a goto cannot sink past; else None."""
    lab = items[at].name
    if lab in keep:
        return None
    holders = [i for i in range(at) if gotos([items[i]])[lab]]
    if len(holders) != 1 or gotos([items[holders[0]]])[lab] != gotos(items)[lab]:
        return None
    i = holders[0]
    tail = items[i + 1 : at]
    if not tail or all(map(is_site, tail)) or labels(tail):
        return None
    return (i, tail) if lab in labels(sunk(items[i : at + 1])) else None


def _named(name, taken, k):
    """The least ``NAME_xK`` past ``k`` not in ``taken``, and its ``K``."""
    k = next(j for j in count(k + 1) if f"{name}_x{j}" not in taken)
    return f"{name}_x{k}", k


def _joined(items, i, at, made):
    """The statements from ``items[i]`` through the label at ``at`` with the extraction
    ``made`` (a call returning nothing, or None) sunk in the tail's place, when the label
    goes and the cognitive complexity does not rise; else None."""
    if made is None or made[1].ret is not None or made[2] is not None or len(made[0]) != 1:
        return None
    new = sunk([items[i], *made[0], items[at]])
    if items[at].name in labels(new) or cost(new) > cost(items[i : at + 1]):
        return None
    return new


def outlined(items, name, fn, extract, keep=frozenset()):
    """``(items, [Piece])``: each top-level label of ``items`` with a tail (:func:`_tail`)
    has the tail made a function returning nothing (``NAME_xK``, by ``extract``, as
    :func:`~.extract._extraction` makes one, over ``fn`` with its parameters as locals) and
    its call sunk in the tail's place, the label gone, where that keeps the cognitive
    complexity or lowers it; no code is copied. A label of ``keep`` (one the function is
    cut into sections at) stays."""
    out, k, at = [], 0, 0
    taken, whole = set(fn.taken), fn._replace(local=fn.local | set(fn.params))
    while at < len(items):
        got = _tail(items, at, keep) if isinstance(items[at], c_ast.Label) else None
        if got is None:
            at += 1
            continue
        xname, k = _named(name, taken, k)
        made = extract(xname, got[1], items[: got[0] + 1] + items[at:], whole)
        new = _joined(items, got[0], at, made)
        if new is None:
            at += 1
            continue
        taken.add(xname)
        out.append(made[1])
        items = [*items[: got[0]], *new, *items[at + 1 :]]
        at = got[0] + len(new)
    return items, out
