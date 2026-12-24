"""Group persistent player state using register demand and recurring C data flow."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from pycparser import c_ast as c

from . import legible, recurrences, sidnames, sidtaint
from .c import query as q
from .cursors import _path, source_text
from .sidsinks import register_mask

# pylint: disable=protected-access


def _ref(unit, node):
    if isinstance(node, c.ArrayRef):
        node = node.name
        if node in unit.macros:
            return ("view", unit.macros[node])
    if isinstance(node, (c.ID, c.Decl)) and node in unit.sema:
        return unit.sema[node].ref
    return None


def _inputs(index, i, expr):
    """Resolve simple snapshots without chasing values through unrelated calls."""
    for node, kind in sidtaint._terms(expr):
        if kind is None and isinstance(node, (c.ID, c.ArrayRef)):
            _, src = index.source(i, node)
            yield _ref(index.unit, src)


@dataclass
class Facts:  # pylint: disable=too-many-instance-attributes
    """Source witnesses keyed by declaration, including each separate macro view."""

    reads: set = field(default_factory=set)
    writes: set = field(default_factory=set)
    tests: set = field(default_factory=set)
    indices: set = field(default_factory=set)
    steps: set = field(default_factory=set)
    feedback: set = field(default_factory=set)
    controls: set = field(default_factory=set)
    operands: set = field(default_factory=set)
    reloads: set = field(default_factory=set)
    direct: int = 0
    uncertain: bool = False
    comparisons: set = field(default_factory=set)
    arith: set = field(default_factory=set)
    cells: set = field(default_factory=set)
    lookups: set = field(default_factory=set)
    periods: set = field(default_factory=set)


def _accesses(index, i, node, states):
    unit = index.unit
    site = (index.graph.fd.decl.name, unit.line(node))
    excluded = set()
    for n in q.walk(node, q.TYPES):
        if (target := q.stored(n)) is not None:
            ref = _ref(unit, target)
            if ref in states:
                states[ref].writes.add(site)
            if isinstance(n, c.Assignment) and n.op == "=":
                excluded.add(target)
        if isinstance(n, c.ArrayRef):
            ref = _ref(unit, n)
            if ref in states and isinstance(n.subscript, c.Constant):
                states[ref].cells.add(n.subscript.value)
            if ref in states and n not in excluded and not isinstance(n.subscript, c.Constant):
                states[ref].lookups.add(site)
            excluded.update(q.walk(n.name))
        if n not in excluded and isinstance(n, (c.ID, c.ArrayRef)):
            ref = _ref(unit, n)
            if ref in states:
                states[ref].reads.add(site)
    if len(index.graph.cfg.succ[i]) > 1:
        for ref in _inputs(index, i, node):
            if ref in states:
                states[ref].tests.add(site)


def _copies(node):
    if isinstance(node, c.Decl) and node.init is not None:
        return node, node.init
    if isinstance(node, c.Assignment) and node.op == "=":
        return node.lvalue, node.rvalue
    return None, None


def _direct(index, i, node, states, analysis):
    mask, evidence = register_mask(index, i, node)
    if not mask or (analysis.trusted and evidence == "unresolved"):
        return
    analysis.outputs[index.graph.fd.decl.name] |= mask
    _, src = index.source(i, q.arguments(node)[1])
    ref = _ref(index.unit, src)
    if ref in states:
        states[ref].direct |= mask
        states[ref].uncertain |= evidence == "unresolved"


@dataclass
class _Analysis:
    trusted: bool
    copies: dict = field(default_factory=lambda: defaultdict(set))
    outputs: dict = field(default_factory=lambda: defaultdict(int))


def _index(index, states, analysis):
    cfg = index.graph.cfg
    unit = index.unit
    for i in cfg.order:
        node = cfg.nodes[i]
        if node is None:
            continue
        _accesses(index, i, node, states)
        _direct(index, i, node, states, analysis)
        dest, expr = _copies(node)
        if dest is not None:
            ref = _ref(unit, dest)
            if ref not in states and ref is not None:
                analysis.copies[ref].add(_ref(unit, index.source(i, expr)[1]))
        if isinstance(node, c.UnaryOp) or isinstance(node, c.Assignment) and node.op != "=":
            analysis.copies[_ref(unit, q.stored(node))].add(None)
    _steps(index, states)


def _steps(index, states):
    cfg = index.graph.cfg
    unit = index.unit
    name = index.graph.fd.decl.name
    for i, dest, key, _, step in index.steps:
        ref = _ref(unit, dest)
        if ref in states:
            state = states[ref]
            state.steps.add((name, unit.line(cfg.nodes[i]), step))
            for _, j, _ in index.lookups[key]:
                state.indices.add((name, unit.line(cfg.nodes[j])))


def _feedback(graph, states):
    for loop in graph.loops():
        idx, _, store = graph.points[loop.store]
        ref = _ref(idx.unit, q.stored(store))
        if ref not in states:
            continue
        state = states[ref]
        for vertex, (sign, _) in loop.math.items():
            idx, i, node = graph.points[vertex]
            state.feedback.add((idx.graph.fd.decl.name, idx.unit.line(node), sign))
            for src in _inputs(idx, i, node):
                if src in states and src != ref:
                    states[src].operands.add(ref)
            state.arith.add(vertex)
            _related(graph, vertex, ref, states)


def _related(graph, vertex, ref, states):
    idx, i, node = graph.points[vertex]
    for expr in q.walk(node):
        if isinstance(expr, c.BinaryOp) and expr.op in ("<", ">", ">=", "<="):
            for src in _inputs(idx, i, expr):
                if src in states and src != ref:
                    states[ref].comparisons.add((src, vertex))
    for test, _ in graph.arms[vertex]:
        controller, j, condition = graph.points[test]
        for src in _inputs(controller, j, condition):
            if src in states and src != ref:
                states[src].controls.add(ref)


def _coupling(graph, states, rows):
    """Mark comparison dependencies between accumulator updates without conflating storage."""
    pairs = []
    for ref, state in states.items():
        for src, vertex in state.comparisons:
            if not states[src].arith.intersection(recurrences._reachable(graph.data, [vertex])):
                continue
            pair = {
                "source": rows[src]["original"],
                "target": rows[ref]["original"],
                "comparison": graph.site(vertex),
            }
            if pair not in pairs:
                pairs.append(pair)
    return sorted(pairs, key=lambda p: (p["source"], p["target"], p["comparison"]["line"]))


def _reloads(graph, states):
    """Require a decrement of the same cell on every path to the reload test."""
    for vertex in graph.keys:
        idx, i, node = graph.points[vertex]
        dest = q.stored(node)
        key = idx.cell(dest)
        ref = _ref(idx.unit, dest)
        if not key or ref not in states or not isinstance(node, c.Assignment) or node.op != "=":
            continue
        if any(idx.cell(idx.source(i, n)[1]) == key for n, _ in sidtaint._terms(node.rvalue)):
            continue
        steps = {j for j, _, cell, _, stride in idx.steps if cell == key and stride == -1}
        if not steps or i in steps:
            continue
        cfg = idx.graph.cfg
        for test, _ in graph.arms[vertex]:
            other, j, cond = graph.points[test]
            if other is not idx or _path(cfg, cfg.entry, j, steps):
                continue
            if any(idx.cell(idx.source(j, n)[1]) == key for n, _ in sidtaint._terms(cond)):
                states[ref].reloads.add((idx.graph.fd.decl.name, idx.unit.line(node)))
                states[ref].periods.add(source_text(idx.unit, node.rvalue))


def _role(state):  # pylint: disable=too-many-return-statements
    strides = {step for _, _, step in state.steps}
    if len(state.cells) > 1:
        return "table" if state.reads and not state.writes else None
    if state.indices:
        return "cursor"
    if state.direct and state.writes:
        return "buffer"
    if state.controls and strides == {-1} and not state.reloads and not state.direct:
        return "update_guard"
    if strides == {-1} and state.tests and not state.direct:
        return "countdown" if state.reloads else "decrement_counter"
    if strides == {1} and state.tests and not state.direct:
        return "tick_counter"
    if state.feedback:
        return "accumulator"
    if state.direct:
        return "register_input"
    if state.controls:
        return "update_guard"
    if state.operands:
        return "step_input"
    if state.reads and not state.writes:
        return "lookup" if state.lookups else "play_input"
    return None


def _group(field_name, role):
    if role == "cursor":
        return "streams"
    if field_name:
        for name in ("pulse", "frequency", "cutoff"):
            if field_name.startswith(name):
                return name
        return field_name
    if role in ("countdown", "decrement_counter", "tick_counter"):
        return "timing"
    return "shared"


def _row(row, state, names):
    role = _role(state)
    if state.direct:
        row["field"] = sidnames._label(state.direct)
        row["registers"] = sidtaint.describe(state.direct)
        row["tentative"] = state.uncertain
    field_name = row["field"]
    group = _group(field_name, role)
    if role and role != "play_input":
        prefix = "possible_" if row["tentative"] and field_name else ""
        target = (
            field_name
            if role in ("buffer", "register_input", "table")
            else group if field_name else None
        )
        label = "_".join(filter(None, (target, role, row["original"])))
        row["suggested"] = prefix + label
    row.update(
        group=group,
        state_role=role,
        readers=sorted(state.reads),
        writers=sorted(state.writes),
        tests=sorted(state.tests),
        index_uses=sorted(state.indices),
        steps=sorted(state.steps),
        feedback=sorted(state.feedback),
        reloads=sorted(state.reloads),
        reload_values=sorted(state.periods),
        lookups=sorted(state.lookups),
        controls=sorted(names[k] for k in state.controls),
        operand_for=sorted(names[k] for k in state.operands),
    )


def _functions(unit, states, rows, outputs, entry):  # pylint: disable=too-many-locals
    updates = defaultdict(set)
    for ref, state in states.items():
        for fn, _ in state.writes:
            updates[fn].add(ref)
    for fd in unit.functions:
        name = fd.decl.name
        if name == entry or not legible.opaque([name]):
            continue
        mask = outputs[name]
        fields = {i % 7 for i in range(21) if mask & (1 << i)}
        groups = {rows[k]["group"] for k in updates[name]}
        label = None
        if len(fields) == 7 and mask < 1 << 21 and not updates[name]:
            label = "write_voice"
        elif mask and (field_name := sidnames._label(mask)):
            label = "write_" + field_name
        elif len(groups) == 1 and "shared" not in groups and not mask:
            label = "update_" + groups.pop()
        if label:
            ref = unit.sema[fd].ref
            rows[ref] = {
                "original": name,
                "scope": "function",
                "line": unit.line(fd),
                "suggested": f"{label}_{name}",
                "registers": sidtaint.describe(mask),
            }


def _propagate(rows, states, copies):
    for dest, sources in copies.items():
        if dest not in rows or len(sources) != 1:
            continue
        ref = next(iter(sources))
        if ref in states and rows[ref]["suggested"]:
            row = rows[dest]
            row["snapshot_of"] = rows[ref]["original"]
            row["suggested"] = "saved_" + rows[ref]["suggested"] + "_" + row["original"]
            row["tentative"] = rows[ref]["tentative"]


def _program(unit, entry, trusted):
    """Share the repeated-play graph between arithmetic and register analysis."""
    if entry not in {fd.decl.name for fd in unit.functions}:
        raise ValueError(f"entry function {entry} not found")
    reads = set()
    deps = sidtaint._Dependencies(sidtaint._Program(unit, entry), reads)
    graph = recurrences._Graph(deps, trusted)
    all_masks = sidtaint._collect(reads, graph.masks)
    resolved = all_masks if trusted else sidtaint._collect(reads, deps.masks(True))
    spans = sidnames._locations(unit)
    rows = dict(sidnames._suggestions(unit, spans, (resolved, all_masks)))
    return deps.program, graph, spans, rows


def _compact(rows):
    """Drop disambiguators only for unique state labels, retaining input identity in the ledger."""
    names = Counter()
    for row in rows.values():
        if row["scope"] != "local" and row["suggested"]:
            names[row["suggested"].removesuffix("_" + row["original"])] += 1
    for row in rows.values():
        label = row["suggested"]
        if not label:
            continue
        if row["scope"] != "local":
            stem = label.removesuffix("_" + row["original"])
            if names[stem] == 1:
                row["suggested"] = stem


def _groups(rows, states):
    names = {k: rows[k]["original"] for k in states}
    groups = defaultdict(list)
    for key, state in states.items():
        _row(rows[key], state, names)
        groups[rows[key]["group"]].append(names[key])
    for key, state in states.items():
        row = rows[key]
        if row["state_role"] == "countdown" and any(
            states[child].steps for child in state.controls
        ):
            row["suggested"] = "scheduler_" + row["suggested"]
    return {k: sorted(v) for k, v in groups.items()}


def recover(unit, entry="cgen_play", *, trusted=False):
    """Compute structural roles, register groups and forward aliases."""
    program, graph, spans, rows = _program(unit, entry, trusted)
    states = {key: Facts() for key, row in rows.items() if row["scope"] != "local"}
    analysis = _Analysis(trusted)
    for index in program.indices.values():
        _index(index, states, analysis)
    _feedback(graph, states)
    _reloads(graph, states)
    groups = _groups(rows, states)
    _functions(unit.c, states, rows, analysis.outputs, entry)
    _compact(rows)
    _propagate(rows, states, analysis.copies)
    data, ledger = sidnames.render(unit, spans, rows.items())
    return data, {
        "entry": entry,
        "groups": groups,
        "symbols": ledger,
        "couplings": _coupling(graph, states, rows),
    }


def annotate(unit, report):
    """Explain state at its first occurrence, retaining the original identifiers."""
    labels = defaultdict(list)
    for row in report["symbols"]:
        alias = row["suggested"]
        if not alias or row["scope"] == "local" and "snapshot_of" not in row:
            continue
        labels[row["line"]].append(f"{row['original']} = {alias}")
    return sidtaint.comment_lines(unit, labels)
