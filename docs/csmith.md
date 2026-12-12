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

CI runs seeds 1 to 500 on every pull request and push, and 2000 fresh seeds weekly;
failing seeds are uploaded as the `csmith-failures` artifact.
