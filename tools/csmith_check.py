"""Differential check of the reducer on Csmith programs: ``csmith_check.py [--seeds A:B]
[-j N] [--out DIR]``. Each seed's program and its reduction are built and run; their
checksums must match. Failing seeds are kept in ``OUT/<seed>/``; exit status 1 if any."""

import argparse
import concurrent.futures
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
from collections import Counter

from tqdm import tqdm

CSMITH_ARGS = "--max-funcs 6 --max-block-depth 4"
CC = ["gcc", "-w", "-O1"]
FAILURES = ("differs", "reduce-error", "reduce-timeout", "reduced-no-build")
OUTCOMES = ("same", *FAILURES, "skipped")


def csmith_include():
    """The directory holding ``csmith.h``."""
    for d in ("/usr/include/csmith", "/usr/local/include/csmith", "/usr/include/csmith-2.3.0"):
        if pathlib.Path(d, "csmith.h").is_file():
            return d
    raise SystemExit("csmith.h not found: install csmith's headers")


def run(cmd, timeout, cwd):
    """``(return code or 'timeout', stdout, stderr)`` of ``cmd``."""
    try:
        got = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        return got.returncode, got.stdout, got.stderr
    except subprocess.TimeoutExpired:
        return "timeout", b"", b""


def build_run(src, exe, include, timeout, cwd):
    """``(built, (return code, stdout))`` of ``src`` built to ``exe`` and run."""
    code, _, _ = run([*CC, f"-I{include}", src, "-o", exe], 300, cwd)
    if code != 0:
        return False, None
    code, out, _ = run([f"./{exe}"], timeout, cwd)
    return True, (code, out)


def check(seed, work, include, args):
    """One seed's outcome."""
    work.mkdir(parents=True, exist_ok=True)
    gen = ["csmith", "--seed", str(seed), *shlex.split(args.csmith_args), "-o", "orig.c"]
    built, want = run(gen, 120, work)[0] == 0, None
    if built:
        built, want = build_run("orig.c", "orig", include, args.timeout, work)
    if not built or want[0] != 0:
        return "skipped", "original not generated, built or finished"
    code, _, err = run(
        ["wayward-eagle", "reduce", "orig.c", "-I", include, "-o", "reduced.c"],
        args.reduce_timeout,
        work,
    )
    if code == "timeout":
        return "reduce-timeout", ""
    if code != 0:
        return "reduce-error", err.decode(errors="replace").strip().splitlines()[-1][:300]
    built, got = build_run("reduced.c", "reduced", include, args.timeout, work)
    if not built:
        return "reduced-no-build", ""
    if got != want:
        return "differs", f"{want!r} != {got!r}"[:300]
    return "same", ""


def one(seed, include, args):
    """``(seed, outcome, detail)``; the seed's files kept only when it fails."""
    work = args.out / str(seed)
    shutil.rmtree(work, ignore_errors=True)
    outcome, detail = check(seed, work, include, args)
    if outcome not in FAILURES:
        shutil.rmtree(work, ignore_errors=True)
    else:
        (work / "outcome.txt").write_text(f"{outcome}\n{detail}\n")
    return seed, outcome, detail


def seeds_of(spec):
    """Seeds of comma-separated items, each a seed or ``A:B`` (``A`` to ``B - 1``)."""
    out = []
    for item in spec.split(","):
        a, _, b = item.partition(":")
        out += range(int(a), int(b)) if b else [int(a)]
    return sorted(set(out))


def main(argv=None):
    """Check each seed, ``jobs`` at a time; exit status 1 if any fails."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1:101", help="seeds and A:B ranges, comma-separated")
    ap.add_argument("-j", "--jobs", type=int, default=len(os.sched_getaffinity(0)))
    ap.add_argument("--out", type=pathlib.Path, default=pathlib.Path("out/csmith"))
    ap.add_argument("--csmith-args", default=CSMITH_ARGS, help="options to csmith")
    ap.add_argument("--timeout", type=float, default=10.0, help="seconds per program run")
    ap.add_argument("--reduce-timeout", type=float, default=600.0)
    args = ap.parse_args(argv)
    include = csmith_include()
    args.out.mkdir(parents=True, exist_ok=True)
    results = []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        futs = [pool.submit(one, s, include, args) for s in seeds_of(args.seeds)]
        done = concurrent.futures.as_completed(futs)
        for fut in tqdm(done, total=len(futs), desc="csmith", unit="seed"):
            results.append(fut.result())
    results.sort()
    (args.out / "results.json").write_text(json.dumps(results, indent=1))
    counts = Counter(o for _, o, _ in results)
    print(", ".join(f"{o} {counts[o]}" for o in OUTCOMES))
    for seed, outcome, detail in results:
        if outcome in FAILURES:
            print(f"seed {seed}: {outcome} {detail}")
    return 1 if any(counts[o] for o in FAILURES) else 0


if __name__ == "__main__":
    sys.exit(main())
