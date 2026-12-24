"""Backwards SID register dependencies over a repeated play invocation."""

from collections import Counter, defaultdict, deque

from pycparser import c_ast as c

from .c import query as q
from .c.flow import CFG, bits, parameters, solve
from .cursors import CursorIndex, _base, _constant, source_text
from .sidsinks import register_mask

KINDS = ("value", "control", "address", "guard")


def _controls(cfg):
    """A branch controls what postdominates a successor but not the branch."""
    gen = [1 << i for i in range(len(cfg.nodes))]
    post, _ = solve(cfg, gen, [0] * len(gen), sum(gen), forward=False)
    result = defaultdict(set)
    for i in cfg.order:
        if len(cfg.succ[i]) > 1:
            for j in cfg.succ[i]:
                for k in bits(post[j] & ~post[i]):
                    result[k].add(i)
    return result


def _storage(index, node):
    if isinstance(node, c.ID):
        if index.cell(node):
            return (index.unit.sema[node].ref, 0)
    elif isinstance(node, c.ArrayRef) and _base(index.unit, node.name):
        return (q.key(node.name, index.unit, converted=False), _constant(node.subscript))
    return None


def _propagate(edges, seeds):
    """Propagate only previously unseen bits per dependency and category."""
    masks = defaultdict(int)
    pending = deque(seeds)
    while pending:
        vertex, kind, mask = pending.popleft()
        delta = mask & ~masks[vertex, kind]
        if delta:
            masks[vertex, kind] |= delta
            for source, category in edges.get(vertex, ()):
                pending.append((source, category or kind, delta))
    return masks


class _Program:
    """One CFG instance per syntactic call site, including recursive sites."""

    def __init__(self, unit, entry):
        self.cfg = CFG()
        self.indices = {}
        self.calls = {}
        self.after = {}
        self.blocks = {}
        defs = {f.decl.name: f for f in unit.functions}
        pending = [(None, entry)]
        while pending:
            context, name = pending.pop()
            if context in self.blocks:
                continue
            if name not in self.indices:
                self.indices[name] = CursorIndex(unit.flow(defs[name]))
            cfg = self.indices[name].graph.cfg
            block = self.blocks[context] = {i: self.cfg.add((name, i)) for i in cfg.order}
            for i, v in block.items():
                if cfg.nodes[i] is not None:
                    for call in q.calls(cfg.nodes[i]):
                        child = q.callee(call)
                        if (
                            child in defs
                            and child != "io_write"
                            and unit.c.sema[call.name].ref == unit.c.sema[defs[child]].ref
                        ):
                            self.calls[v, call] = child
                            pending.append((call, child))
        self.connect(entry)

    def connect(self, entry):
        """Link play invocations and return each child to its call site."""
        graph = self.cfg
        root = self.indices[entry].graph.cfg
        start = self.blocks[None][root.entry]
        graph.succ[graph.entry] = [start]
        if root.exit in self.blocks[None]:
            graph.succ[self.blocks[None][root.exit]] = [start, graph.exit]
        self._links(graph)

    def _links(self, graph):
        for block in self.blocks.values():
            for i, v in block.items():
                name, _ = graph.nodes[v]
                cfg = self.indices[name].graph.cfg
                tail = v
                node = cfg.nodes[i]
                for call in q.calls(node) if node else ():
                    if (child := self.calls.get((v, call))) is None:
                        continue
                    sub = self.indices[child].graph.cfg
                    instance = self.blocks[call]
                    graph.succ[tail].append(instance[sub.entry])
                    if sub.exit not in instance:
                        break
                    tail = instance[sub.exit]
                else:
                    if tail != v:
                        self.after[v] = graph.add(None)
                        graph.succ[tail].append(self.after[v])
                        tail = self.after[v]
                    graph.succ[tail].extend(block[j] for j in cfg.succ[i])

    def points(self):
        """Original statement and function context for each reachable copy."""
        for block in self.blocks.values():
            for i, v in block.items():
                if v in self.cfg.reachable:
                    name, _ = self.cfg.nodes[v]
                    index = self.indices[name]
                    node = index.graph.cfg.nodes[i]
                    if node is not None:
                        yield block, v, index, i, node


class _Memory:
    """Reaching static stores across calls and from one play exit to the next."""

    def __init__(self, program):
        gen = [0] * len(program.cfg.nodes)
        kill = gen.copy()
        self.locations = defaultdict(int)
        self.bases = defaultdict(int)
        self.writers = []
        exact = {}
        for _, v, index, _, root in program.points():
            for x in q.walk(root, q.TYPES):
                if key := _storage(index, q.stored(x)):
                    bit = 1 << len(self.writers)
                    self.writers.append(v)
                    end = program.after.get(v, v) if x is root else v
                    gen[end] |= bit
                    self.locations[key] |= bit
                    self.bases[key[0]] |= bit
                    if x is root and key[1] is not None:
                        exact[end] = key
        for v, key in exact.items():
            kill[v] = self.locations[key]
        self.reaching = solve(program.cfg, gen, kill)[0]
        self.kill = kill

    def incoming(self, cfg):
        """Stores surviving a play exit and reaching each point from the next entry."""
        gen = [0] * len(cfg.nodes)
        gen[cfg.entry] = self.reaching[cfg.exit]
        return solve(cfg, gen, self.kill)[0]

    def reads(self, v, key):
        """A dynamic index may select any written lane of the same array."""
        base, lane = key
        match = self.match(base, lane)
        return (self.writers[b] for b in bits(self.reaching[v] & match))

    def match(self, base, lane):
        """Candidate writer bits for an array family or exact cell."""
        return (
            self.bases[base]
            if lane is None
            else self.locations[base, lane] | self.locations[base, None]
        )


def _terms(expr, kind=None):
    """Separate address and predicate dependencies from the selected value."""
    if expr is None:
        return
    if isinstance(expr, c.Decl):
        yield from _terms(expr.init, kind)
    elif isinstance(expr, c.Assignment):
        if expr.op != "=":
            yield from _terms(expr.lvalue, kind)
        elif not isinstance(expr.lvalue, c.ID):
            for x in q.kids(expr.lvalue):
                yield from _terms(x, "address")
        yield from _terms(expr.rvalue, kind)
    elif isinstance(expr, c.TernaryOp):
        yield from _terms(expr.cond, "control")
        yield from _terms(expr.iftrue, kind)
        yield from _terms(expr.iffalse, kind)
    elif isinstance(expr, c.ArrayRef):
        yield expr, kind
        yield from _terms(expr.subscript, "address")
        yield from _terms(expr.name, "address")
    elif isinstance(expr, (c.ID, c.FuncCall)):
        yield expr, kind
    elif isinstance(expr, c.UnaryOp) and expr.op == "*":
        yield from _terms(expr.expr, "address")
    else:
        for x in (n for n in q.kids(expr) if not isinstance(n, q.TYPES)):
            yield from _terms(x, kind)


class _Dependencies:
    """Demand edges from results to operands, call arguments and controlling tests."""

    def __init__(self, program, reads=None):
        self.reads = reads
        self.program = program
        self.memory = _Memory(program)
        self.edges = defaultdict(set)
        self.seeds = []
        self.outputs = {}
        self.build()

    def _read(self, block, v, index, i, x):
        if isinstance(x, c.FuncCall):
            if (child := self.program.calls.get((v, x))) is not None:
                cfg = self.program.indices[child].graph.cfg
                for j, w in self.program.blocks[x].items():
                    if isinstance(cfg.nodes[j], c.Return):
                        yield w
        elif key := _storage(index, x):
            yield from self.memory.reads(v, key)
        elif isinstance(x, c.ID) and x in index.unit.sema:
            ref = index.unit.sema[x].ref
            graph = index.graph
            for bit in bits(index.reaching[i] & graph.mask.get(ref, 0)):
                d = graph.defs[bit]
                if d.node is None:
                    yield (block[d.vertex], ref)
                else:
                    yield block[d.vertex]

    def _expr(self, target, point, expr, kind=None):
        block, v, index, i, _ = point
        for x, role in _terms(expr, kind):
            if self.reads is not None:
                obj = x.name if isinstance(x, c.ArrayRef) else x
                if isinstance(x, c.ArrayRef) and obj in index.unit.macros:
                    self.reads.add((target, role, ("view", index.unit.macros[obj])))
                elif isinstance(obj, c.ID) and obj in index.unit.sema:
                    self.reads.add((target, role, index.unit.sema[obj].ref))
            for source in self._read(block, v, index, i, x):
                self.edges[target].add((source, role))
            if isinstance(x, c.FuncCall) and (v, x) not in self.program.calls:
                for arg in q.arguments(x):
                    self._expr(target, point, arg, role)

    def _bind(self, point):
        _, v, _, _, node = point
        for call in q.calls(node):
            if (child := self.program.calls.get((v, call))) is None:
                continue
            graph = self.program.indices[child].graph
            entry = self.program.blocks[call][graph.cfg.entry]
            self.edges[entry].add((("exec", v), None))
            for p, arg in zip(parameters(graph.fd), q.arguments(call)):
                if p in graph.unit.sema:
                    self._expr((entry, graph.unit.sema[p].ref), point, arg)

    def build(self):
        """Attach demand edges to each reachable instruction."""
        controls = {name: _controls(idx.graph.cfg) for name, idx in self.program.indices.items()}
        for point in self.program.points():
            block, v, index, i, node = point
            name = index.graph.fd.decl.name
            self.edges[v].add((("exec", v), None))
            self.edges["exec", v].add((block[index.graph.cfg.entry], None))
            for j in controls[name][i]:
                self.edges["exec", v].add((block[j], "control"))
            self._bind(point)
            mask, evidence = register_mask(index, i, node)
            if mask:
                self.outputs[name, i] = (mask, evidence)
                self.seeds.append((v, "value", mask))
                address, value = q.arguments(node)
                self._expr(v, point, value)
                self._expr(v, point, address, "address")
            else:
                self._expr(v, point, node)

    def masks(self, trusted):
        """Keep first-order predicates apart from transitive schedule control."""
        seeds = [
            s
            for s in self.seeds
            if not trusted or self.outputs[self.program.cfg.nodes[s[0]]][1] != "unresolved"
        ]
        result = _propagate(self.edges, seeds)
        local = defaultdict(set)
        for target, links in self.edges.items():
            for source, kind in links:
                if kind is None and (not isinstance(source, tuple) or source[0] != "exec"):
                    local[target].add((source, None))
        seeds = (
            (src, "guard", mask)
            for (v, k), mask in result.items()
            if k == "value" and isinstance(v, int)
            for site in (v, ("exec", v))
            for src, kind in self.edges.get(site, ())
            if kind == "control"
        )
        result.update(_propagate(local, seeds))
        return result


def _rows(deps, trusted):
    masks = deps.masks(trusted)
    merged = defaultdict(lambda: dict.fromkeys(KINDS, 0))
    for _, v, index, i, node in deps.program.points():
        if isinstance(node, c.Decl) and node.init is None:
            continue
        row = merged[index.graph.fd.decl.name, i]
        for kind in KINDS:
            row[kind] |= masks.get((v, kind), 0) | masks.get((("exec", v), kind), 0)
    for (name, i), row in merged.items():
        index = deps.program.indices[name]
        node = index.graph.cfg.nodes[i]
        info = {
            "function": name,
            "vertex": i,
            "line": index.unit.line(node),
            "statement": source_text(index.unit, node),
        }
        if isinstance(node, c.FuncCall) and q.callee(node) == "io_write":
            info["sink"], info["evidence"] = deps.outputs.get((name, i), (0, "unrecognized"))
        yield info | row


def analyze(unit, entry="cgen_play", *, trusted=False):
    """Static register reachability by source CFG vertex, merged across callers."""
    if entry not in {f.decl.name for f in unit.functions}:
        raise ValueError(f"entry function {entry} not found")
    deps = _Dependencies(_Program(unit, entry))
    rows = sorted(_rows(deps, trusted), key=lambda r: (r["line"], r["function"], r["vertex"]))
    counts = {k: sum(bool(r[k]) for r in rows) for k in KINDS}
    counts["total"] = len(rows)
    counts["unattributed"] = sum(not any(r[k] for k in KINDS) for r in rows)
    return {
        "entry": entry,
        "include_unresolved": not trusted,
        "counts": counts,
        "sinks": dict(Counter(r["evidence"] for r in rows if "sink" in r)),
        "sites": rows,
    }


REGISTERS = ("freq.lo", "freq.hi", "pw.lo", "pw.hi", "ctrl", "ad", "sr")
SHARED = ("fc.lo", "fc.hi", "res.filt", "mode.vol")


def describe(mask):
    """Group identical register bits across voices, using zero-based voice numbers."""
    if mask == 0x1FFFFFF:
        return "all"
    groups = defaultdict(list)
    for i, name in enumerate(REGISTERS):
        lanes = "".join(str(v) for v in range(3) if mask & (1 << (7 * v + i)))
        if lanes:
            groups[lanes].append(name)
    labels = ["v" + v + "." + ",".join(names) for v, names in groups.items()]
    labels.extend(name for i, name in enumerate(SHARED, 21) if mask & (1 << i))
    return " ".join(labels)


def annotate(unit, report):
    """Label attributed lines, retaining independent masks in the JSON report."""
    tags = defaultdict(Counter)
    for site in report["sites"]:
        for k in KINDS:
            tags[site["line"]][k] |= site[k]
    labels = {}
    for n, row in tags.items():
        labels[n] = [
            k + "=" + describe(mask)
            for k, mask in row.items()
            if mask and (k != "control" or mask != row["guard"])
        ]
    return comment_lines(unit, labels)


def comment_lines(unit, comments):
    """Keep the original line endings and avoid continuations and comment delimiters."""
    lines = unit.c.text.splitlines(keepends=True)
    for n, labels in comments.items():
        raw = lines[n - 1]
        text = raw.rstrip(b"\n\r")
        if not labels or text.rstrip().endswith(b"\\") or b"/*" in text or b"//" in text:
            continue
        lines[n - 1] = text + (" /* SID " + " | ".join(labels) + " */").encode() + raw[len(text) :]
    return b"".join(lines)


def symbol_masks(unit, entry="cgen_play"):
    """Reachable register masks per declaration and use category across all callers."""
    reads = set()
    deps = _Dependencies(_Program(unit, entry), reads)
    trusted = _collect(reads, deps.masks(True))
    if any(source == "unresolved" for _, source in deps.outputs.values()):
        return trusted, _collect(reads, deps.masks(False))
    return trusted, trusted


def _collect(reads, demand):
    result = defaultdict(lambda: dict.fromkeys(KINDS, 0))
    for target, role, ref in reads:
        for kind in KINDS:
            mask = demand.get((target, kind), 0)
            if mask:
                result[ref][role or kind] |= mask
    return dict(result)
