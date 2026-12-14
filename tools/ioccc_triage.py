"""Find the functions whose reduction breaks an IOCCC entry (docs/ioccc.md).

``ioccc_triage.py SCOREDIR ENTRY...``: each function of an entry tools/ioccc_score.py scored
into SCOREDIR is reduced alone, rebuilt and probed; those whose program no longer builds or
behaves differently are printed, with the first compiler error of each that does not build."""

import argparse
import pathlib
import shutil
import subprocess
import sys

from tqdm import tqdm

import ioccc_score


def functions(src, cc):
    """The names of the functions defined in ``src``, parsed with the flags of ``cc``."""
    from wayward_eagle.c import load  # pylint: disable=import-outside-toplevel

    return [f.decl.name for f in load(str(src), args=ioccc_score.parse_args(cc)).functions]


def reduce_alone(src, out, cc, name):
    """Reduce only function ``name`` of ``src`` to ``out``; whether its text changed."""
    # pylint: disable=import-outside-toplevel
    from pycparser import c_ast
    from wayward_eagle.c import load, reduce_unit

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 20000))
    status = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int"]))
    unit = load(str(src), args=ioccc_score.parse_args(cc))
    text = reduce_unit(unit, status, functions={name})
    out.write_text(text)
    return text != reduce_unit(unit, status, functions=set())


def build_error(src, flags, cwd):
    """The first error line of building ``src`` in ``cwd``, or None when it builds."""
    cc, ld = flags
    run = subprocess.run(
        ["gcc", *ioccc_score.PERMISSIVE, "-O1", *cc, src.name, "-o", "a.out", *ld, "-lm"],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        env=ioccc_score.BUILD_ENV,
        check=False,
    )
    if run.returncode == 0:
        return None
    return next((x for x in run.stderr.splitlines() if "error" in x), run.stderr[:200])


def verdict(orig, work, flags, timeout):
    """``no-build ERROR``, ``differs`` or None of the reduced copy ``work`` of entry ``orig``."""
    src_name = ioccc_score.resolve(orig)[0]
    bad = build_error(work / src_name, flags, work)
    if bad is not None:
        return f"no-build {bad}"
    builds = (orig / "a.out", orig / "a0.out", work / "a.out")
    stdins = ["/dev/null", str(orig / src_name)]
    status = not ioccc_score.main_falls_off(orig / src_name, flags, orig)
    probing = ioccc_score.Probing(stdins, timeout, status)
    got = ioccc_score.behaviour(orig, builds, orig.parent / "run", probing)
    return "differs" if got[0] == "differs" else None


def triage(scoredir, name, timeout):
    """``[(function, verdict)]`` of the functions of entry ``name`` whose reduction alone
    leaves a program that does not build or that differs on a probe."""
    orig = scoredir / name / "orig"
    src_name, *flags = ioccc_score.resolve(orig)
    out = []
    for fn in tqdm(functions(orig / src_name, flags[0]), desc=name, unit="function", leave=False):
        work = scoredir / name / f"alone-{fn}"
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(orig, work, symlinks=True)
        err, changed, msg = ioccc_score.isolated(
            reduce_alone, 600, orig / src_name, work / src_name, flags[0], fn
        )
        got = f"reduce-{err} {msg}" if err else changed and verdict(orig, work, flags, timeout)
        if got:
            out.append((fn, got))
        else:
            shutil.rmtree(work)
    return out


def main(argv=None):
    """Print each entry's breaking functions."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("scoredir", type=pathlib.Path)
    ap.add_argument("entries", nargs="+")
    ap.add_argument("--timeout", type=float, default=3.0, help="seconds per probe run")
    args = ap.parse_args(argv)
    for name in tqdm(args.entries, desc="entries", unit="entry"):
        for fn, why in triage(args.scoredir.resolve(), name, args.timeout):
            print(f"{name}\t{fn}\t{why}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
