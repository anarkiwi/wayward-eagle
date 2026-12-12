# Csmith differential check

`tools/csmith_check.py` checks that reduction keeps what C does, on programs unlike
deity-informant's: [Csmith](https://github.com/csmith-project/csmith) generates random C
free of undefined behaviour that prints a checksum of its globals. For each seed the
original and its `wayward-eagle reduce` output are built with gcc and run; the checksums
must match. A seed whose original does not build or finish within `--timeout` is skipped.

```sh
docker build -f docker/csmith.Dockerfile -t wayward-eagle-csmith .
mkdir -p out/csmith
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD/out:/src/out" wayward-eagle-csmith \
  python3 tools/csmith_check.py --seeds 1:501 -j 8
```

`--seeds` picks seeds, comma-separated seeds and `A:B` ranges (`1:501,1271`), `--csmith-args` replaces the default
Csmith options (`--max-funcs 6 --max-block-depth 4`; `""` for Csmith's own defaults).
Outcomes are `same`, `differs`, `reduce-error`, `reduce-timeout`, `reduced-no-build` and
`skipped`; each failing seed's `orig.c`, `reduced.c` and `outcome.txt` stay in
`OUT/<seed>/`, and the exit status is 1 if any seed fails.

## Volatile accesses

Values alone do not show a dropped or added volatile access, which C counts as observable
behaviour. With `--volatile`, a seeded share (`--volatile-rate`, default 0.3) of each
program's scalar locals whose address is never taken is made `volatile` (Csmith makes few
volatile locals of its own; adding `volatile` never changes what a program computes). Both
programs are then built with clang at `-O0` to textual LLVM IR, where each volatile access is
one `load volatile`, `store volatile` or volatile `llvm.mem*` call in the order the abstract
machine makes them. `tools/volatile_trace.py` rewrites each into a call that logs its kind,
type and value through the runtime `tools/volatile_trace.c` (pointer values and addresses are
not logged), which writes the number of accesses, their hash and the first 256 to the file
`$VOLATILE_TRACE` at exit. A seed is `volatile-differs` when checksums match but traces do not;
a seed with no local made volatile is skipped. `tools/volatile_triage.py OUT/<seed>...` (in the same
image) reduces each function of a failing seed alone and names those whose reduction changes
the trace.

CI runs seeds 1 to 500 on every pull request and push, and 2000 fresh seeds weekly, both
without and with `--volatile`;
failing seeds are uploaded as the `csmith-failures` artifact.
