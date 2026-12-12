"""Find the functions whose reduction changes a program's volatile accesses:
``volatile_triage.py DIR...``, each ``DIR`` a ``csmith_check.py --volatile`` case holding
``orig.c``. Each function the reducer changes is reduced alone, built with the tracer and
run; those whose trace differs from the original's are printed with both traces' heads."""

import argparse
import pathlib
import subprocess
import sys

from tqdm import tqdm

import csmith_check


def trace_of(src, exe, cwd, include):
    """The volatile trace of ``src`` built to ``exe`` and run, None when it does not build."""
    if not csmith_check.traced(src, exe, include, cwd):
        return None
    trace = pathlib.Path(cwd, f"{exe}.trace")
    trace.unlink(missing_ok=True)
    env = {"VOLATILE_TRACE": str(trace.resolve())}
    subprocess.run([f"./{exe}"], cwd=cwd, env=env, capture_output=True, timeout=60, check=False)
    return trace.read_text("utf-8") if trace.exists() else ""


def changed(work, include):
    """The functions of ``work/orig.c`` the reducer changes."""
    got = subprocess.run(
        [sys.executable, str(pathlib.Path(__file__).with_name("reduce_one.py")), "orig.c", "-"]
        + ["-I", include, "--status-type", "int"],
        cwd=work,
        capture_output=True,
        check=True,
        text=True,
    )
    return got.stdout.split()


def triage(work, include):
    """``[(function, original trace head, reduced trace head)]`` of ``work``'s functions
    whose reduction alone changes the trace."""
    tri = work / "triage"
    tri.mkdir(exist_ok=True)
    (tri / "orig.c").write_bytes((work / "orig.c").read_bytes())
    want = trace_of("orig.c", "orig", tri, include)
    out = []
    for name in tqdm(changed(tri, include), desc=work.name, unit="fn", leave=False):
        src = f"{name}.c"
        subprocess.run(
            [sys.executable, str(pathlib.Path(__file__).with_name("reduce_one.py"))]
            + ["orig.c", src, name, "-I", include, "--status-type", "int"],
            cwd=tri,
            check=True,
        )
        got = trace_of(src, name, tri, include)
        if got != want:
            heads = [(t or "").partition("\n")[0] for t in (want, got)]
            out.append((name, *heads))
    return out


def main(argv=None):
    """Print each case's functions whose reduction changes its volatile accesses."""
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+", type=pathlib.Path)
    args = ap.parse_args(argv)
    include = csmith_check.csmith_include()
    for work in tqdm(args.dirs, desc="cases", unit="case"):
        for name, want, got in triage(work, include):
            print(f"{work.name} {name}: {want} -> {got}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
