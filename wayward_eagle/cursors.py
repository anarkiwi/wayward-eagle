"""Evidence for persistent indexed cursors in a function called repeatedly."""

from collections import defaultdict
from typing import NamedTuple
from functools import cached_property

from pycparser import c_ast as c

from .c import ints, query as q
from .c.model import INTEGERS


class Retry(NamedTuple):
    """An equality edge resets the cursor and returns to the lookup."""

    guard: int
    sentinel: int
    reset: int
    restart: int


class Hold(NamedTuple):
    """An equality edge can return without advancing the cursor."""

    guard: int
    sentinel: int


class Cursor(NamedTuple):
    """CFG vertices and expression nodes witnessing one possible cursor transition."""

    cell: c.Node
    load: int
    lookup: int
    access: c.ArrayRef
    advance: int
    stride: int
    retries: tuple[Retry, ...]
    holds: tuple[Hold, ...]


def _constant(n):
    """An integer with the same value on both integer models."""
    values = {v and v[0] for v in (ints.value(n, {}, bits) for bits in ints.MODELS)}
    return values.pop() if len(values) == 1 else None


def _base(unit, n):
    """A static array, optionally behind a constant displacement and pointer casts."""
    while not isinstance(n, c.ID):
        if isinstance(n, c.Cast):
            n = n.expr
        elif isinstance(n, c.BinaryOp) and n.op == "+" and _constant(n.right) is not None:
            n = n.left
        else:
            return False
    sym = unit.symbol(n)
    return bool(sym and "[" in sym.type.canon and (sym.function is None or sym.storage == "static"))


def _step(n):
    """The value advanced and its signed constant stride."""
    if isinstance(n, c.UnaryOp):
        return n.expr, 1 if "+" in n.op else -1
    expr, op, old = n.rvalue, n.op, n.lvalue
    if op == "=" and isinstance(expr, c.BinaryOp):
        old, op, expr = expr.left, expr.op, expr.right
    if op == "+" and _constant(old) is not None:
        old, expr = expr, old
    if op in ("+", "-", "+=", "-=") and (amount := _constant(expr)):
        return old, amount if op.startswith("+") else -amount
    return None


def _first(cfg, start, stops, target=None):
    """Return first reachable stops, short-circuiting on an optional target."""
    return frontier(cfg.succ, (start,), stops, target)


def frontier(edges, starts, stops, target=None):
    """First encountered barriers along forward or reverse graph edges."""
    hits = set()
    pending = list(starts)
    seen = set()
    while pending:
        i = pending.pop()
        if i == target:
            return {i}
        if i in stops:
            hits.add(i)
        elif i not in seen:
            seen.add(i)
            pending.extend(edges[i])
    return hits


def _path(cfg, start, end, blocked):
    """Reach end without crossing an intervening write to the same cell."""
    return end in _first(cfg, start, blocked, end)


class CursorIndex:
    """Match by declaration and exact subscript, chasing unmerged automatic copies."""

    def __init__(self, graph):
        self.graph = graph

        self.reaching = graph.reaching()
        self.stable = graph.own - {
            d.var for d in graph.defs if d.node is not None and not isinstance(d.node, c.Decl)
        }
        self.writes = defaultdict(set)
        self.steps = []
        self.lookups = defaultdict(list)
        self.cells = {}
        for i in self.graph.cfg.order:
            root = self.graph.cfg.nodes[i]
            if root is not None:
                for n in q.walk(root, q.TYPES):
                    self.record(i, n)

    @property
    def unit(self):
        """Parsed translation unit."""
        return self.graph.unit

    def cell(self, n):
        """Only static integers or static arrays with a stable subscript."""
        if not isinstance(n, (c.ArrayRef, c.ID)) or n not in self.unit.sema:
            return None
        if self.unit.sema[n].type.canon not in INTEGERS:
            return None
        if isinstance(n, c.ID):
            sym = self.unit.symbol(n)
            if (
                not sym
                or sym.kind != "VarDecl"
                or (sym.function is not None and sym.storage != "static")
            ):
                return None
        else:
            idx = n.subscript
            if _constant(idx) is None and not (
                isinstance(idx, c.ID) and self.unit.sema[idx].ref in self.stable
            ):
                return None
            if not _base(self.unit, n.name):
                return None
        return q.key(n, self.unit, converted=False)

    def definition(self, i, n):
        """A unique reaching local assignment, including narrowing conversions."""
        if not isinstance(n, c.ID) or n not in self.unit.sema:
            return None
        ref = self.unit.sema[n].ref
        mask = self.reaching[i] & self.graph.mask.get(ref, 0)
        if mask.bit_count() != 1 or ref in self.graph.facts[i].late:
            return None
        d = self.graph.defs[mask.bit_length() - 1]
        if not d.must:
            return None
        if isinstance(d.node, c.Decl) and d.node.init is not None:
            return d.vertex, d.node.init
        if isinstance(d.node, c.Assignment) and d.node.op == "=":
            return d.vertex, d.node.rvalue
        return None

    def source(self, i, n):
        """Follow a unique chain of simple same-type local copies."""
        seen = set()
        while (pair := self.definition(i, n)) and pair not in seen:
            seen.add(pair)
            _, rhs = pair
            if (
                self.unit.sema[rhs].type.canon.removeprefix("const ")
                != self.unit.sema[n].type.canon
            ):
                break
            i, n = pair
        return i, n

    def origins(self, i, n):
        """Trace additive offsets across definitions, stopping at each memory load."""
        pending = [(i, n)]
        seen = set()
        while pending:
            vertex, term = pending.pop()
            if term in seen:
                continue
            seen.add(term)
            if isinstance(term, c.Cast):
                pending.append((vertex, term.expr))
            elif isinstance(term, c.BinaryOp) and term.op in ("+", "-"):
                pending.append((vertex, term.left))
                if term.op == "+":
                    pending.append((vertex, term.right))
            elif key := self.cell(term):
                self.cells[key] = term
                yield key, vertex
            elif source := self.definition(vertex, term):
                pending.append(source)

    def record(self, i, n):
        """Index reads used in subscripts, explicit writes and possible advances."""
        if isinstance(n, c.ArrayRef):
            for term in q.walk(n.subscript, q.TYPES):
                if isinstance(term, (c.ArrayRef, c.ID)):
                    for key, load in self.origins(i, term):
                        self.lookups[key].append((load, i, n))
        dest = q.stored(n)
        if dest is None or (key := self.cell(dest)) is None:
            return
        self.writes[key].add(i)
        if n is not self.graph.cfg.nodes[i] and not isinstance(n, c.UnaryOp):
            return
        step = _step(n)
        vertex = i
        if not step and isinstance(n, c.Assignment) and n.op == "=":
            if source := self.definition(i, n.rvalue):
                vertex, expr = source
                if isinstance(expr, c.BinaryOp):
                    step = _step(c.Assignment("=", dest, expr))
        if step:
            old, stride = step
            origin, src = self.source(vertex, old)
            if self.cell(src) == key:
                self.steps.append((i, dest, key, origin, stride))

    @cached_property
    def guards(self):
        """Branches comparing the consumed element with a constant."""
        cfg = self.graph.cfg
        guards = defaultdict(list)
        for i in cfg.order:
            test = cfg.nodes[i]
            if not (
                isinstance(test, c.BinaryOp) and test.op in ("==", "!=") and len(cfg.succ[i]) == 2
            ):
                continue
            value, limit = test.left, test.right
            if _constant(value) is not None:
                value, limit = limit, value
            sentinel = _constant(limit)
            if sentinel is None:
                continue
            yes, no = cfg.succ[i]
            if test.op == "!=":
                yes, no = no, yes
            guards[self.source(i, value)].append((i, sentinel, yes, no))
        return guards

    def transitions(self, load, lookup, access, advance, writes):
        """Seek a reset on equality and an advance on inequality."""
        cfg = self.graph.cfg
        retries, holds = [], []
        for i, sentinel, yes, no in self.guards.get((lookup, access), ()):
            if not _path(cfg, lookup, i, writes) or not _path(
                cfg, no, advance, writes | {i, lookup}
            ):
                continue
            if _path(cfg, yes, cfg.exit, writes | {i, lookup}):
                holds.append(Hold(i, sentinel))
            retries.extend(_resets(cfg, writes, (i, sentinel, yes), load, advance))
        return tuple(retries), tuple(holds)


def _resets(cfg, writes, branch, load, advance):
    """Follow a reset back to the same load before any competing advance."""
    i, sentinel, yes = branch
    for j in sorted(writes - {advance}):
        reset = cfg.nodes[j]
        if not isinstance(reset, c.Assignment) or reset.op != "=":
            continue
        restart = _constant(reset.rvalue)
        if (
            restart is not None
            and _path(cfg, yes, j, writes | {i})
            and _path(cfg, j, load, writes - {j})
        ):
            yield Retry(i, sentinel, j, restart)


def cursors(graph):
    """Yield candidate transitions, assuming successive calls with the same lane.

    Paths witness possible persistence across return. Unknown aliases, calls and
    correlated predicates require further analysis before any rewrite.
    """
    yield from indexed(CursorIndex(graph))


def indexed(index):
    """Reuse an existing function index."""
    graph = index.graph
    cfg = graph.cfg
    for i, dest, key, origin, stride in index.steps:
        writes = index.writes[key]
        if not _path(cfg, i, cfg.exit, writes - {i}):
            continue
        for load, lookup, access in dict.fromkeys(index.lookups[key]):
            if not _path(cfg, cfg.entry, load, writes):
                continue
            if origin not in (i, load) and not (
                _path(cfg, cfg.entry, origin, writes)
                and (
                    _path(cfg, origin, load, writes)
                    or (_path(cfg, lookup, origin, writes) and _path(cfg, origin, i, writes))
                )
            ):
                continue
            if not _path(cfg, load, lookup, writes) or not _path(cfg, lookup, i, writes):
                continue
            retries, holds = index.transitions(load, lookup, access, i, writes)
            yield Cursor(dest, load, lookup, access, i, stride, retries, holds)


def source_span(unit, node):
    """Half-open source byte offsets of a cursor witness."""
    first, last = unit.range(node)
    return first.offset, last.offset + last.toklen


def source_text(unit, node):
    """Source spelling of a cursor witness."""
    start, end = source_span(unit, node)
    return unit.text[start:end].decode(errors="replace")


def report(graph):
    """JSON witnesses with vertex ids compatible with attribution.graph."""
    unit = graph.unit

    def location(i):
        return {"vertex": i, "line": unit.line(graph.cfg.nodes[i])}

    for cursor in cursors(graph):
        yield {
            "function": graph.fd.decl.name,
            "cell": source_text(unit, cursor.cell),
            "access": source_text(unit, cursor.access),
            "load": location(cursor.load),
            "lookup": location(cursor.lookup),
            "advance": location(cursor.advance),
            "stride": cursor.stride,
            "holds": [{"guard": location(h.guard), "sentinel": h.sentinel} for h in cursor.holds],
            "retries": [
                dict(r._asdict(), guard=location(r.guard), reset=location(r.reset))
                for r in cursor.retries
            ],
        }
