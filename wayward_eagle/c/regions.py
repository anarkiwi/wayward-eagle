"""Outline independent control regions of generated C without expanding its macros."""

from collections import defaultdict
import re
from typing import NamedTuple

from pycparser import c_ast as c

from . import contracts, query as q
from .fixedguard import edits as fixed
from .flow import Flow, solve
from .front import Opaque
from .model import INTEGERS
from .stmt import fresh


class Capture(NamedTuple):
    """Read-only scalar arguments and private temporaries moved to the helper."""

    args: tuple
    temps: tuple


class Region(NamedTuple):
    """A braced region, optionally returning a single early-exit decision."""

    start: int
    stop: int
    capture: Capture
    role: str
    gain: int
    exits: tuple


def _declaration(unit, sym):
    """Source interval of a simple uninitialized declaration on its own line."""
    a, b = unit.range(sym.node)
    left = unit.text.rfind(b"\n", 0, a.offset) + 1
    right = unit.text.find(b"\n", b.offset)
    if a.macro or b.macro or right < 0 or sym.node.init is not None:
        return None
    line = unit.text[left:right].decode().strip()
    if line != f"{sym.type.qual} {sym.name};":
        return None
    return left, right + 1


class _Scope:
    """Liveness and definite definitions across a single-entry region."""

    def __init__(self, unit, fd):
        flow = Flow(unit, fd)
        self.unit = unit
        self.refs = _refs(unit, fd)
        self.cfg = flow.cfg
        self.live = flow.liveness()
        self.bits = {key: 1 << i for i, key in enumerate(sorted(flow.own))}
        gen = [0] * len(self.cfg.nodes)
        kill = gen.copy()
        for d in flow.defs:
            if isinstance(d.node, c.Decl) and d.node.init is None:
                kill[d.vertex] |= self.bits[d.var]
            elif d.must:
                gen[d.vertex] |= self.bits[d.var]
        self.assigned = solve(self.cfg, gen, kill, sum(self.bits.values()))[0]

    def entry(self, nodes):
        """Unique incoming control-flow vertex for a candidate."""
        inside = {
            i for i in self.cfg.order if self.cfg.nodes[i] in nodes or self.cfg.origin[i] in nodes
        }
        entry = [i for i in inside if any(p not in inside for p in self.cfg.pred[i])]
        return entry[0] if len(entry) == 1 else None

    def capture(self, body, nodes):
        """Move private scratch only when it cannot carry a value across calls."""
        start = self.entry(nodes)
        if start is None:
            return None
        args, temps = [], []
        writes = q.writes(body)
        for key, uses in self.refs.items():
            sym = self.unit.symbols[key]
            if sym.node in nodes or uses.isdisjoint(nodes):
                continue
            if key not in self.bits or sym.type.canon not in INTEGERS or sym.attrs or not sym.node:
                return None
            if sym.name not in writes and self.bits[key] & self.assigned[start]:
                args.append(sym)
            elif uses <= nodes and sym.kind == "VarDecl" and key not in self.live[start]:
                span = _declaration(self.unit, sym)
                if not span:
                    return None
                temps.append(span)
            else:
                return None
        return Capture(tuple(args), tuple(temps))


def _blocks(fd):
    """Direct loop and branch bodies with their cognitive nesting depth."""
    for part in q.cognitive_parts(fd.body):
        n = part.node
        if isinstance(n, c.If):
            for block in (n.iftrue, n.iffalse):
                if isinstance(block, c.Compound):
                    yield block, len(part.ancestors) + 1, "branch"
        elif isinstance(n, q.LOOPS) and isinstance(n.stmt, c.Compound):
            yield n.stmt, len(part.ancestors) + 1, "step"


def _outside(block):
    """Jumps that would lose their loop or switch on extraction."""
    for n in q.walk(block, (*q.LOOPS, c.Switch)):
        if isinstance(n, (c.Break, c.Continue, c.Case, c.Default)):
            return True
    return any(isinstance(n, c.Continue) for n in q.walk(block, q.LOOPS))


def _exits(unit, nodes):
    """Locations of plain early returns. Reject jumps with external targets."""
    exits = []
    for n in nodes:
        if isinstance(n, (c.Label, c.Goto, c.Typedef, c.CompoundLiteral, Opaque)):
            return None
        if isinstance(n, c.Return):
            if n.expr is not None or unit.source(n) != "return":
                return None
            exits.append(unit.range(n)[0].offset)
        if isinstance(n, c.Decl) and (
            n.storage or not n.name or not unit.symbol(n) or unit.symbol(n).attrs
        ):
            return None
    return tuple(exits)


def _refs(unit, fd):
    refs = defaultdict(set)
    for n in q.walk(fd.body):
        if isinstance(n, c.ID):
            sym = unit.symbol(n)
            if sym and sym.function is not None:
                refs[sym.id].add(n)
    return refs


def _gain(unit, body, depth, guards):
    """Charge only controls still present after the guard edits."""
    gain = 0
    for part in q.cognitive_parts(body):
        if part.kind in ("else", "else-if", "goto", "&&", "||"):
            continue
        info = unit.info(part.node)
        if info and info.begin and not any(a <= info.begin.offset < b for a, b, _ in guards):
            gain += depth
    return gain


def _candidates(unit, fd, guards):
    if any(
        isinstance(n, (c.Typedef, c.Struct, c.Union, c.Enum, Opaque))
        or isinstance(n, c.ID)
        and (
            n.name == fd.decl.name
            or n.name.startswith("__builtin_")
            or n.name in {"alloca", "setjmp", "longjmp"}
        )
        for n in q.walk(fd.body)
    ):
        return
    scope = None
    for body, depth, role in _blocks(fd):
        if not unit.source(body) or _outside(body):
            continue
        gain = _gain(unit, body, depth, guards)
        if gain <= 0:
            continue
        nodes = set(q.walk(body))
        exits = _exits(unit, nodes)
        if exits is None or exits and gain <= depth + 1:
            continue
        if scope is None:
            scope = _Scope(unit, fd)
        capture = scope.capture(body, nodes)
        if capture is not None:
            first, last = unit.range(body)
            yield Region(
                first.offset,
                last.offset + 1,
                capture,
                role,
                gain - (depth + 1 if exits else 0),
                exits,
            )


def _select(candidates):
    """Maximum nesting removed by disjoint regions, preferring fewer calls on ties."""
    best = []
    for region in sorted(candidates, key=lambda r: r.start, reverse=True):
        end = len(best)
        while end and best[end - 1].start < region.stop:
            end -= 1
        if region.gain >= sum(r.gain for r in best[end:]):
            best[end:] = [region]
    return reversed(best)


def _splice(text, start, stop, edits):
    result = bytearray()
    for a, b, new in sorted(edits, key=lambda edit: edit[:2]):
        if a < start or b > stop:
            raise ValueError("overlapping source edits")
        result.extend(text[start:a])
        result.extend(new)
        start = b
    result.extend(text[start:stop])
    return bytes(result)


def _indent(text, a):
    lead = text[text.rfind(b"\n", 0, a) + 1 : a]
    return lead[: len(lead) - len(lead.lstrip())]


def _render(text, region, name, inside):
    a, b, capture = region.start, region.stop, region.capture
    exits = region.exits
    params = ", ".join(f"{s.type.qual} {s.name}" for s in capture.args) or "void"
    call = f"{name}({', '.join(s.name for s in capture.args)})"
    pad = _indent(text, a)
    inside.extend((x, x + 6, b"return 1") for x in exits)
    body = _splice(text, a + 1, b - 1, inside).replace(b"\n" + pad, b"\n")
    declarations = b"".join(b"\n  " + text[l:r].strip() for l, r in capture.temps)
    head = (
        b"static inline __attribute__((always_inline)) "
        + f"{'int' if exits else 'void'} {name}({params}) {{".encode()
    )
    end = b"  return 0;\n}\n" if exits else b"}\n"
    call = f"if ({call}) return;" if exits else call + ";"
    return (
        head + declarations + body + end,
        b"{\n" + pad + b"  " + call.encode() + b"\n" + pad + b"}",
    )


def _plan(unit, fd, taken, checks):
    guards = list(fixed(unit, fd)) + checks
    edits = list(guards)
    helpers = []
    for region in _select(_candidates(unit, fd, guards)):
        a, b = region.start, region.stop
        if any(x <= a < y or x < b <= y for x, y, _ in guards):
            continue
        inside = [e for e in edits if a <= e[0] < b]
        if any(x <= ret < y for ret in region.exits for x, y, _ in inside):
            continue
        edits = [e for e in edits if e not in inside]
        name = fresh(fd.decl.name + "_" + region.role, taken)
        taken.add(name)
        helper, call = _render(unit.text, region, name, inside)
        helpers.append(helper)
        edits.append((a, b, call))
        edits.extend((l, r, b"") for l, r in region.capture.temps)
    if helpers:
        pos = unit.range(fd)[0].offset
        edits.append((pos, pos, b"".join(helpers)))
    return edits


def rewrite(unit):
    """Return the generated C with closed control regions extracted."""
    if any(t in unit.text for t in (b"__LINE__", b"__COUNTER__", b"__INCLUDE_LEVEL__")):
        return unit.text
    taken = set(re.findall(r"\b\w+\b", unit.text.decode(errors="replace")))
    taken.update(s.name for s in unit.symbols.values())
    edits = []
    checks = contracts.edits(unit, taken)
    for fd in unit.functions:
        if contracts.eligible(unit, fd):
            edits.extend(_plan(unit, fd, taken, checks.get(fd, [])))
    return _splice(unit.text, 0, len(unit.text), edits)
