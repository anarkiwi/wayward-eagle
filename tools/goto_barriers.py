"""How often gotos stop the reducer's other rewrites, over pickled ``reduce_function``
calls (:mod:`tools.reduce_hook`): ``goto_barriers.py [--readers A,B] PKL...`` prints, summed
over the calls (``--readers``: the callees storing nothing, passed to the reducer),
the gotos in and out, the blocks extraction judged and those it refused because a goto
crosses their edge, and the pieces cut at labels (tails, sections)."""

import argparse
import collections
import pickle
import re
import sys

from pycparser import c_generator
from tqdm import tqdm

from wayward_eagle.c import reduce as r
from wayward_eagle.c import stmt


def main(argv=None):
    """Replay the calls and print the counts."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--readers", default="")
    ap.add_argument("paths", nargs="+")
    opts = ap.parse_args(argv)
    readers = frozenset(x for x in opts.readers.split(",") if x)
    got = collections.Counter()
    real = r._extraction  # pylint: disable=protected-access

    def counted(xname, chunk, rest, *more, **kw):
        got["extraction judged"] += 1
        outside = kw.get("outside", more[3] if len(more) > 3 else None)
        out = stmt.targets(rest) if outside is None else outside
        if stmt.labels(chunk) & out or stmt.targets(chunk) - stmt.labels(chunk):
            got["extraction refused: a goto crosses the block"] += 1
        return real(xname, chunk, rest, *more, **kw)

    r._extraction = counted  # pylint: disable=protected-access
    gen = c_generator.CGenerator()
    for path in tqdm(opts.paths, desc="calls", unit="call"):
        with open(path, "rb") as f:
            _, args, kwargs = pickle.load(f)
        got["gotos in"] += len(re.findall(r"\bgoto\b", gen.visit(args[0])))
        out = r.reduce_function(*args, **kwargs, readers=readers)
        got["gotos out"] += sum(len(re.findall(r"\bgoto\b", gen.visit(f))) for f in out)
        got["pieces cut at a label"] += sum(
            bool(re.search(r"_L\d+$|_\d+$", f.decl.name)) for f in out
        )
        got["pieces"] += len(out)
    for k, v in got.items():
        print(f"{k:48} {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
