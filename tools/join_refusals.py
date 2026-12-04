"""Why the joiner (:mod:`wayward_eagle.c.joins`) keeps labels, over pickled
``reduce_function`` calls (:mod:`tools.reduce_hook`): ``join_refusals.py [--jobs N]
[--examples K] PKL...`` replays each call and, for each label a ``rejoined`` call leaves,
gives the first reason that keeps it, summed over the gotos the call's result holds."""

import argparse
import collections
import functools
import multiprocessing
import pickle
import sys

from pycparser import c_ast, c_generator
from tqdm import tqdm

from wayward_eagle.c import joins
from wayward_eagle.c import query as q
from wayward_eagle.c import reduce as r
from wayward_eagle.c.fold import clash, facts, volatile
from wayward_eagle.c.stmt import block, braced, labels, targets

# pylint: disable=protected-access


def _arm(joiner, items, name, pure):
    """Why the paths through ``items`` ending in ``goto name`` cannot be taken, or None."""
    if name not in targets(items):
        return None
    if any(name in targets([st]) for st in items[:-1]):
        return "a goto to it ends no path: statements follow it"
    last = items[-1]
    if isinstance(last, c_ast.Goto):
        return None
    if isinstance(last, c_ast.If):
        return _paths(joiner, last, name, pure)
    return f"a goto to it inside a {type(last).__name__}"


def _paths(joiner, st, name, pure):
    """Why the paths through ``if`` statement ``st`` ending in ``goto name`` cannot be
    taken (the checks of :meth:`joins._Joiner._paths`), or None."""
    mine = facts(st.cond, joiner.local, arrays=joiner.arrays)
    arms = [block(st.iftrue), block(st.iffalse)]
    after = facts(braced([*arms[0], *arms[1]]), joiner.local, arrays=joiner.arrays)
    if pure:
        if mine.effect or mine.stores or volatile(st.cond):
            return "a condition on its path calls or stores"
        if mine.stores & (after.reads | after.stores) or after.stores & mine.reads:
            return "the arms store a local a condition on its path reads"
        if clash(mine, after):
            return "the arms call or store memory a condition on its path reads"
    return _arm(joiner, arms[0], name, pure) or _arm(joiner, arms[1], name, pure)


def reason(joiner, items, j):
    """Why label ``items[j]`` stays (:meth:`joins._Joiner._join`)."""
    name = items[j].name
    holders = [i for i in range(j) if name in targets([items[i]])]
    if not holders:
        return "no goto to it before it in its list"
    if len(holders) > 1:
        return "several statements hold its gotos"
    i = holders[0]
    if not isinstance(items[i], c_ast.If):
        return f"its gotos are in a {type(items[i]).__name__}"
    held = sum(isinstance(n, c_ast.Goto) and n.name == name for n in q.walk(items[i]))
    if held != joiner.counts[name]:
        return "gotos to it from elsewhere too"
    between = items[i + 1 : j]
    if labels(between):
        return "another label between"
    st = joins._tailed(items[i], name)
    why = _paths(joiner, st, name, bool(between))
    return why or "it costs more"


def _noted(last):
    """A :meth:`joins._Joiner.list` noting, by label, why each label it leaves stays and
    the statements before it."""
    plain = joins._Joiner.list
    gen = c_generator.CGenerator()

    def listed(self, items, depth):
        out = plain(self, items, depth)
        for j, st in enumerate(out):
            if isinstance(st, c_ast.Label) and self.counts[st.name]:
                text = gen.visit(braced(out[max(0, j - 3) : j + 1]))[:600]
                last[st.name] = (reason(self, out, j), text)
        return out

    return listed


def _one(path):
    """``(Counter, examples)`` of the gotos one call leaves, by why their label stays."""
    last, got, examples = {}, collections.Counter(), {}
    with open(path, "rb") as f:
        _, args, kwargs = pickle.load(f)
    joins._Joiner.list = _noted(last)
    for fd in r.reduce_function(*args, **kwargs):
        for n in q.walk(fd):
            if isinstance(n, c_ast.Goto):
                why, text = last.get(n.name, ("not left by the joiner", ""))
                got[why] += 1
                examples.setdefault(why, []).append(text)
    return got, examples


def main(argv=None):
    """Replay the calls and print the reasons, most gotos first."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--examples", type=int, default=0)
    ap.add_argument("paths", nargs="+")
    opts = ap.parse_args(argv)
    total, examples = collections.Counter(), {}
    with multiprocessing.Pool(opts.jobs) as pool:
        for got, ex in tqdm(
            pool.imap_unordered(functools.partial(_one), opts.paths),
            total=len(opts.paths),
            unit="call",
        ):
            total.update(got)
            for k, v in ex.items():
                examples.setdefault(k, []).extend(v)
    for why, n in total.most_common():
        print(f"{n:6} gotos  {why}")
        for ex in examples.get(why, [])[: opts.examples]:
            print("    " + ex.replace("\n", "\n    "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
