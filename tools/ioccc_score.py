"""Score the reducer on the IOCCC winners (docs/ioccc.md): ``ioccc_score.py [OUTDIR] [-j N]
[--only GLOB] [--winners DIR] [--fetch]``. Each entry, fetched once into the gitignored
``out/ioccc/winner``, is built, reduced, rebuilt and run on the original's probes; outcomes,
complexity and census sites before and after go to ``OUTDIR/score.json``."""

import argparse
import concurrent.futures
import fnmatch
import json
import multiprocessing
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from collections import Counter
from typing import NamedTuple

from tqdm import tqdm

ROOT = pathlib.Path(__file__).resolve().parent.parent
REV = "0464ef4f9b4e211259a41cac89fc5be0b8b10d8d"
URL = f"https://codeload.github.com/ioccc-src/winner/tar.gz/{REV}"
WINNERS = ROOT / "out" / "ioccc" / "winner"
MAKEVARS = ("CSTD", "CDEFINE", "CINCLUDE", "LDFLAGS", "ENTRY", "PROG")
KNOWN = {"X11_LIBDIR": "/usr/lib/x86_64-linux-gnu", "X11_INCDIR": "/usr/include"}
PARSE_FLAGS = ("-D", "-U", "-std", "-include", "-I")
LENIENT = [
    "-Wno-error=implicit-int",
    "-Wno-error=implicit-function-declaration",
    "-Wno-error=int-conversion",
    "-Wno-error=incompatible-pointer-types",
]
PERMISSIVE = [
    "-w",
    "-fcommon",
    "-Wno-error=implicit-int",
    "-Wno-error=implicit-function-declaration",
    "-Wno-error=int-conversion",
    "-Wno-error=incompatible-pointer-types",
]
OUTCOMES = (
    "same",
    "untestable",
    "differs",
    "reduced-no-build",
    "reduce-error",
    "reduce-timeout",
    "no-parse",
    "no-build",
    "no-flags",
)


def fetch(dest=WINNERS, url=URL):
    """``dest``, the winners tree at :data:`REV`, downloaded and unpacked there unless a
    ``.rev`` file there already names it."""
    stamp = dest / ".rev"
    if stamp.is_file() and stamp.read_text().strip() == REV:
        return dest
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tgz = dest.with_suffix(".tar.gz")
    with urllib.request.urlopen(url, timeout=600) as r, open(tgz, "wb") as f:
        with tqdm(desc="winners", unit="B", unit_scale=True) as progress:
            while chunk := r.read(1 << 20):
                f.write(chunk)
                progress.update(len(chunk))
    with tarfile.open(tgz) as tar:
        top = tar.getmembers()[0].name.split("/")[0]
        tar.extractall(dest.parent, filter="data")
    tgz.unlink()
    (dest.parent / top).rename(dest)
    stamp.write_text(REV + "\n")
    return dest


def makevars(path):
    """``{name: value}`` of a Makefile's plain assignments, ``+=`` appended, ``${X}`` expanded;
    ``None`` for a value that cannot be expanded."""
    raw = {}
    text = re.sub(r"\\\n", " ", path.read_text(errors="replace"))
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z0-9_]+)\s*(\+?=)\s*(.*)$", line)
        if m:
            name, op, val = m.groups()
            raw[name] = f"{raw.get(name, '')} {val}" if op == "+=" else val
    raw = {**KNOWN, **raw}

    def expand(val, depth=0):
        if depth > 8 or "`" in val or "$(" in val:
            return None
        out, pos = [], 0
        for m in re.finditer(r"\$\{([A-Za-z0-9_]+)\}", val):
            sub = raw.get(m.group(1))
            sub = None if sub is None else expand(sub, depth + 1)
            if sub is None:
                return None
            out += [val[pos : m.start()], sub]
            pos = m.end()
        return "".join(out + [val[pos:]]).strip()

    return {k: expand(raw.get(k, "")) for k in MAKEVARS}


def entries(root, only):
    """Each ``(YEAR/NAME, directory)`` of the winners checkout matching glob ``only``."""
    for mk in sorted(root.glob("[12][0-9][0-9][0-9]/*/Makefile")):
        name = f"{mk.parent.parent.name}/{mk.parent.name}"
        if fnmatch.fnmatch(name, only):
            yield name, mk.parent


#: The build environment: ``__DATE__`` and ``__TIME__`` fixed, so every build is of one program.
BUILD_ENV = {**os.environ, "SOURCE_DATE_EPOCH": "0", "LC_ALL": "C"}


#: The clock every probe starts at (libfaketime): a program reading the time runs alike each time.
CLOCK = "@2000-01-01 00:00:00"


#: The original's checking build: unoptimised, stopping at the first undefined behaviour seen.
CHECKED = ("-O0", "-fsanitize=address,undefined", "-fno-sanitize-recover=all")


def build(src, flags, out, cwd, opt=("-O1",), *, timeout=120):  # pylint: disable=too-many-arguments
    """Compile ``src`` to ``out`` with options ``opt``; True when it builds in ``timeout``
    seconds."""
    cc, ld = flags
    try:
        run = subprocess.run(
            ["gcc", *PERMISSIVE, *opt, *cc, src.name, "-o", str(out), *ld, "-lm"],
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            env=BUILD_ENV,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False
    return run.returncode == 0


def main_falls_off(src, flags, cwd, *, timeout=120):
    """Whether ``main`` of ``src`` may end without returning a value, which leaves the exit
    status undefined before C99 (gcc's ``-Wreturn-type``, in the entry's own standard); True
    when gcc does not tell in ``timeout`` seconds."""
    cc, _ = flags
    try:
        run = subprocess.run(
            [
                "gcc",
                *PERMISSIVE[1:],
                "-O1",
                "-Wreturn-type",
                *cc,
                "-c",
                src.name,
                "-o",
                "/dev/null",
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=BUILD_ENV,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return True
    where = None
    for line in run.stderr.splitlines():
        if "In function '" in line:
            where = line.split("In function '")[1].split("'")[0]
        elif "control reaches end of non-void function" in line and where == "main":
            return True
    return False


def probe(exe, entry, run, stdin, timeout):
    """``(exit code or 'timeout', stdout, stderr)`` of ``exe`` run as ``./a.out`` with no
    arguments in ``run``, a fresh copy of the original entry ``entry``, its clock at
    :data:`CLOCK`: every build runs at the same path and time beside the same files."""
    shutil.rmtree(run, ignore_errors=True)
    shutil.copytree(entry, run, symlinks=True)
    shutil.copy2(exe, run / "a.out")
    env = {"PATH": "/usr/bin:/bin", "TERM": "dumb", "LANG": "C", "COLUMNS": "80", "LINES": "24"}
    env["ASAN_OPTIONS"] = "detect_leaks=0:verify_asan_link_order=0"
    with open(stdin, "rb") as f:
        try:
            got = subprocess.run(
                ["faketime", "-f", CLOCK, "./a.out"],
                cwd=run,
                stdin=f,
                capture_output=True,
                timeout=timeout,
                env=env,
                check=False,
            )
            return got.returncode, got.stdout[: 1 << 20], got.stderr[: 1 << 16]
        except subprocess.TimeoutExpired:
            return "timeout", b"", b""


def probes(exe, entry, run, stdins, timeout):
    """Each probe's result, run twice: ``None`` for one whose two runs differ or time out."""
    out = []
    for s in stdins:
        a, b = probe(exe, entry, run, s, timeout), probe(exe, entry, run, s, timeout)
        out.append(a if a == b and a[0] != "timeout" else None)
    return out


def flags_of(var):
    """``(compile flags, link flags)`` from an entry's Makefile values."""
    cc = shlex.split(" ".join(var[k] for k in ("CSTD", "CDEFINE", "CINCLUDE")))
    return cc, shlex.split(var["LDFLAGS"])


def parse_args(cc):
    """The flags of ``cc`` clang parses with, each separate operand kept, then :data:`LENIENT`."""
    out, keep = [], False
    for a in cc:
        if keep or a.startswith(PARSE_FLAGS):
            out.append(a)
            keep = not keep and a in PARSE_FLAGS
    return out + LENIENT


def census_of(path, cc):
    """``(summed complexity, largest complexity, functions, sites per class)`` of ``path``."""
    from wayward_eagle import census  # pylint: disable=import-outside-toplevel

    rep = census.census(str(path), args=parse_args(cc))
    cx = list(rep.complexity.values())
    counts = {k: v for k, v in rep.counts().items() if v and k != "cognitive-complexity"}
    return sum(cx), max(cx, default=0), len(cx), counts


def reduce_file(src, out, cc, functions=None):
    """Reduce ``src``, parsed with the flags of ``cc`` clang takes, to ``out``, only the
    functions named ``functions`` when given; whether the text changed."""
    # pylint: disable=import-outside-toplevel
    from pycparser import c_ast
    from wayward_eagle.c import load, reduce_unit
    from wayward_eagle.c.reduce import BYTES

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 20000))
    status = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int"]))
    unit = load(str(src), args=parse_args(cc))
    text = reduce_unit(unit, status, functions=functions)
    out.write_text(text, errors=BYTES)
    return text != unit.text.decode(errors=BYTES)


def isolated(fn, timeout, *args):
    """Run ``fn(*args)`` in a child process: ``(failure or None, result, error text)``."""
    ctx = multiprocessing.get_context("forkserver")
    pool = concurrent.futures.ProcessPoolExecutor(1, mp_context=ctx)
    fut = pool.submit(fn, *args)
    try:
        return None, fut.result(timeout=timeout), ""
    except concurrent.futures.TimeoutError:
        for p in pool._processes.values():  # pylint: disable=protected-access
            p.kill()
        return "timeout", None, ""
    except Exception as e:  # pylint: disable=broad-exception-caught
        first = str(e).splitlines()[0][:200] if str(e) else ""
        return "error", None, f"{type(e).__name__}: {first}"
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def resolve(entry):
    """``(source name, compile flags, link flags)`` of an entry, or ``None``."""
    var = makevars(entry / "Makefile")
    if any(var[k] is None for k in MAKEVARS) or not var["PROG"]:
        return None
    src_name = f"{var['PROG']}.c"
    if not (entry / src_name).is_file():
        return None
    return src_name, *flags_of(var)


def defined(want, alt, status=True):
    """The fields of each probe result ``want`` (of the original) that ``alt`` (of the
    original's checking build, :data:`CHECKED`) agrees on, the exit status only where
    ``status`` holds: a field that differs depends on undefined behaviour."""
    out = []
    for x, y in zip(want, alt):
        fields = range(0 if status else 1, 3)
        keep = None if x is None or y is None else tuple(i for i in fields if x[i] == y[i])
        out.append(keep or None)
    return out


#: How many times as long a probe the reduced build did not settle in is given again.
SLOW = 4


class Probing(NamedTuple):
    """How builds are probed: the inputs, the seconds per run, and whether the exit status
    counts."""

    stdins: list
    timeout: float
    status: bool = True


def behaviour(entry, builds, run, probing):
    """``(outcome, probes compared)`` of the reduced build ``builds[2]`` against the original
    ``builds[0]`` in the fields its checking build ``builds[1]`` agrees on (the exit status
    only where ``probing`` counts it); a probe the reduced build does not settle on in time
    is run again with :data:`SLOW` times as long."""
    slow = probing.timeout * SLOW
    want, alt, got = (probes(b, entry, run, probing.stdins, probing.timeout) for b in builds)
    got = [
        y if y is not None or x is None else probes(builds[2], entry, run, [s], slow)[0]
        for x, y, s in zip(want, got, probing.stdins)
    ]
    pairs = [
        ([x[i] for i in keep], None if y is None else [y[i] for i in keep])
        for x, keep, y in zip(want, defined(want, alt, probing.status), got)
        if keep
    ]
    if not pairs:
        return "untestable", 0
    return ("same" if all(x == y for x, y in pairs) else "differs"), len(pairs)


def reduce_entry(src, out, cc, timeout):
    """``(failure or None, census before, census after, error text)`` of reducing ``src`` to
    ``out``: ``no-parse`` when its census fails, ``reduce-error`` or ``reduce-timeout``."""
    err, before, msg = isolated(census_of, timeout, src, cc)
    if err:
        return "no-parse", None, None, msg
    err, _, msg = isolated(reduce_file, timeout, src, out, cc)
    if err:
        return f"reduce-{err}", before, None, msg
    return None, before, isolated(census_of, timeout, out, cc)[1], ""


def score(name, entry, outdir, timeout, reduce_timeout):
    """One entry's outcome and measures."""
    rec = {"entry": name}
    got = resolve(entry)
    if got is None:
        return {**rec, "outcome": "no-flags"}
    src_name, *flags = got
    orig, red = outdir / name / "orig", outdir / name / "reduced"
    shutil.rmtree(outdir / name, ignore_errors=True)
    shutil.copytree(entry, orig, symlinks=True)
    shutil.copytree(entry, red, symlinks=True)
    if not build(orig / src_name, flags, orig / "a.out", orig):
        return {**rec, "outcome": "no-build"}
    if not build(orig / src_name, flags, orig / "a0.out", orig, CHECKED):
        build(orig / src_name, flags, orig / "a0.out", orig, ("-O0",))
    err, rec["before"], rec["after"], msg = reduce_entry(
        orig / src_name, red / src_name, flags[0], reduce_timeout
    )
    if err:
        return {**rec, "outcome": err, "error": msg}
    if not build(red / src_name, flags, red / "a.out", red):
        return {**rec, "outcome": "reduced-no-build"}
    probing = Probing(
        ["/dev/null", str(entry / src_name)],
        timeout,
        not main_falls_off(orig / src_name, flags, orig),
    )
    rec["outcome"], rec["probes"] = behaviour(
        entry, (orig / "a.out", orig / "a0.out", red / "a.out"), outdir / name / "run", probing
    )
    return rec


def totals(label, rs):
    """Print the complexity totals of results ``rs``."""
    b, a = sum(r["before"][0] for r in rs), sum(r["after"][0] for r in rs)
    mb, ma = sum(r["before"][1] for r in rs), sum(r["after"][1] for r in rs)
    lower = sum(r["after"][0] < r["before"][0] for r in rs)
    higher = sum(r["after"][0] > r["before"][0] for r in rs)
    print(
        f"{label}: {len(rs)} entries, complexity {b} -> {a}, "
        f"largest per entry summed {mb} -> {ma}, lower {lower}, higher {higher}"
    )


def summary(results):
    """Print outcome counts, complexity totals and census sites per class."""
    got = Counter(r["outcome"] for r in results)
    print(f"entries {len(results)}")
    for o in OUTCOMES:
        print(f"  {o:18} {got[o]}")
    both = [r for r in results if r.get("before") and r.get("after")]
    kept = [r for r in both if r["outcome"] in ("same", "untestable")]
    totals("reduced", both)
    totals("reduced, not shown to differ", kept)
    cb, ca = Counter(), Counter()
    for r in both:
        cb.update(r["before"][3])
        ca.update(r["after"][3])
    print("census sites, reduced entries:")
    for k in sorted(set(cb) | set(ca), key=lambda k: -cb[k]):
        print(f"  {k:28} {cb[k]:6} -> {ca[k]}")


def main(argv=None):
    """Score every matching entry, ``jobs`` at a time, or summarise an earlier score."""
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=pathlib.Path, nargs="?", default=ROOT / "out/ioccc/score")
    ap.add_argument(
        "--winners", type=pathlib.Path, help="a winners tree instead of the fetched one"
    )
    ap.add_argument("-j", "--jobs", type=int, default=len(os.sched_getaffinity(0)))
    ap.add_argument("--only", default="*", help="entries as a YEAR/NAME glob")
    ap.add_argument("--timeout", type=float, default=3.0, help="seconds per probe run")
    ap.add_argument("--reduce-timeout", type=float, default=600.0)
    ap.add_argument("--summary", action="store_true", help="summarise OUTDIR/score.json")
    ap.add_argument("--fetch", action="store_true", help="only fetch the winners")
    args = ap.parse_args(argv)
    args.outdir = args.outdir.resolve()
    out = args.outdir / "score.json"
    if args.summary:
        summary(json.loads(out.read_text()))
        return 0
    if args.fetch:
        fetch()
        return 0
    args.outdir.mkdir(parents=True, exist_ok=True)
    todo = list(entries(args.winners or fetch(), args.only))
    results = []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        futs = [
            pool.submit(score, n, e, args.outdir, args.timeout, args.reduce_timeout)
            for n, e in todo
        ]
        done = concurrent.futures.as_completed(futs)
        for fut in tqdm(done, total=len(futs), desc="ioccc", unit="entry"):
            results.append(fut.result())
    results.sort(key=lambda r: r["entry"])
    out.write_text(json.dumps(results, indent=1))
    summary(results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
