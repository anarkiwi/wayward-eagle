# Tools

Scripts under `tools/`, run from a checkout; none is installed with the package. Those that
build and run C (`csmith_check.py`, `ioccc_score.py`, `ioccc_triage.py`, `volatile_triage.py`,
`perf.py --csmith`) need the image of `docker/csmith.Dockerfile` ([Csmith check](csmith.md)).

| Tool | Use |
|---|---|
| `csmith_check.py`, `volatile_trace.py`, `volatile_trace.c`, `volatile_triage.py` | the differential check on Csmith programs and its triage ([Csmith check](csmith.md)) |
| `ioccc_score.py`, `ioccc_triage.py` | the score on the IOCCC winners and its triage ([IOCCC score](ioccc.md)) |
| `perf.py` | time and profile `reduce` or `census` over a set of inputs, keeping each result to compare ([Performance](perf.md)) |
| `reduce_one.py IN.c OUT.c NAME...` | reduce only the named functions of a file; with no name, list the functions the rewrites change |
| `cognitive_check.py FILE.c...` | compare `query.cognitive` with clang-tidy's score per function, after a clang-tidy upgrade |
| `census_diff.py OLD.json NEW.json` | the class counts and sites that differ between two `census --json` outputs |
| `goto_patterns.py FILE.c...` | the gotos of C files sorted into patterns, ranked by count |
| `reduce_hook.py DIR`, `reduce_capture.sh OUT CMD...` | pickle the arguments of each `reduce_function` call a program makes |
| `reduce_bench.py CAPDIR...` | replay pickled calls, timing each; `--out DIR` writes each call's C to compare checkouts |
| `join_refusals.py PKL...` | replay pickled calls and give the reason each label the joiner leaves is kept |

## Captured calls

A program that calls `reduce_function` on trees it builds itself (no C file to hand
`reduce_unit`) is measured through its calls. `reduce_hook.py DIR` writes a `sitecustomize.py`
that, on `PYTHONPATH` with `REDUCE_CAPTURE=OUT` set, pickles each call's arguments to
`OUT/<pid>-<k>.pkl` with dill; `reduce_capture.sh OUT CMD...` runs `CMD` that way in Docker
image `IMAGE` with this checkout installed. `reduce_bench.py` and `join_refusals.py` replay
the pickles, in an environment holding the packages whose nodes the calls carry.
