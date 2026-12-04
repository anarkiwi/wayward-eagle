"""Gotos a chained join would take, over pickled ``reduce_function`` calls: ``goto_chain.py
[--readers A,B] [--free] [--jobs N] PKL...`` joins labels whose gotos lie in several statements
one holder at a time, the last first (``--free``: no cost rule), and prints, summed over the
calls, the gotos in and out plain and chained and the chained steps taken and refused."""

import argparse
import collections
import copy
import functools
import multiprocessing
import pickle
import re
import sys
from functools import reduce as fold

from pycparser import c_ast, c_generator
from tqdm import tqdm

from wayward_eagle.c import joins
from wayward_eagle.c import query as q
from wayward_eagle.c import reduce as r
from wayward_eagle.c.stmt import iff, labels, targets

# pylint: disable=protected-access


def _step(
    joiner, items, j, depth, free, got
):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    """``items`` with the last statement before label ``items[j]`` holding a goto to it
    joined (the label kept), or None."""
    name = items[j].name
    i = [k for k in range(j) if name in targets([items[k]])][-1]
    if not isinstance(items[i], c_ast.If):
        got["chain refused: holder not an if"] += 1
        return None
    between = items[i + 1 : j]
    if labels(between):
        got["chain refused: label between"] += 1
        return None
    held = sum(isinstance(n, c_ast.Goto) and n.name == name for n in q.walk(items[i]))
    st = joins._tailed(items[i], name)
    try:
        paths = joiner._paths(st, name, bool(between))
    except joins._Held:
        guard = joiner._separating(st, name) if between else None
        kept = joins._dropped(st, name)
        if guard is None or name in targets(kept):
            got["chain refused: no reaching condition or separating test"] += 1
            return None
        new = kept + [iff(guard, between)]
    else:
        new = joins._dropped(st, name)
        if between:
            cond = fold(
                lambda a, b: c_ast.BinaryOp("||", a, b),
                (fold(lambda a, b: c_ast.BinaryOp("&&", a, b), p) for p in paths),
            )
            new += [iff(joins._not(copy.deepcopy(cond)), between)]
    out = items[:i] + new + items[j:]
    if not free and joins._cost(out, depth) > joins._cost(items, depth):
        got["chain refused: cost"] += 1
        return None
    got["chain steps"] += 1
    joiner.counts[name] -= held
    return out


def _chained_list(got, free):
    """A :meth:`joins._Joiner.list` joining labels of several holders one holder at a time."""
    plain = joins._Joiner._join

    def join(self, items, j, depth):
        name = items[j].name
        start = collections.Counter(self.counts)
        while sum(name in targets([x]) for x in items[:j]) > 1:
            got["chain labels tried"] += 1
            nxt = _step(self, items, j, depth, free, got)
            if nxt is None:
                return items if self.counts[name] != start[name] else None
            j += len(nxt) - len(items)
            items = nxt
        return plain(self, items, j, depth) or (items if self.counts[name] != start[name] else None)

    def listed(self, items, depth):
        items = [
            (
                joins.rebuild(st, [listed(self, sub, depth + 1) for sub in joins.children(st)])
                if joins.children(st)
                else st
            )
            for st in items
        ]
        k = 0
        while k < len(items):
            out = joins._exited(items, k, depth) if isinstance(items[k], q.LOOPS) else None
            if out is not None:
                items, name, gone = out
                self.counts[name] -= gone - 1
            k += 1
        k, seen = 0, set()
        while k < len(items):
            st = items[k]
            nxt = None
            if isinstance(st, c_ast.Label) and st.name not in seen:
                seen.add(st.name)
                nxt = join(self, items, k, depth)
            if nxt is None:
                k += 1
            else:
                items, k, seen = nxt, 0, set()
        return items

    return listed


def _gotos(gen, fns):
    return sum(len(re.findall(r"\bgoto\b", gen.visit(f))) for f in fns)


def _one(path, readers, free):
    """``Counter`` of one call, replayed plain and chained."""
    gen = c_generator.CGenerator()
    got = collections.Counter()
    with open(path, "rb") as f:
        _, args, kwargs = pickle.load(f)
    got["gotos in"] += _gotos(gen, [args[0]])
    plain = joins._Joiner.list
    out = r.reduce_function(*copy.deepcopy(args), **kwargs, readers=readers)
    got["gotos out, plain"] += _gotos(gen, out)
    joins._Joiner.list = _chained_list(got, free)
    try:
        out = r.reduce_function(*args, **kwargs, readers=readers)
        got["gotos out, chained"] += _gotos(gen, out)
    finally:
        joins._Joiner.list = plain
    return got


def main(argv=None):
    """Replay the calls and print the counts."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--readers", default="")
    ap.add_argument("--free", action="store_true")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("paths", nargs="+")
    opts = ap.parse_args(argv)
    readers = frozenset(x for x in opts.readers.split(",") if x)
    total = collections.Counter()
    work = functools.partial(_one, readers=readers, free=opts.free)
    with multiprocessing.Pool(opts.jobs) as pool:
        for got in tqdm(pool.imap_unordered(work, opts.paths), total=len(opts.paths), unit="call"):
            total.update(got)
    for k, v in sorted(total.items()):
        print(f"{k:56} {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
