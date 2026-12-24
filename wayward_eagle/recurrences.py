"""Register-attributed arithmetic feedback across successive play invocations."""

from collections import defaultdict
from functools import reduce
from operator import or_
from typing import NamedTuple

from pycparser import c_ast as c

from .c import query as q
from .c.flow import parameters
from .cursors import source_text, _constant, _path
from .sidtaint import _Dependencies, _Program, _storage, _terms, describe, comment_lines
from .streamguards import Guards


def _reachable(edges, starts):
    seen = set()
    todo = list(starts)
    while todo:
        v = todo.pop()
        if v not in seen:
            seen.add(v)
            todo.extend(edges.get(v, ()))
    return seen


def _arithmetic(node):
    """Signed steps, excluding calculations in subscripts and predicates."""
    if isinstance(node, c.Assignment):
        if node.op in ("+=", "-="):
            return node.op[0], _constant(node.rvalue)
        node = node.rvalue
    elif isinstance(node, c.Decl):
        node = node.init
    elif isinstance(node, c.Return):
        node = node.expr
    elif isinstance(node, c.UnaryOp) and node.op in q.INC_DEC:
        return node.op[0] if node.op[0] != "p" else node.op[1], 1
    while isinstance(node, c.Cast) or isinstance(node, c.BinaryOp) and node.op == ">>":
        node = node.expr if isinstance(node, c.Cast) else node.left
    if isinstance(node, c.BinaryOp) and node.op in ("+", "-"):
        return node.op, _constant(node.right)
    return None


class _Loop(NamedTuple):
    store: int
    key: tuple
    math: dict
    mask: int
    guard: int


def _bindings(program):
    """Project unmodified lane parameters with a unique typed caller binding."""
    choices = defaultdict(set)
    for (v, call), name in program.calls.items():
        caller = program.indices[program.cfg.nodes[v][0]]
        child = program.indices[name]
        sema = child.unit.sema
        for param, arg in zip(parameters(child.graph.fd), q.arguments(call)):
            if param not in sema or sema[param].ref not in child.stable:
                continue
            target = None
            if (
                isinstance(arg, c.ID)
                and sema[arg].ref in caller.graph.own
                and sema[arg].type.canon == sema[param].type.canon
            ):
                target = (arg.name, sema[arg].ref)
            choices[param.name, sema[param].ref].add(target)
    return {
        key: next(iter(values))
        for key, values in choices.items()
        if len(values) == 1 and None not in values
    }


def _project(key, bindings):
    """Preserve the typed subscript tree, substituting only bound declarations."""
    kind, attrs, children = key
    if kind == "ID":
        seen = set()
        while attrs[:2] in bindings and attrs[:2] not in seen:
            seen.add(attrs[:2])
            attrs = bindings[attrs[:2]] + attrs[2:]
    return kind, attrs, tuple(_project(child, bindings) for child in children)


class _Graph:  # pylint: disable=too-many-instance-attributes
    """Separate reaching memory edges that can span the play boundary."""

    def __init__(self, deps, trusted):
        self.points = {v: (index, i, node) for _, v, index, i, node in deps.program.points()}
        self.masks = deps.masks(trusted)
        self.keys = {}
        self.data = defaultdict(set)
        self.incoming = defaultdict(set)
        self.control = defaultdict(set)
        self.arms = defaultdict(set)
        self.parents = defaultdict(set)
        self._connect(deps)
        self._conditions(deps)

    def _connect(self, deps):
        memory = deps.memory
        incoming = memory.incoming(deps.program.cfg)
        surviving = defaultdict(int)
        for bit, v in enumerate(memory.writers):
            surviving[v] |= 1 << bit
        bindings = _bindings(deps.program)
        for v, (idx, _, node) in self.points.items():
            if key := _storage(idx, q.stored(node)):
                if key[1] is None:
                    lane = q.key(q.stored(node).subscript, idx.unit, converted=False)
                    key = (key[0], _project(lane, bindings))
                self.keys[v] = key
        for v, links in deps.edges.items():
            for w, role in links:
                if role == "control" or isinstance(w, tuple) and w[0] == "exec":
                    self.control[v].add(w)
                elif role is None:
                    if isinstance(v, tuple) and v[0] == "exec":
                        self.control[v].add(w)
                    elif w in surviving and isinstance(v, int) and incoming[v] & surviving[w]:
                        self.incoming[v].add(w)
                    else:
                        self.data[v].add(w)

    def _conditions(self, deps):
        guards = {n: Guards(idx) for n, idx in deps.program.indices.items()}
        callers = defaultdict(set)
        for (v, call), child in deps.program.calls.items():
            entry = deps.program.indices[child].graph.cfg.entry
            callers[deps.program.blocks[call][entry]].add(v)
        for block, v, index, i, _ in deps.program.points():
            cfg = index.graph.cfg
            for j, k in guards[index.graph.fd.decl.name].branches(i):
                self.arms[v].add((block[j], cfg.succ[j].index(k)))
            self.parents[v] = callers[block[cfg.entry]]

    def site(self, v):
        """Describe a source site without losing its enclosing function."""
        index, _, node = self.points[v]
        return {
            "function": index.graph.fd.decl.name,
            "line": index.unit.line(node),
            "statement": source_text(index.unit, node),
        }

    def tests(self, vertices):
        """Possible governing predicates including the callers of each operation."""
        result = set()
        for v in _reachable(self.control, vertices):
            if v in self.points:
                idx, i, _ = self.points[v]
                if len(idx.graph.cfg.succ[i]) > 1:
                    result.add(v)
        return result

    def sources(self, vertices):
        """Persistent inputs reachable via data edges up to the previous invocation."""
        return {
            w for v in _reachable(self.data, vertices) for w in self.incoming[v] if w in self.keys
        }

    def _compatible(self, store, load):
        index, _, root = self.points[store]
        dest = q.stored(root)
        if not isinstance(dest, c.ArrayRef):
            return True
        reader, i, expr = self.points[load]
        if reader is index and (stable := index.cell(dest)):
            if not _path(index.graph.cfg, index.graph.cfg.entry, i, index.writes[stable]):
                return False
        return any(
            isinstance(x, c.ArrayRef)
            and kind is None
            and q.key(x, reader.unit, converted=False) == q.key(dest, index.unit, converted=False)
            for x, kind in _terms(expr)
        )

    def operands(self, math, stores):
        """Retain source expressions even for tables without any play-time stores."""
        bases = {self.keys[v][0] for v in stores}
        fields = {v for v in self.sources(math) if self.keys[v][0] not in bases}
        result = set(self.fields(fields))
        for v in _reachable(self.data, math):
            if v not in self.points:
                continue
            idx, _, node = self.points[v]
            for x, kind in _terms(node):
                if (
                    kind is None
                    and isinstance(x, c.ArrayRef)
                    and q.key(x.name, idx.unit, converted=False) not in bases
                ):
                    result.add(source_text(idx.unit, x))
        return sorted(result)

    def loops(self):
        """Retain arithmetic only on data paths back to a surviving definition."""
        forward = defaultdict(set)
        for v, sources in self.data.items():
            for w in sources:
                forward[w].add(v)
        readers = defaultdict(set)
        for v, stores in self.incoming.items():
            for w in stores:
                readers[w].add(v)
        for v, key in self.keys.items():
            value = self.masks.get((v, "value"), 0)
            guard = self.masks.get((v, "guard"), 0)
            if not (value or guard) or v not in readers:
                continue
            loads = {w for w in readers[v] if self._compatible(v, w)}
            if not loads:
                continue
            path = _reachable(self.data, [v]) & _reachable(forward, loads)
            math = {
                x: op for x in path if x in self.points and (op := _arithmetic(self.points[x][2]))
            }
            if math:
                yield _Loop(v, key, math, value, guard)

    def sites(self, vertices):
        """Collapse multiple contexts of the same source operation."""
        unique = {self.points[v][2]: self.site(v) for v in sorted(vertices) if v in self.points}
        return sorted(unique.values(), key=lambda x: (x["line"], x["statement"]))

    def fields(self, vertices):
        """Storage spelling of each persistent write."""
        return sorted(
            {source_text(self.points[v][0].unit, q.stored(self.points[v][2])) for v in vertices}
        )


def _directions(graph, loops):
    by_test = defaultdict(lambda: defaultdict(set))
    for loop in loops:
        for v, (sign, _) in loop.math.items():
            for context in _reachable(graph.parents, [v]):
                for test, arm in graph.arms[context]:
                    by_test[test][sign].add(arm)
    return {
        test
        for test, arms in by_test.items()
        if arms["+"] and arms["-"] and arms["+"].isdisjoint(arms["-"])
    }


def _links(graph, by_key, paired):
    links = defaultdict(set)
    owners = defaultdict(set)
    for key in paired:
        for loop in by_key[key]:
            for vertex in loop.math:
                owners[vertex].add(key)
    for keys in owners.values():
        for key in keys:
            links[key].update(keys)
    for key, tests in paired.items():
        math = {v for loop in by_key[key] for v in loop.math}
        guards = {j for v in math for j, _ in graph.arms[v]}
        for source in graph.sources(guards | math):
            low = graph.keys[source]
            if low[0] != key[0] and low in paired and paired[low] & tests:
                links[key].add(low)
                links[low].add(key)
    return links


def _groups(graph, loops):
    by_key = defaultdict(list)
    for loop in loops:
        if loop.mask:
            by_key[loop.key].append(loop)
    paired = {key: tests for key, group in by_key.items() if (tests := _directions(graph, group))}
    links = _links(graph, by_key, paired)
    seen = set()
    for key in paired:
        if key not in seen:
            group = _reachable(links, [key])
            seen.update(group)
            yield [loop for k in paired if k in group for loop in by_key[k]]


def _required(graph, vertices):
    return {j for p in _reachable(graph.parents, vertices) for j, _ in graph.arms[p]}


def _counter_evidence(graph, counters, key, matches):
    tests = matches[key]
    boundaries = set().union(*matches.values())
    updates = {x.store for x in counters if x.key == key}
    alternatives = {v for v, k in graph.keys.items() if k == key and v not in updates}
    functions = {graph.points[v][0] for v in updates}
    other = {
        v
        for v, k in graph.keys.items()
        if k[0] == key[0] and isinstance(key[1], tuple) and graph.points[v][0] not in functions
    }
    reloads = {v for v in alternatives if tests & _required(graph, [v])}
    gates = {
        j
        for j in _required(graph, reloads)
        if j in boundaries or boundaries & _required(graph, [j])
    }
    return {
        "fields": graph.fields(updates),
        "updates": graph.sites(updates),
        "tests": graph.sites(tests),
        "reloads": graph.sites(reloads),
        "other_writes": graph.sites((alternatives | other) - reloads),
        "reload_tests": graph.sites(gates),
    }


def _counters(graph, counters, mask, tests):
    matches = defaultdict(set)
    for test in tests:
        for v in graph.sources([test]):
            if v in counters and counters[v].guard & mask:
                matches[counters[v].key].add(test)
    return [_counter_evidence(graph, counters.values(), key, matches) for key in matches]


def _report(graph, group, counters):
    stores = {x.store for x in group}
    mask = reduce(or_, (x.mask for x in group))
    math = {v: sign for x in group for v, (sign, _) in x.math.items()}
    selectors = _directions(graph, group)
    state = graph.sources(math) - stores
    inputs = graph.sources(selectors) - stores
    local = {j for v in math for ctx in [v, *graph.parents[v]] for j, _ in graph.arms[ctx]}
    tests = local | selectors | {j for v in state | inputs for j, _ in graph.arms[v]}
    counts = _counters(graph, counters, mask, tests)
    directions = selectors | {
        j
        for j in local
        if any(w in counters and counters[w].guard & mask for w in graph.sources([j]))
    }
    phases = {sign: graph.sites(v for v, s in math.items() if sign == s) for sign in ("+", "-")}
    callers = {
        p
        for loop in group
        for v in loop.math
        for p in graph.parents[v]
        if graph.points[p][0] is graph.points[loop.store][0]
    }
    return {
        "mask": mask,
        "registers": describe(mask),
        "fields": graph.fields(stores),
        "stores": graph.sites(stores),
        "arithmetic": phases,
        "calls": graph.sites(callers),
        "selectors": graph.sites(directions),
        "operands": graph.operands(math, stores),
        "selector_inputs": graph.fields(inputs),
        "counters": sorted(counts, key=lambda x: x["fields"]),
    }, graph.tests(math)


def analyze(unit, entry="cgen_play", *, trusted=False):
    """Find guarded bidirectional accumulators and candidate shared scheduling tests."""
    if entry not in {fd.decl.name for fd in unit.functions}:
        raise ValueError(f"entry function {entry} not found")
    graph = _Graph(_Dependencies(_Program(unit, entry)), trusted)
    loops = list(graph.loops())
    counters = {x.store: x for x in loops if x.guard and ("-", 1) in x.math.values()}
    groups = []
    shared = defaultdict(lambda: defaultdict(set))
    for group in _groups(graph, loops):
        row, tests = _report(graph, group, counters)
        for v in _reachable(graph.parents, {x for loop in group for x in loop.math}):
            for j, arm in graph.arms[v]:
                shared[j][len(groups)].add(arm)
        row["control"] = graph.sites(tests)
        groups.append(row)
    return {
        "entry": entry,
        "include_unresolved": not trusted,
        "groups": groups,
        "shared_tests": [
            graph.site(t)
            | {
                "groups": sorted(ids),
                "state": graph.fields(graph.sources([t])),
                "arms": {str(i): sorted(a) for i, a in ids.items()},
            }
            for t, ids in sorted(shared.items())
            if len(ids) > 1
        ],
    }


def _labels(group):
    for role in ("stores", "calls", "selectors"):
        for site in group[role]:
            yield site["line"], {
                "stores": "accumulator",
                "calls": "update",
                "selectors": "direction",
            }[role]
    for sign, sites in group["arithmetic"].items():
        for site in sites:
            yield site["line"], "feedback " + sign
    for counter in group["counters"]:
        for role, label in (
            ("tests", "test"),
            ("updates", "decrement"),
            ("reloads", "reload"),
            ("other_writes", "counter write"),
        ):
            for site in counter[role]:
                yield site["line"], label


def annotate(unit, report):
    """Attach source-line witnesses without changing the generated statements."""
    labels = defaultdict(set)
    for i, group in enumerate(report["groups"]):
        for line, role in _labels(group):
            labels[line].add(f"G{i} {role}")
        for site in group["stores"]:
            labels[site["line"]].add(group["registers"])
    for test in report["shared_tests"]:
        labels[test["line"]].add("shared " + ",".join(f"G{i}" for i in test["groups"]))
    return comment_lines(unit, {n: sorted(tags) for n, tags in labels.items()})
