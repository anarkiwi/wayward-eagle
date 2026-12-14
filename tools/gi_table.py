"""Tabulate tools/gi_measure.sh runs side by side: ``gi_table.py GI_DIR LABEL=OUT...``. Per
tune and run, the gotos and summed cognitive complexity of its whole readability C (this
checkout's census), the same of its play units (tools/liftcheck.py), its PRG bytes and whether
make check and liftcheck passed, as a Markdown table."""

import argparse
import json
import pathlib
import re
import subprocess
import sys

from tqdm import tqdm

TUNES = ("commando", "automatas", "ghouls", "incoherent", "emomyst")
#: The columns: (label, key of :func:`measure`).
COLUMNS = (
    ("gotos", "goto"),
    ("cognitive", "cognitive"),
    ("play gotos", "play_goto"),
    ("play cognitive", "play_cognitive"),
    ("PRG bytes", "prg"),
    ("check", "check"),
    ("liftcheck", "liftcheck"),
)


def census(path, includes):
    """``(gotos, summed cognitive complexity)`` of C file ``path``."""
    exe = pathlib.Path(sys.executable).with_name("wayward-eagle")
    args = [str(exe), "census", "--json", str(path)]
    args += [x for d in includes for x in ("-I", str(d))]
    run = subprocess.run(args, capture_output=True, text=True, check=True)
    got = next(iter(json.loads(run.stdout).values()))
    return got["counts"].get("goto", 0), sum(got["complexity"].values())


def status(out, tune, what):
    """``OK``, ``FAILED`` or ``-`` of ``what`` (check, liftcheck) for ``tune`` in ``status.txt``."""
    path = out / "status.txt"
    text = path.read_text("utf-8") if path.exists() else ""
    m = re.search(rf"^{re.escape(tune)}: {what} (\w+)$", text, re.M)
    return m.group(1) if m else "-"


def measure(gi, out, tune):
    """``{key: value}`` of ``tune`` in run directory ``out``."""
    got = {"goto": "-", "cognitive": "-", "prg": "-"}
    c = out / "readability" / f"{tune}.c"
    if c.exists():
        got["goto"], got["cognitive"] = census(c, [c.parent, gi / "c64"])
    prg = out / "prg.json"
    if prg.exists():
        got["prg"] = json.loads(prg.read_text("utf-8")).get(tune, "-")
    lc = out / f"{tune}.liftcheck.json"
    lift = json.loads(lc.read_text("utf-8"))["lift"] if lc.exists() else {}
    got["play_goto"] = lift.get("goto", "-")
    got["play_cognitive"] = lift.get("cognitive", "-")
    got["check"] = status(out, tune, "check")
    got["liftcheck"] = status(out, tune, "liftcheck")
    return got


def table(rows, labels):
    """Markdown lines of ``rows`` ``{(tune, label): measures}``."""
    head = ["tune", *(f"{c} {lab}" for c, _ in COLUMNS for lab in labels)]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for tune in sorted({t for t, _ in rows}, key=TUNES.index):
        cells = [str(rows[tune, lab][k]) for _, k in COLUMNS for lab in labels]
        lines.append("| " + " | ".join([tune, *cells]) + " |")
    return lines


def main(argv=None):
    """Print the table."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("gi", type=pathlib.Path)
    ap.add_argument("runs", nargs="+", help="LABEL=OUT")
    args = ap.parse_args(argv)
    runs = [r.split("=", 1) for r in args.runs]
    jobs = [(t, lab, pathlib.Path(o)) for t in TUNES for lab, o in runs]
    rows = {(t, lab): measure(args.gi, o, t) for t, lab, o in tqdm(jobs, desc="runs", unit="tune")}
    print("\n".join(table(rows, [lab for lab, _ in runs])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
