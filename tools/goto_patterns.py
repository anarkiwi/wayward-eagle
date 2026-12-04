"""The patterns behind the gotos of lifted C files, ranked by count:
``goto_patterns.py [-I DIR]... [--jobs N] [--examples K] [--files TEXT] FILE...`` parses
each file
(directories ``-I`` and each file's own for headers) and sorts each goto into the first
pattern that fits it (:data:`PATTERNS`), printing each pattern's gotos, files and examples
(``--files``: and the files holding a pattern naming ``TEXT``)."""

import argparse
import collections
import functools
import multiprocessing
import pathlib
import sys

from pycparser import c_ast
from tqdm import tqdm

from wayward_eagle.c import front

LOOPS = (c_ast.For, c_ast.While, c_ast.DoWhile)

#: The patterns, in the order a goto is tried against them.
PATTERNS = (
    "indirect",
    "backward",
    "into a block",
    "continue: to the end of the body of a loop it is in",
    "out of a loop",
    "out of a switch",
    "to the function's end",
    "forward past ifs, one statement holding the label's gotos",
    "forward past ifs, several statements holding the label's gotos",
)


class _Walk:  # pylint: disable=too-few-public-methods
    """Each statement of a function in order, with the structures and statement lists
    around it: labels by name and gotos as ``(index, path)``."""

    def __init__(self, fd):
        self.n, self.labels, self.gotos, self.ends = 0, {}, [], {}
        self.body = fd.body
        self._visit(fd.body, ())

    def _visit(self, node, path):
        if node is None:
            return
        k, self.n = self.n, self.n + 1
        if isinstance(node, c_ast.Label):
            self.labels[node.name] = (k, path, node)
        if isinstance(node, c_ast.Goto):
            self.gotos.append((k, path, node))
        here = (*path, node)
        if isinstance(node, c_ast.Compound):
            items = node.block_items or []
            for st in items:
                self._visit(st, here)
            self.ends[id(node)] = items
            return
        for _, child in node.children():
            if isinstance(child, (*STATEMENTS, c_ast.Goto)):
                self._visit(child, here)


#: The statements a walk descends into.
STATEMENTS = (
    *LOOPS,
    c_ast.Compound,
    c_ast.If,
    c_ast.Switch,
    c_ast.Case,
    c_ast.Default,
    c_ast.Label,
)


def _after(walk, label):
    """The statements after ``label`` in its list, the list's holder, and the list."""
    _, path, node = walk.labels[label]
    holder = path[-1] if path else None
    items = walk.ends.get(id(holder), []) if isinstance(holder, c_ast.Compound) else []
    i = next((j for j, st in enumerate(items) if st is node), len(items))
    return items[i + 1 :], path


def _quiet(items):
    return all(isinstance(st, (c_ast.EmptyStatement, c_ast.Return)) for st in items)


def _holders(walk, name):
    """How many statements of the label's list before it hold a goto to it."""
    _, path, node = walk.labels[name]
    holder = path[-1] if path else None
    items = walk.ends.get(id(holder), []) if isinstance(holder, c_ast.Compound) else []
    count = 0
    for st in items:
        if st is node:
            break
        if any(isinstance(n, c_ast.Goto) and n.name == name for n in _nodes(st)):
            count += 1
    return count


def _nodes(n):
    yield n
    for _, c in n.children():
        yield from _nodes(c)


def pattern(walk, at, path, goto):  # pylint: disable=too-many-return-statements
    """The pattern (:data:`PATTERNS`) of ``goto`` at statement ``at`` within ``path``."""
    if not isinstance(goto.name, str) or goto.name not in walk.labels:
        return PATTERNS[0]
    k, lpath, _ = walk.labels[goto.name]
    if k < at:
        return PATTERNS[1]
    common = 0
    while common < min(len(path), len(lpath)) and path[common] is lpath[common]:
        common += 1
    if any(isinstance(x, (*LOOPS, c_ast.Switch, c_ast.If, c_ast.Case)) for x in lpath[common:]):
        return PATTERNS[2]
    out = path[common:]
    rest, _ = _after(walk, goto.name)
    parent = lpath[-2] if len(lpath) > 1 else None
    if (
        isinstance(parent, LOOPS)
        and any(x is parent for x in path)
        and all(isinstance(st, c_ast.EmptyStatement) for st in rest)
    ):
        return PATTERNS[3]
    if any(isinstance(x, LOOPS) for x in out):
        return PATTERNS[4]
    if any(isinstance(x, c_ast.Switch) for x in out):
        return PATTERNS[5]
    if len(lpath) == 1 and _quiet(rest):
        return PATTERNS[6]
    if _holders(walk, goto.name) > 1:
        return PATTERNS[8]
    return f"{PATTERNS[7]}: {_why(walk, path[common:], goto)}"


def _why(walk, out, goto):
    """What follows the goto in its own arms, the statements between its holder and its
    label, and the conditions it is under, are like: the first of :data:`WHYS` that holds."""
    _, lpath, node = walk.labels[goto.name]
    after, inner = [], goto
    for x in reversed(out):
        if isinstance(x, c_ast.Compound):
            items = x.block_items or []
            at = next((i for i, st in enumerate(items) if st is inner), len(items))
            after += items[at + 1 :]
        inner = x
    if any(isinstance(n, c_ast.Label) for st in after for n in _nodes(st)):
        return WHYS[0]
    if any(not isinstance(st, c_ast.EmptyStatement) for st in after):
        return WHYS[1]
    holder = lpath[-1] if lpath else None
    items = walk.ends.get(id(holder), []) if isinstance(holder, c_ast.Compound) else []
    top = out[0] if out else goto
    at = next((i for i, st in enumerate(items) if st is top), None)
    end = next((i for i, st in enumerate(items) if st is node), len(items))
    between = items[at + 1 : end] if at is not None else []
    if not between:
        return WHYS[2]
    if any(isinstance(n, c_ast.Label) for st in between for n in _nodes(st)):
        return WHYS[3]
    conds = [x.cond for x in out if isinstance(x, c_ast.If)]
    if any(isinstance(n, (c_ast.Assignment, c_ast.FuncCall)) for c in conds for n in _nodes(c)):
        return WHYS[4]
    return WHYS[5]


#: The kinds of forward gotos past ifs one statement holds (:func:`_why`).
WHYS = (
    "jumps over a label in its own arm",
    "statements after it in its own arm",
    "nothing between its statement and its label",
    "another label between its statement and its label",
    "under a condition that stores or calls",
    "plain",
)


def patterns(path, include):
    """``[(pattern, function, line)]`` of each goto of C file ``path``."""
    unit = front.load(path, [*include, str(pathlib.Path(path).parent)])
    out = []
    for fd in unit.functions:
        walk = _Walk(fd)
        for at, where, goto in walk.gotos:
            line = goto.coord.line if goto.coord else 0
            out.append((pattern(walk, at, where, goto), fd.decl.name, line))
    return out


def _one(path, include):
    try:
        return path, patterns(path, include), None
    except Exception as e:  # pylint: disable=broad-exception-caught
        return path, [], f"{type(e).__name__}: {e}"


def main(argv=None):  # pylint: disable=too-many-locals
    """Classify every goto of the files and print the ranking."""
    ap = argparse.ArgumentParser()
    ap.add_argument("-I", dest="include", action="append", default=[])
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--examples", type=int, default=3)
    ap.add_argument("--files", default=None)
    ap.add_argument("paths", nargs="+")
    opts = ap.parse_args(argv)
    counts, files, examples, failed = collections.Counter(), collections.defaultdict(set), {}, []
    work = functools.partial(_one, include=opts.include)
    with multiprocessing.Pool(opts.jobs) as pool:
        for path, got, err in tqdm(
            pool.imap_unordered(work, opts.paths), total=len(opts.paths), unit="file"
        ):
            if err:
                failed.append((path, err))
            for pat, fn, line in got:
                counts[pat] += 1
                files[pat].add(path)
                examples.setdefault(pat, []).append(f"{path}:{line} ({fn})")
    total = sum(counts.values())
    print(f"{total} gotos in {len({p for s in files.values() for p in s})} files")
    for pat, n in counts.most_common():
        print(f"{n:6} {100 * n / max(total, 1):5.1f}% {len(files[pat]):5} files  {pat}")
        for ex in examples[pat][: opts.examples]:
            print(f"{'':20}{ex}")
    if opts.files:
        for path in sorted({p for pat, s in files.items() if opts.files in pat for p in s}):
            print(f"file {path}")
    for path, err in failed:
        print(f"failed {path}: {err}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
