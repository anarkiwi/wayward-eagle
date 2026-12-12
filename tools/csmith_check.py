"""Differential check of the reducer on Csmith programs: ``csmith_check.py [--seeds A:B]
[-j N] [--out DIR] [--volatile]``. Each seed's program and its reduction are built and run;
their checksums, and with ``--volatile`` their volatile accesses, must match. Failing seeds
are kept in ``OUT/<seed>/``; exit status 1 if any."""

import argparse
import concurrent.futures
import json
import os
import pathlib
import random
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter

from tqdm import tqdm

import volatile_trace

CSMITH_ARGS = "--max-funcs 6 --max-block-depth 4"
CC = ["gcc", "-w", "-O1"]
FAILURES = ("differs", "volatile-differs", "reduce-error", "reduce-timeout", "reduced-no-build")
RUNTIME = pathlib.Path(__file__).with_name("volatile_trace.c")
LOCAL = re.compile(r"^(\s+(?:const )?)(u?int(?:8|16|32|64)_t (l_\d+)(?: = .*|;))$", re.M)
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


def volatilize(text, seed, rate):
    """Csmith program ``text`` with a seeded ``rate`` of its scalar locals whose address is
    never taken made ``volatile``, and how many."""
    rng, made = random.Random(seed), 0

    def pick(m):
        nonlocal made
        if f"&{m.group(3)}" in text or rng.random() >= rate:
            return m.group(0)
        made += 1
        return f"{m.group(1)}volatile {m.group(2)}"

    return LOCAL.sub(pick, text), made


def traced(src, exe, include, cwd):
    """Build ``src`` to ``exe`` with each volatile access logged; True when it builds."""
    ll = f"{exe}.ll"
    code, _, _ = run(
        ["clang", "-w", "-O0", f"-I{include}", "-S", "-emit-llvm", src, "-o", ll], 300, cwd
    )
    if code != 0:
        return False
    path = pathlib.Path(cwd, ll)
    path.write_text(volatile_trace.instrument(path.read_text("utf-8")), "utf-8")
    code, _, _ = run(["clang", "-w", "-O0", ll, str(RUNTIME), "-o", exe], 300, cwd)
    return code == 0


def build_run(src, exe, cwd, include, args):
    """``(built, (return code, stdout, volatile trace))`` of ``src`` built to ``exe`` and run;
    the trace ``None`` unless ``args.volatile``."""
    volatile = args.volatile
    if volatile:
        built = traced(src, exe, include, cwd)
    else:
        built = run([*CC, f"-I{include}", src, "-o", exe], 300, cwd)[0] == 0
    if not built:
        return False, None
    trace = pathlib.Path(cwd, f"{exe}.trace")
    trace.unlink(missing_ok=True)
    env = {**os.environ, "VOLATILE_TRACE": str(trace.resolve())}
    try:
        got = subprocess.run(
            [f"./{exe}"],
            cwd=cwd,
            capture_output=True,
            timeout=args.timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            env=env,
        )
        code, out = got.returncode, got.stdout
    except subprocess.TimeoutExpired:
        code, out = "timeout", b""
    return True, (code, out, trace.read_text("utf-8") if volatile and trace.exists() else None)


def check(seed, work, include, args):
    """One seed's outcome."""
    work.mkdir(parents=True, exist_ok=True)
    gen = ["csmith", "--seed", str(seed), *shlex.split(args.csmith_args), "-o", "orig.c"]
    built, want = run(gen, 120, work)[0] == 0, None
    if built and args.volatile:
        orig = work / "orig.c"
        text, made = volatilize(orig.read_text(), seed, args.volatile_rate)
        orig.write_text(text)
        built = made > 0
    if built:
        built, want = build_run("orig.c", "orig", work, include, args)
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
    built, got = build_run("reduced.c", "reduced", work, include, args)
    if not built:
        return "reduced-no-build", ""
    return compare(want, got)


def compare(want, got):
    """The outcome of the reduced program's run ``got`` against the original's ``want``."""
    if got[:2] != want[:2]:
        return "differs", f"{want[:2]!r} != {got[:2]!r}"[:300]
    if got[2] != want[2]:
        heads = [(t or "").partition("\n")[0] for t in (want[2], got[2])]
        return "volatile-differs", f"accesses and hash {heads[0]} != {heads[1]}"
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
    ap.add_argument(
        "--volatile",
        action="store_true",
        help="make some locals volatile, build with clang and compare volatile accesses too",
    )
    ap.add_argument(
        "--volatile-rate", type=float, default=0.3, help="share of locals made volatile"
    )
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
