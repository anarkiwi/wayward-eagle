#!/bin/sh
# Capture the reduce_function calls of corpus tunes (tools/reduce_capture.sh), JOBS at a time:
# reduce_capture_corpus.sh GI CORPUS_TSV OUT N... lifts each tune N (a line of CORPUS_TSV) with
# GI's tools/liftcheck.py in IMAGE, its calls pickled to OUT/N/cap, its lift in OUT/N/lift and
# its log in OUT/N.log; prints "N status" per tune under a tqdm bar.
set -e
G=$(realpath "$1"); TSV=$(realpath "$2"); OUT=$(realpath -m "$3"); shift 3
HERE=$(cd "$(dirname "$0")" && pwd)
HVSC=${HVSC:-/scratch/datasets/hvsc/C64Music}
mkdir -p "$OUT"
export G TSV OUT HERE HVSC IMAGE="${IMAGE:-gi-quality-deps-r2}"
printf '%s\n' "$@" | xargs -P "${JOBS:-12}" -I{} sh -c '
  t={}; sid=$(sed -n "$(expr "$t" + 0)p" "$TSV" | cut -f1)
  DIR=$G sh "$HERE/reduce_capture.sh" "$OUT/$t/cap" env PYTHONPATH=/tmp/hook:$G/tools \
    python3 tools/liftcheck.py "$sid" "$OUT/$t/lift" --hvsc "$HVSC" > "$OUT/$t.log" 2>&1
  echo "$t $?"' | tqdm --total $# --unit tune > "$OUT/status.txt"
