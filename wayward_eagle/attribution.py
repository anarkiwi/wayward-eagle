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


def graph(flow):
    """JSON-ready charges, ordered syntax edges and CFG edges for one function."""
    nodes = q.walk(flow.fd.body)
    index = {node: i for i, node in enumerate(nodes)}
    cfg = flow.cfg
    events = []
    for event in charges(flow):
        row = {
            "metric": event.metric,
            "reason": event.reason,
            "cost": event.cost,
            "node": index[event.node],
            "motif": event.motif,
        }
        part = event.witness
        if isinstance(part, q.CognitivePart):
            row["ancestors"] = [index[n] for n in part.ancestors]
        else:
            row.update(
                vertex=part.definition.vertex,
                uses=[(x, index[u]) for x, u in part.uses],
                merged=part.merged,
                replaceable=event.replaceable,
            )
        events.append(row)
    return {
        "function": flow.fd.decl.name,
        "syntax": [_syntax(flow.unit, n, index) for n in index],
        "entry": cfg.entry,
        "exit": cfg.exit,
        "vertices": [
            {"node": index.get(n), "origin": index.get(origin), "successors": successors}
            for n, origin, successors in zip(cfg.nodes, cfg.origin, cfg.succ)
        ],
        "charges": events,
    }


def _syntax(unit, node, index):
    row = {"kind": type(node).__name__, "children": [index[c] for c in q.kids(node)]}
    if hasattr(node, "op"):
        row["operator"] = node.op
    info = unit.sema.get(node)
    if info and info.begin and info.end:
        row.update(
            line=info.begin.line,
            column=info.begin.col,
            start=info.begin.offset,
            stop=info.end.offset + info.end.toklen,
            macro=info.begin.macro or info.end.macro,
        )
    return row
