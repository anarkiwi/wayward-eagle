"""Time and profile ``reduce`` or ``census`` on C inputs (docs/perf.md):
``perf.py {reduce,census} [FILE.c...] [--ioccc GLOB] [--csmith SEEDS] [--out DIR] [--profile]
[--callers FILE.py:FUNCTION]``. Each input's result is written to ``DIR`` (compare two runs with
``diff -r``), its seconds to ``DIR/times.tsv``; ``--profile`` adds cProfile's totals."""

import argparse
import cProfile
import io
import json
import pathlib
import pstats
import shlex
import signal
import subprocess
import sys
import time

from pycparser import c_ast
from tqdm import tqdm

from wayward_eagle import census
from wayward_eagle.c import load, reduce_unit
from wayward_eagle.c.reduce import BYTES

import csmith_check
import ioccc_score


class Slow(Exception):
    """An input that ran past ``--timeout``."""


def _alarm(_signum, _frame):
    raise Slow()


def ioccc(glob, winners=None):
    """``[(label, path, clang arguments)]`` of the IOCCC winners matching ``glob``, of the
    tree ``winners`` or the one :func:`ioccc_score.fetch` caches."""
    out = []
    for name, entry in ioccc_score.entries(winners or ioccc_score.fetch(), glob):
        got = ioccc_score.resolve(entry)
        if got is not None:
            out.append((name.replace("/", "-"), entry / got[0], ioccc_score.parse_args(got[1])))
    return out


def csmith(spec, work):
    """``[(label, path, clang arguments)]`` of the Csmith programs of seeds ``spec``, generated
    into ``work`` with :data:`csmith_check.CSMITH_ARGS`."""
    include, out = csmith_check.csmith_include(), []
    work.mkdir(parents=True, exist_ok=True)
    for seed in tqdm(csmith_check.seeds_of(spec), desc="csmith", unit="seed"):
        path = work / f"csmith-{seed}.c"
        gen = ["csmith", "--seed", str(seed), *shlex.split(csmith_check.CSMITH_ARGS)]
        subprocess.run([*gen, "-o", path.name], check=True, timeout=120, cwd=work)
        out.append((path.stem, path, [f"-I{include}"]))
    return out


def reduce_input(path, args):
    """The reduced text of C file ``path`` parsed with ``args``, and the seconds of loading
    and of reducing."""
    status = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int"]))
    t0 = time.perf_counter()
    unit = load(str(path), args=args)
    t1 = time.perf_counter()
    text = reduce_unit(unit, status)
    return text, t1 - t0, time.perf_counter() - t1


def census_input(path, args):
    """The census of C file ``path`` parsed with ``args`` as JSON text, and its seconds."""
    t0 = time.perf_counter()
    rep = census.census(str(path), args=args)
    took = time.perf_counter() - t0
    sites = [list(s) for s in rep.sites]
    return json.dumps([sites, *rep[1:]], indent=1, sort_keys=True), 0.0, took


def measure(run, inputs, out, timeout):
    """``[(label, outcome, load seconds, run seconds)]`` of ``run`` on each of ``inputs``, each
    result written to ``out/<label>.<suffix>``; an input past ``timeout`` or raising is named
    so and writes nothing."""
    rows = []
    signal.signal(signal.SIGALRM, _alarm)
    suffix = ".c" if run is reduce_input else ".json"
    for label, path, args in tqdm(inputs, desc=run.__name__, unit="file"):
        signal.alarm(timeout)
        t0 = time.perf_counter()
        try:
            text, loading, took = run(path, args)
            outcome = "ok"
            (out / f"{label}{suffix}").write_text(text, errors=BYTES)
        except Slow:
            outcome, loading, took = "timeout", 0.0, time.perf_counter() - t0
        except Exception as e:  # pylint: disable=broad-exception-caught
            outcome, loading, took = type(e).__name__, 0.0, time.perf_counter() - t0
        finally:
            signal.alarm(0)
        rows.append((label, outcome, loading, took))
    return rows


def top(profile, key, count):
    """The ``count`` costliest functions of ``profile`` by ``key`` (``tottime``,
    ``cumulative``), as pstats prints them."""
    buf = io.StringIO()
    pstats.Stats(profile, stream=buf).strip_dirs().sort_stats(key).print_stats(count)
    return buf.getvalue()


def callers(profile, name, count):
    """The ``count`` callers of function ``name`` (``FILE.py:FUNCTION``) in ``profile`` its time
    is most spent under: calls, own seconds and cumulative seconds from each."""
    stats = pstats.Stats(profile).strip_dirs().stats
    lines = []
    for (file, _, func), (_, calls, own, cum, by) in stats.items():
        if f"{file}:{func}" == name:
            lines.append(f"{name}: {calls} calls, {own:.2f}s own, {cum:.2f}s cumulative")
            ranked = sorted(by.items(), key=lambda kv: -kv[1][3])[:count]
            lines += [
                f"  {n:>10} {t:8.2f} {c:8.2f}  {f}:{ln}({fn})"
                for (f, ln, fn), (_, n, t, c) in ranked
            ]
    return "\n".join(lines)


def main(argv=None):
    """Measure each input; print the totals, the slowest inputs and the profile's top."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("reduce", "census"))
    ap.add_argument("files", nargs="*", type=pathlib.Path, metavar="FILE.c")
    ap.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    ap.add_argument("--ioccc", metavar="GLOB", help="fetched IOCCC winners, as YEAR/NAME")
    ap.add_argument("--winners", type=pathlib.Path, help="a winners tree, not the fetched one")
    ap.add_argument("--csmith", metavar="SEEDS", help="Csmith programs of these seeds")
    ap.add_argument("--out", type=pathlib.Path, default=pathlib.Path("out/perf"))
    ap.add_argument("--timeout", type=int, default=120, help="seconds per input")
    ap.add_argument("--profile", action="store_true", help="cProfile over every input")
    ap.add_argument("--top", type=int, default=30, help="functions the profile prints")
    ap.add_argument("--callers", action="append", default=[], metavar="FILE.py:FUNCTION")
    args = ap.parse_args(argv)
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 20000))
    args.out.mkdir(parents=True, exist_ok=True)
    inputs = [(f.stem, f, [f"-I{d}" for d in args.include]) for f in args.files]
    inputs += ioccc(args.ioccc, args.winners) if args.ioccc else []
    inputs += csmith(args.csmith, args.out / "csmith") if args.csmith else []
    run = reduce_input if args.command == "reduce" else census_input
    profile = cProfile.Profile() if args.profile else None
    if profile is None:
        rows = measure(run, inputs, args.out, args.timeout)
    else:
        rows = profile.runcall(measure, run, inputs, args.out, args.timeout)
        profile.dump_stats(args.out / "perf.prof")
    lines = [f"{label}\t{outcome}\t{a:.3f}\t{b:.3f}" for label, outcome, a, b in rows]
    (args.out / "times.tsv").write_text("\n".join(lines) + "\n")
    done = [r for r in rows if r[1] == "ok"]
    print(f"{args.command}: {len(done)} of {len(rows)} inputs", end=", ")
    print(f"load {sum(r[2] for r in done):.2f}s, run {sum(r[3] for r in done):.2f}s")
    for label, outcome, _, took in sorted(rows, key=lambda r: -r[3])[:10]:
        print(f"  {took:8.2f}s {outcome:8} {label}")
    if profile is not None:
        print(top(profile, "tottime", args.top), top(profile, "cumulative", args.top))
        print("\n".join(callers(profile, name, args.top) for name in args.callers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
