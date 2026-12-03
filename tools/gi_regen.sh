#!/bin/sh
# Regenerate a gravity-inversion checkout's readability C with this checkout's wayward-eagle:
# gi_regen.sh GI_CHECKOUT OUT_DIR [TARGET...]  (python from $PY, default out/venv/bin/python)
set -e
here=$(cd "$(dirname "$0")/.." && pwd)
gi=$(cd "$1" && pwd); out=$(mkdir -p "$2" && cd "$2" && pwd); shift 2
py=${PY:-$here/out/venv/bin/python}
cd "$gi"
OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 PYTHONPATH=tools \
  "$py" tools/readability.py --out "$out" "$@" 2>&1 | grep -v -e pymp -e rmtree -e Traceback -e '^  ' -e '^OSError' || true
