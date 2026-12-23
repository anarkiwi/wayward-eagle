"""Readability costs attached to a census unit's AST and control-flow graph."""

from typing import NamedTuple

from pycparser import c_ast

from .c import query as q


def _label(node):
    return getattr(node, "op", type(node).__name__)


def _shape(node):
    """Ordered star around a value or predicate, invariant to identifier spelling."""
    if node is None:
        return "empty"
    children = [_label(c) for c in q.kids(node) if not isinstance(c, q.TYPES)]
    return _label(node) + ("(" + ",".join(children) + ")" if children else "")


def _control(part):
    node = part.node
    parent = type(part.ancestors[-1]).__name__ if part.ancestors else "root"
    if part.kind == "else":
        return parent, part.kind, _label(node)
    head = getattr(node, "cond", node)
    return parent, part.kind, _shape(head)


def _temporary(flow, part):
    node = part.definition.node
    if isinstance(node, c_ast.Decl):
        value = node.init
    elif isinstance(node, c_ast.Assignment) and node.op == "=":
        value = node.rvalue
    else:
        value = node
    consumers = tuple(sorted({_label(flow.cfg.nodes[x]) for x, _ in part.uses}))
    return _shape(value), part.merged, consumers


class Charge(NamedTuple):
    """One additive contribution with its native graph witness and grouping key."""

    metric: str
    reason: str
    cost: int
    node: c_ast.Node
    motif: tuple
    witness: object
    replaceable: bool = False


def charges(flow):
    """Yield contributions for one census flow, counting local definitions once per store."""
    for part in q.cognitive_parts(flow.fd.body):
        yield Charge("cognitive", part.kind, part.cost, part.node, _control(part), part)
    copies = {d for d, _ in flow.copies()}
    for part in flow.temporary_parts():
        d = part.definition
        if flow.unit.symbols[d.var].kind == "VarDecl":
            yield Charge(
                "temporary", part.reason, 1, d.node, _temporary(flow, part), part, d in copies
            )
