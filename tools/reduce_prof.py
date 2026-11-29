"""cProfile of tools/reduce_bench.py over captured ``reduce_function`` calls, the top entries by
cumulative and own time: ``reduce_prof.py CAPDIR... [--top N]``."""

import argparse
import cProfile
import pathlib
import pstats
import sys

import reduce_bench


def main(argv=None):
    """Profile one replay of each directory's calls."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("caps", nargs="+", type=pathlib.Path)
    ap.add_argument("--top", type=int, default=30)
    args = ap.parse_args(argv)
    prof = cProfile.Profile()
    prof.runcall(reduce_bench.main, [str(c) for c in args.caps])
    stats = pstats.Stats(prof)
    stats.sort_stats("cumulative").print_stats(args.top)
    stats.sort_stats("tottime").print_stats(args.top)
    return 0


if __name__ == "__main__":
    sys.exit(main())
