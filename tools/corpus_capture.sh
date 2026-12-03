#!/bin/sh
# Pickle every reduce_function call of corpus tunes' lifts (tools/reduce_hook.py) with this
# checkout: corpus_capture.sh GI_TREE CORPUS_TSV OUT N...  (N: corpus.tsv line numbers);
# each tune's calls in OUT/<N>/cap, its lift in OUT/<N>/lift.
here=$(cd "$(dirname "$0")/.." && pwd)
gi=$1; tsv=$2; out=$(mkdir -p "$3" && cd "$3" && pwd); shift 3
py=${PY:-$here/out/venv/bin/python}
"$py" "$here/tools/reduce_hook.py" "$out/hook"
for n in "$@"; do
  sid=$(sed -n "${n}p" "$tsv" | cut -f1)
  mkdir -p "$out/$n/cap"
  (cd "$gi" && REDUCE_CAPTURE="$out/$n/cap" PYTHONPATH="$out/hook:tools" OMP_NUM_THREADS=2 \
    timeout 1500 "$py" tools/liftcheck.py "$sid" "$out/$n/lift" \
    --hvsc /scratch/datasets/hvsc/C64Music > "$out/$n/log" 2>&1)
  echo "$n $(ls "$out/$n/cap" | wc -l) calls"
done
