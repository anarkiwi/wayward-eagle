"""Compare tools/gi_measure.sh runs by gravity-inversion's ratchet keys: ``gi_keys.py GI_DIR
BASE NEW...``. Each run's readability keys (GI_DIR's virtuous-cycles.toml options) and PRG
bytes (``prg:<tune>``): each key differing from BASE, its tolerance and whether it is worse
beyond it; exits 1 where one is."""

import argparse
import fnmatch
import json
import pathlib
import sys
import tomllib

from tqdm import tqdm

from wayward_eagle.adapter import adapter


def metrics(gi):
    """``{metric name: [[metric]] table}`` of GI_DIR's virtuous-cycles.toml."""
    with open(pathlib.Path(gi) / "virtuous-cycles.toml", "rb") as f:
        return {m["name"]: m for m in tomllib.load(f)["metric"]}


def keys(gi, run, options):
    """``{key: value}`` of run directory ``run``: its readability C under ``options`` and its
    PRG bytes."""
    opts = dict(options, files=[str(pathlib.Path(run) / "readability" / "*.c")])
    opts["include"] = [str(pathlib.Path(run) / "readability"), str(pathlib.Path(gi) / "c64")]
    got = adapter(opts)
    prg = pathlib.Path(run) / "prg.json"
    if prg.exists():
        got.update({f"prg:{t}": n for t, n in json.loads(prg.read_text("utf-8")).items()})
    return got


def tolerance(key, table):
    """The relative tolerance of ``key`` in ``table`` (``{glob: tolerance}``), else 0."""
    return max((t for g, t in table.items() if fnmatch.fnmatch(key, g)), default=0)


def compare(base, new, tolerances):
    """``[(key, base value, new value, tolerance, worse)]`` of the keys that differ."""
    out = []
    for k in sorted(set(base) | set(new)):
        b, n = base.get(k), new.get(k)
        if b == n:
            continue
        tol = tolerance(k, tolerances)
        worse = b is None or n is None or n > b * (1 + tol)
        out.append((k, b, n, tol, worse))
    return out


def report(base, runs, got, tolerances):
    """Print the keys of each of ``runs`` (``got`` theirs after BASE's) that differ from
    ``base``'s; whether one is worse."""
    bad = False
    for run, new in zip(runs, got[1:]):
        rows = compare(got[0], new, tolerances)
        print(f"{base} -> {run}: {len(rows)} keys differ")
        for k, b, n, tol, worse in rows:
            print(f"  {k} {b} -> {n}{' WORSE' if worse else ''}{f' (tol {tol})' if tol else ''}")
            bad |= worse
    return bad


def main(argv=None):
    """Print the keys of each NEW that differ from BASE."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("gi", type=pathlib.Path)
    ap.add_argument("base", type=pathlib.Path)
    ap.add_argument("new", type=pathlib.Path, nargs="+")
    args = ap.parse_args(argv)
    m = metrics(args.gi)
    tolerances = dict(m["readability"].get("tolerance", {}))
    tolerances.update({f"prg:{g}": t for g, t in m["prg"].get("tolerance", {}).items()})
    runs = [args.base, *args.new]
    opts = m["readability"]["options"]
    got = [keys(args.gi, r, opts) for r in tqdm(runs, desc="runs", unit="run")]
    return int(report(args.base, args.new, got, tolerances))


if __name__ == "__main__":
    sys.exit(main())
