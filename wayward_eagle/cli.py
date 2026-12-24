"""Command line for the C census, reduction, cursor and SID analyses."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pycparser import c_ast
from tqdm import tqdm

from . import cursors, recurrences, sidstate, sidtaint
from .c import load, reduce_unit, regions
from .c.reduce import BYTES
from .census import READERS, Unit, census_all


def _state_options(sub):
    state = sub.add_parser("sid-state", help="recover player state and display aliases")
    state.add_argument("file", type=Path, metavar="PLAY.c")
    state.add_argument(
        "--state",
        type=Path,
        metavar="STATE.c",
        help="append generated state definitions for analysis",
    )
    state.add_argument("-I", dest="include", action="append", default=[])
    state.add_argument("--entry", default="cgen_play")
    state.add_argument("--exclude-unresolved", action="store_true")
    state.add_argument("--format", choices=("json", "preview", "c"), default="json")


def _arguments(argv):
    ap = argparse.ArgumentParser(prog="wayward-eagle")
    sub = ap.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("sid-taint", "propagate SID register bits to play dependencies"),
        ("sid-recurrences", "identify repeated SID arithmetic and controlling state"),
    ):
        taint = sub.add_parser(name, help=help_text)
        taint.add_argument("file", metavar="FILE.c")
        taint.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
        taint.add_argument(
            "--exclude-unresolved", action="store_true", help="skip unknown voice offsets"
        )
        taint.add_argument("--format", choices=("json", "c"), default="json")
        taint.add_argument("--entry", default="cgen_play")
    _state_options(sub)
    cur = sub.add_parser("cursors", help="identify persistent indexed advances and resets")
    cur.add_argument("files", nargs="+", metavar="FILE.c")
    cur.add_argument("-I", dest="include", action="append", default=[])
    cen = sub.add_parser("census", help="readability defects of C files, by class")
    cen.add_argument("files", nargs="+", metavar="FILE.c")
    cen.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    cen.add_argument("-j", "--jobs", type=int, default=None)
    cen.add_argument("--json", action="store_true", help="sites, counts and complexity as JSON")
    cen.add_argument(
        "--reader",
        dest="readers",
        action="append",
        default=None,
        metavar="NAME",
        help="a function whose one call is no effect-in-condition (default io_read)",
    )
    reg = sub.add_parser(
        "regions", help="factor checks and outline independent regions of generated C"
    )
    reg.add_argument("file", metavar="FILE.c")
    reg.add_argument("-o", dest="out", default=None, metavar="OUT.c")
    reg.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    red = sub.add_parser("reduce", help="each function of a C file reduced, as C")
    red.add_argument("file", metavar="FILE.c")
    red.add_argument("-o", dest="out", default=None, metavar="OUT.c")
    red.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    red.add_argument("--status-type", default="int", help="type of exit codes (default int)")
    red.add_argument(
        "--carries",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="carry chains as sums",
    )
    red.add_argument(
        "--recut",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="labelled pieces cut again",
    )
    return ap.parse_args(argv)


def _state(args):
    """Analyse a split player in a temporary translation unit with its original headers."""
    with TemporaryDirectory() as scratch:
        path = args.file
        include = list(args.include)
        if args.state:
            path = Path(scratch) / "combined.c"
            play = args.file.read_bytes()
            path.write_bytes(play + b"\n" + args.state.read_bytes())
            include[:0] = [args.file.parent, args.state.parent]
        unit = Unit(path, args=[f"-I{d}" for d in include])
        display, summary = sidstate.recover(unit, args.entry, trusted=args.exclude_unresolved)
        if args.format != "json":
            if args.format == "c":
                display = sidstate.annotate(unit, summary)
            if args.state:
                display = b"\n".join(display.split(b"\n")[: play.count(b"\n") + 1])
            sys.stdout.buffer.write(display)
        else:
            print(json.dumps(summary, indent=2))
    return 0


def _analysis(args):
    if args.command == "cursors":
        data = {}
        for path in tqdm(args.files, desc="Cursor graphs", unit="file"):
            unit = Unit(path, args=[f"-I{d}" for d in args.include])
            data[path] = [row for fd in unit.functions for row in cursors.report(unit.flow(fd))]
    else:
        unit = Unit(args.file, args=[f"-I{d}" for d in args.include])
        analysis = recurrences if args.command == "sid-recurrences" else sidtaint
        data = analysis.analyze(unit, args.entry, trusted=args.exclude_unresolved)
        if args.format == "c":
            sys.stdout.buffer.write(analysis.annotate(unit, data))
            return 0
    print(json.dumps(data, indent=2))
    return 0


def main(argv=None):
    """Run a subcommand and return its exit status."""
    args = _arguments(argv)
    if args.command == "sid-state":
        return _state(args)
    if args.command in ("sid-taint", "sid-recurrences", "cursors"):
        return _analysis(args)
    if args.command == "regions":
        data = regions.rewrite(load(args.file, args.include))
        if args.out is None:
            sys.stdout.buffer.write(data)
        else:
            with open(args.out, "wb") as output:
                output.write(data)
        return 0
    if args.command == "reduce":
        status = c_ast.TypeDecl(None, [], None, c_ast.IdentifierType([args.status_type]))
        text = reduce_unit(
            load(args.file, args.include), status, carries=args.carries, recut=args.recut
        )
        if args.out is None:
            sys.stdout.buffer.write(text.encode(errors=BYTES))
        else:
            with open(args.out, "w", encoding="utf-8", errors=BYTES) as f:
                f.write(text)
        return 0
    readers = READERS if args.readers is None else args.readers
    reports = census_all(args.files, args.include, args.jobs, readers=readers)
    if args.json:
        out = {
            path: {
                "sites": [s._asdict() for s in rep.sites],
                "counts": rep.counts(),
                "complexity": rep.complexity,
                "locals": rep.locals,
                "lines": rep.lines,
                "statements": rep.statements,
                "names": dict(zip(("opaque", "declared"), rep.names)),
                "reasons": rep.reasons,
            }
            for path, rep in reports.items()
        }
        json.dump(out, sys.stdout, indent=1, sort_keys=True)
        print()
        return 0
    for path, rep in reports.items():
        print(path)
        for s in rep.sites:
            print(f"  {s.line}: {s.cls} [{s.function}] {s.detail}")
        print("  " + ", ".join(f"{c} {n}" for c, n in rep.counts().items() if n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
