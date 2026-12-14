"""Write a ``sitecustomize.py`` to DIR that, with ``REDUCE_CAPTURE`` set, pickles each
``reduce_function`` call's arguments there with dill, local functions by value
(:mod:`tools.reduce_bench` replays them): ``reduce_hook.py DIR``."""

import pathlib
import sys

HOOK = """
import itertools, os, sys
import dill as pickle
import wayward_eagle.c as _c
import wayward_eagle.c.reduce as _r

_real, _k = _r.reduce_function, itertools.count()


def reduce_function(*args, **kwargs):
    path = os.path.join(os.environ["REDUCE_CAPTURE"], f"{os.getpid()}-{next(_k)}.pkl")
    with open(path, "wb") as f:
        pickle.dump((sys.argv, args, kwargs), f)
    return _real(*args, **kwargs)


if os.environ.get("REDUCE_CAPTURE"):
    sys.setrecursionlimit(100000)
    _r.reduce_function = _c.reduce_function = reduce_function
"""


def main(argv=None):
    """Write the hook."""
    out = pathlib.Path((argv or sys.argv[1:])[0])
    out.mkdir(parents=True, exist_ok=True)
    (out / "sitecustomize.py").write_text(HOOK, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
