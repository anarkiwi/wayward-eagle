"""Replay the ``reduce_function`` calls tools/reduce_capture.sh pickled and time each:
``reduce_bench.py CAPDIR... [--out DIR] [--repeat N]``; ``--out`` writes each call's C to
``DIR/<capdir>/<call>.c`` to compare checkouts byte for byte."""

import argparse
import pathlib
import pickle
import sys
import time

from pycparser import c_generator
from tqdm import tqdm

from wayward_eagle.c import reduce_function


def replay(path, repeat=1):
    """``(best seconds, C)`` of the pickled call at ``path`` run ``repeat`` times."""
    best, text = None, None
    for _ in range(repeat):
        _, args, kwargs = pickle.loads(path.read_bytes())
        t = time.perf_counter()
        got = reduce_function(*args, **kwargs)
        took = time.perf_counter() - t
        best = took if best is None else min(best, took)
        text = "\n".join(c_generator.CGenerator().visit(f) for f in got)
    return best, text


def main(argv=None):
    """Time every captured call; per directory, the summed seconds."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("caps", nargs="+", type=pathlib.Path)
    ap.add_argument("--out", type=pathlib.Path)
    ap.add_argument("--repeat", type=int, default=1)
    args = ap.parse_args(argv)
    sys.setrecursionlimit(100000)
    for cap in args.caps:
        total = 0.0
        for path in tqdm(sorted(cap.glob("*.pkl")), desc=cap.name, unit="call"):
            took, text = replay(path, args.repeat)
            total += took
            if args.out is not None:
                (args.out / cap.name).mkdir(parents=True, exist_ok=True)
                (args.out / cap.name / f"{path.stem}.c").write_text(text, encoding="utf-8")
        print(f"{cap.name}\t{total:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
