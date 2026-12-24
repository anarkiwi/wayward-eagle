"""Branch edges required to reach cursor reads, definitions and commits."""

from collections import deque

from pycparser import c_ast as c

from .c.flow import bits
from .cursors import source_text


def _arm(index, vertex, position):
    cfg = index.graph.cfg
    node = cfg.nodes[vertex]
    if node in cfg.switches:
        label = cfg.origin[cfg.succ[vertex][position]]
        if isinstance(label, c.Case):
            return "case " + source_text(index.unit, label.expr)
        return "default"
    return ("true", "false")[position]


class Guards:
    """Intersect branch-edge bitsets over all paths, including back edges."""

    def __init__(self, index):
        self._edges = {}
        self._labels = []
        self._branches = []
        cfg = index.graph.cfg
        self._entry = cfg.entry
        for vertex in cfg.order:
            node = cfg.nodes[vertex]
            edges = self._edges[vertex] = []
            successors = cfg.succ[vertex]
            for pos, target in enumerate(successors):
                mask = 0
                if len(successors) > 1 and not isinstance(node, c.Goto):
                    mask = 1 << len(self._labels)
                    self._branches.append((vertex, target))
                    self._labels.append(
                        {
                            "function": index.graph.fd.decl.name,
                            "line": index.unit.line(node),
                            "test": source_text(index.unit, node),
                            "arm": _arm(index, vertex, pos),
                        }
                    )
                edges.append((target, mask))
        self._required = self._solve(self._entry, None, ())

    def _solve(self, start, end, blocked):
        required = {start: 0}
        todo = deque([start])
        while todo:
            vertex = todo.popleft()
            if vertex == end or (vertex != start and vertex in blocked):
                continue
            for target, edge in self._edges.get(vertex, ()):
                previous = required.get(target)
                current = required[vertex] | edge
                if previous is not None:
                    current &= previous
                    if current == previous:
                        continue
                required[target] = current
                todo.append(target)
        return required

    def to(self, vertex):
        """Guard arms dominating a vertex from function entry."""
        return [self._labels[i] for i in bits(self._required.get(vertex, 0))]

    def branches(self, vertex):
        """Required (condition, successor) vertices on every entry path."""
        return [self._branches[i] for i in bits(self._required.get(vertex, 0))]

    def between(self, start, end, blocked):
        """Required arms on paths with no intervening blocked vertex."""
        if start == self._entry and not blocked:
            return self.to(end)
        reached = self._solve(start, end, blocked)
        return [self._labels[i] for i in bits(reached.get(end, 0))]
