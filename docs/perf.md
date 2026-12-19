# Performance

`tools/perf.py` times `reduce` (`reduce_unit`) or `census` on a set of C inputs and keeps each
result, so two checkouts can be compared for speed and for identical output.

```sh
python3 tools/perf.py {reduce,census} [FILE.c...] [-I DIR] [--ioccc GLOB] [--winners DIR] \
    [--csmith SEEDS] [--out DIR] [--timeout S] [--profile] [--top N] [--callers FILE.py:FUNCTION]
```

- Inputs: C files named (parsed with `-I`), the IOCCC winners matching `GLOB` (`YEAR/NAME`,
  of the tree [ioccc_score.py](ioccc.md) fetches or of `--winners`), and Csmith programs of
  `SEEDS` (`A:B`, generated with `csmith_check.py`'s arguments; needs the Csmith image).
- Output under `--out` (default `out/perf`): each input's reduced C (`LABEL.c`) or census
  JSON (`LABEL.json`), and `times.tsv` (label, outcome, load seconds, run seconds). An input
  past `--timeout` or raising is listed with its outcome and writes nothing.
- Printed: inputs done, total load and run seconds, the ten slowest inputs; with `--profile`,
  cProfile's top `--top` functions by own and by cumulative time, and per `--callers` the
  callers a function's time is spent under. `perf.prof` keeps the profile for `pstats`.

Two checkouts compare with `diff -r -x times.tsv -x perf.prof -x csmith OLD NEW` (with
`-I " \* Options:"` for Csmith output, whose header names the run). Run each side in the
same image at the same CPU limit, one job at a time for wall times.

## Measurements

Version 0.7.4 against 0.7.3, in the Csmith image under Docker at two CPUs: 30 fuzz fixtures
(`tests/fixtures/fuzz`), the 279 IOCCC winners `reduce` loads (census: 254 before, 257
after), Csmith seeds 1:41 (`reduce`) and 1:21 (`census`). Run seconds exclude loading.

| Set | Unprofiled 0.7.3 | Unprofiled 0.7.4 | Profiled 0.7.3 | Profiled 0.7.4 |
|---|---|---|---|---|
| reduce Csmith | 45.3 | 10.5 | 163.2 | 27.9 |
| reduce IOCCC | 26.5 | 16.1 | 86.0 | 45.3 |
| reduce fuzz | 2.07 | 1.00 | 6.08 | 3.50 |
| census Csmith | 22.3 | 21.3 | 51.8 | 46.1 |
| census IOCCC (254 both load) | 205.7 | 204.3 | 247.9 | 230.4 |
| census fuzz (mean of 3) | 5.84 | 5.96 | 6.87 | 6.83 |

Reduced C is byte-identical on every input; census JSON is identical on every input 0.7.3
completes, and five inputs it raised on (`2000-robison`, `2005-aidan`, `2020-tsoj`, Csmith
4 and 9) now complete. Census time is mostly the clang-tidy run per file, and `reduce`'s
load mostly clang's AST dump, so neither moves much with the Python.

Where the `reduce` time went:

- `listflow.Graph` nodes: each expression's reads, upward-exposed reads, kills and writes
  are computed once per node and kept (`_facts`), not once per graph built over it.
- `refine.each_loop` builds its graph only when a loop is left to try.
- `front.Types`: one type tree per spelling, copied by `query.clone` (no `deepcopy`) only
  for a caller that gets a tree of its own; `Unit.qualifiers` reads the shared one.
- `volatiles.unit_names`: a unit's volatile names are found once per unit.
- `consts`: a function's written and addressed variables are found once, not per
  parameter; call sites are not gathered when no piece takes parameters.
- `extract._extractions`: the variables the rest of a function mentions are the function's
  counts (`stmt.mentions`, kept per statement) less the block's, not a walk of the rest per
  block.
- `reduce_unit` lays out every reduced function of a file in one clang-format run
  (`printer.render_each`), not one run per function.
