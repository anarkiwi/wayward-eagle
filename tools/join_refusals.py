"""Why the joiner (:mod:`wayward_eagle.c.joins`) keeps labels, over pickled
``reduce_function`` calls (:mod:`tools.reduce_hook`): ``join_refusals.py [--jobs N]
[--examples K] [--pattern TEXT] PKL...`` replays each call and, for each label a ``rejoined``
call leaves, gives the first reason that keeps it, summed over the gotos the call's result
holds by their pattern (:func:`goto_patterns.pattern`; ``--pattern``: only patterns naming
``TEXT``)."""

import argparse
import collections
import functools
import multiprocessing
import pickle
import sys

from pycparser import c_ast, c_generator
from goto_patterns import _Walk, pattern
from tqdm import tqdm

from wayward_eagle.c import joins
from wayward_eagle.c import query as q
from wayward_eagle.c import reduce as r
from wayward_eagle.c.fold import clash, facts, volatile
from wayward_eagle.c.stmt import block, braced, children, ends_in_jump, is_goto, labels, targets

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


def _size(items):
    """The statements in ``items``, nested ones counted."""
    return sum(1 + sum(_size(sub) for sub in children(st)) for st in items)


def _falls(items, name):
    """``(points, copies)``: where control falls off the end of ``items`` once each list
    ending in a statement holding ``goto name`` takes what follows it into each point it
    falls off at, and the statements that copies; None where a goto to it is in a loop or
    ``switch``."""
    for k, st in enumerate(items):
        if name not in targets([st]):
            continue
        got = _node(st, name)
        if got is None or not got[0]:
            return got
        f, c = got
        rest = _falls(items[k + 1 :], name) if items[k + 1 :] else (1, 0)
        if rest is None:
            return None
        return f * rest[0], c + f * rest[1] + (f - 1) * _size(items[k + 1 :])
    return int(not ends_in_jump(items)), 0


def _node(st, name):
    if is_goto(st, name):
        return 0, 0
    if isinstance(st, c_ast.Label):
        return _node(st.stmt, name)
    if isinstance(st, c_ast.Compound):
        return _falls(block(st), name)
    if not isinstance(st, c_ast.If):
        return None
    arms = [_falls(block(st.iftrue), name), _falls(block(st.iffalse), name)]
    if None in arms:
        return None
    return arms[0][0] + arms[1][0], arms[0][1] + arms[1][1]


def placed(items, j):
    """The statements placing label ``items[j]`` copies: its gotos' holder taking what
    follows each statement holding one into the points it falls off at, the statements
    between at the points the holder falls off at; None where that does not fit."""
    name = items[j].name
    holders = [i for i in range(j) if name in targets([items[i]])]
    if len(holders) != 1 or labels(items[holders[0] + 1 : j]):
        return None
    got = _node(items[holders[0]], name)
    if got is None:
        return None
    f, c = got
    return c + max(f - 1, 0) * _size(items[holders[0] + 1 : j])


def _bin(copies):
    """``copies`` (:func:`placed`) as a range."""
    if copies is None:
        return "does not fit"
    for top, text in ((0, "0"), (3, "1-3"), (10, "4-10"), (30, "11-30")):
        if copies <= top:
            return text
    return ">30"


BINS = ("0", "1-3", "4-10", "11-30", ">30", "does not fit")


def _noted(last):
    """A :meth:`joins._Joiner.list` noting, by label, why each label it leaves stays and
    the statements from the first holding a goto to it."""
    plain = joins._Joiner.list
    gen = c_generator.CGenerator()

    def listed(self, items, depth):
        out = plain(self, items, depth)
        for j, st in enumerate(out):
            if isinstance(st, c_ast.Label) and self.counts[st.name]:
                name = st.name
                i = next((k for k in range(j) if name in targets([out[k]])), max(0, j - 3))
                text = gen.visit(braced(out[i : j + 1]))[:1500]
                last[st.name] = (reason(self, out, j), text, _bin(placed(out, j)))
        return out

    return listed


def _replay(path, last):
    """The functions the call pickled at ``path`` reduces to, its labels' reasons noted in
    ``last``."""
    with open(path, "rb") as f:
        _, args, kwargs = pickle.load(f)
    joins._Joiner.list = _noted(last)
    return r.reduce_function(*args, **kwargs)


def _one(path):
    """``(Counter, examples)`` of the gotos one call leaves, by their pattern and why their
    label stays."""
    last, got, examples = {}, collections.Counter(), {}
    try:
        reduced = _replay(path, last)
    except Exception as e:  # pylint: disable=broad-exception-caught
        return collections.Counter({("replay failed", type(e).__name__, BINS[-1]): 1}), {}
    for fd in reduced:
        walk = _Walk(fd)
        for at, where, n in walk.gotos:
            why, text, where_ = last.get(n.name, ("not left by the joiner", "", BINS[-1]))
            key = (pattern(walk, at, where, n), why)
            got[(*key, where_)] += 1
            examples.setdefault(key, []).append(text)
    return got, examples


def _print(total, examples, opts):
    """The gotos by pattern, most first, each pattern's by why their label stays and by
    what placing it copies (:data:`BINS`)."""
    byp, bywhy = collections.Counter(), collections.defaultdict(collections.Counter)
    for (pat, why, where), n in total.items():
        byp[pat] += n
        bywhy[(pat, why)][where] += n
    print(f"{'copies placing them:':>56}" + "".join(f"{b:>13}" for b in BINS))
    for pat, m in byp.most_common():
        if opts.pattern not in pat:
            continue
        print(f"{m:6} gotos  {pat}")
        rows = sorted((k for k in bywhy if k[0] == pat), key=lambda k: -sum(bywhy[k].values()))
        for key in rows:
            cells = "".join(f"{bywhy[key][b]:13}" for b in BINS)
            print(f"  {sum(bywhy[key].values()):6}  {key[1][:44]:44}{cells}")
            for ex in examples.get(key, [])[: opts.examples]:
                print("          " + ex.replace("\n", "\n          "))


def main(argv=None):
    """Replay the calls and print the reasons, most gotos first."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--examples", type=int, default=0)
    ap.add_argument("--pattern", default="")
    ap.add_argument("paths", nargs="+")
    opts = ap.parse_args(argv)
    sys.setrecursionlimit(100000)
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
    _print(total, examples, opts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
