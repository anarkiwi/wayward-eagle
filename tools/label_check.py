"""Replay pickled ``reduce_function`` calls (:mod:`tools.reduce_hook`) with each statement
list rewrite of the reducer checked: the first whose result names a ``goto`` label it does
not hold, from statements that held every label they named, is printed:
``label_check.py PKL...``."""

import functools
import importlib
import pickle
import sys

from tqdm import tqdm

from wayward_eagle.c import reduce as r
from wayward_eagle.c import stmt

STAGES = {
    "refine": ["refined", "trimmed"],
    "lockstep": ["lockstepped"],
    "listflow": ["propagated", "reachable", "unstored"],
    "fold": ["folded"],
    "shifts": ["shifted"],
    "split": ["split"],
    "ranges": ["ranged"],
    "undo": ["undone"],
    "cases": ["cased"],
    "sink": ["sunk"],
    "joins": ["rejoined"],
    "stmt": ["unelsed"],
    "carry": ["carried"],
}


def _missing(items):
    """The labels ``items``' gotos name that they do not hold."""
    if not isinstance(items, list) or not all(hasattr(x, "coord") for x in items):
        return set()
    return set(stmt.gotos(items)) - set(stmt.labels(items))


def _wrapped(name, f):
    @functools.wraps(f)
    def run(*args, **kwargs):
        got = f(*args, **kwargs)
        before = _missing(args[0]) if args else set()
        out = got[0] if isinstance(got, tuple) else got
        after = _missing(out)
        if after - before:
            print(f"{name}: lost {sorted(after - before)}")
        return got

    return run


def _install():
    for mod, names in STAGES.items():
        m = importlib.import_module(f"wayward_eagle.c.{mod}")
        for n in names:
            w = _wrapped(f"{mod}.{n}", getattr(m, n))
            for target in list(sys.modules.values()):
                if getattr(target, "__name__", "").startswith("wayward_eagle") and getattr(
                    target, n, None
                ) is getattr(m, n):
                    setattr(target, n, w)
            setattr(m, n, w)


def main(argv=None):
    """Replay each call with the checks installed."""
    _install()
    for path in tqdm(argv or sys.argv[1:], desc="calls", unit="call"):
        with open(path, "rb") as f:
            _, args, kwargs = pickle.load(f)
        print(path, args[0].decl.name)
        r.reduce_function(*args, **kwargs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
