# IOCCC score

`tools/ioccc_score.py` scores the reducer on obfuscated C: the winning entries of the
[International Obfuscated C Code Contest](https://github.com/ioccc-src/winner). The winners
are third-party code and are never committed: the tool fetches them, at the commit it pins
(`REV`), into the gitignored `out/ioccc/winner` on first use (or `--fetch` alone).

Each entry whose Makefile names its program and flags plainly is built with gcc, its census
taken, reduced (`reduce_unit`, parsed with the entry's `-D`, `-U`, `-std`, `-include` and
`-I` flags), its census taken again, rebuilt and run with no arguments on two inputs (empty,
and its own source), twice each; inputs on which the original's runs agree are compared
with the reduced program's.

What a probe compares is what the C defines:

- Every build runs as `./a.out` in a fresh copy of the original entry, at the same path, so
  its `argv[0]` and the files it reads are the original's.
- Builds use `SOURCE_DATE_EPOCH=0` and `LC_ALL=C`; runs see the clock fixed by `faketime`.
- The original is built a second time without optimisation under the address and
  undefined-behaviour sanitizers. A field of a probe (exit status, standard output,
  standard error) that the two builds of the original disagree on is not compared.
- The exit status is not compared when gcc's `-Wreturn-type` says `main` can run off its
  end.
- A probe the reduced build does not settle on in time is run again with `SLOW` times as
  long.

`tools/ioccc_triage.py SCOREDIR ENTRY...` reduces each function of a scored entry alone,
rebuilds it and judges it the same way, printing `entry`, `function` and the verdict (a
build error, `differs`, or a reduce failure) of each function that fails.

```sh
python3 tools/ioccc_score.py --fetch
docker build -f docker/csmith.Dockerfile -t wayward-eagle-csmith .
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD/out:/src/out" wayward-eagle-csmith python3 tools/ioccc_score.py -j 32
```

Outcomes are `same`, `untestable` (no input on which the original is deterministic),
`differs`, `reduced-no-build`, `reduce-error`, `reduce-timeout` (`--reduce-timeout`),
`no-parse`, `no-build` and `no-flags`. `OUTDIR/score.json` (default `out/ioccc/score`) holds
each entry's outcome and its summed and largest cognitive complexity, functions and census
sites per class before and after; `--summary` prints the totals of an earlier score,
`--only YEAR/NAME` (a glob) scores some entries and `--winners DIR` another tree.
