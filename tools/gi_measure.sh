#!/bin/sh
# Measure a gravity-inversion checkout (GI_DIR, a worktree under /scratch) with this checkout of
# wayward-eagle first on PYTHONPATH (WE=DIR another; WE=- the image's own), in its deps image
# (IMAGE): each tune built from clean and checked (make check), its PRG bytes, tools/liftcheck.py
# (gotos, cognitive complexity, orbit, overruns), then make readability and make prg against
# AGAINST (default origin/main). Logs, JSON and the readability C go to OUT (tools/gi_table.py
# tabulates runs, tools/gi_keys.py compares their ratchet keys):
# gi_measure.sh GI_DIR OUT [TUNE...]
set -e
GI=$(realpath "$1"); OUT=$(realpath -m "$2"); shift 2
WE=${WE:-$(cd "$(dirname "$0")/.." && pwd)}
GITDIR=$(sed -n 's/^gitdir: //p' "$GI/.git" 2>/dev/null | sed 's,/worktrees/.*,,')
mkdir -p "$OUT"
docker run --rm --init -u "$(id -u):$(id -g)" -e HOME=/tmp -e OMP_NUM_THREADS=2 \
  -e MKL_NUM_THREADS=2 -e OPENBLAS_NUM_THREADS=2 -e AGAINST="${AGAINST:-origin/main}" \
  -e WEPATH="$([ "$WE" = - ] || echo "$WE")" -e OUT="$OUT" \
  -v "$GI":"$GI" -v "$OUT":"$OUT" ${GITDIR:+-v "$GITDIR":"$GITDIR":ro} \
  $([ "$WE" = - ] || echo "-v $WE:$WE:ro") \
  -w "$GI" "${IMAGE:-gi-we-deps:latest}" bash -c '
  set -e
  export PYTHONPATH=$WEPATH
  python3 -c "import wayward_eagle; print(\"wayward-eagle from\", wayward_eagle.__file__)" | tee "$OUT/we.txt"
  tunes=${*:-$(ls tunes)}
  for t in $tunes; do
    echo "$t"
  done | xargs -P 8 -I{} sh -c "make -s -C tunes/{} clean >/dev/null 2>&1; make -C tunes/{} check > \"$OUT/{}.check.log\" 2>&1 && echo {}: check OK || echo {}: check FAILED"
  python3 tools/prgsize.py > "$OUT/prg.json" || true
  for t in $tunes; do
    psid=$(make -s -C tunes/$t --eval "show-psid: ; @echo \$(abspath \$(PSID))" show-psid)
    case "$(make -s -C tunes/$t --eval "show-args: ; @echo \$(CHECK_ARGS)" show-args)" in
      *--hvsc*--times\ 2*) end="--hvsc fixtures --times 2" ;;
      *--hvsc*) end="--hvsc fixtures" ;;
      *) end="--frames 3000" ;;
    esac
    echo "$t $psid $end"
  done | xargs -P 5 -L 1 sh -c "PYTHONPATH=tools\${PYTHONPATH:+:\$PYTHONPATH} python3 tools/liftcheck.py \$1 \"$OUT/lift/\$0\" \$2 \$3 \$4 \$5 --json \"$OUT/\$0.liftcheck.json\" > \"$OUT/\$0.liftcheck.log\" 2>&1 && echo \$0: liftcheck OK || echo \$0: liftcheck FAILED"
  make readability AGAINST=$AGAINST > "$OUT/readability.log" 2>&1 && echo readability OK || echo readability FAILED
  mkdir -p "$OUT/readability" && cp out/readability/*.[ch] "$OUT/readability/"
  make prg AGAINST=$AGAINST > "$OUT/prg.log" 2>&1 && echo prg OK || echo prg FAILED
  ' sh "$@" | tee "$OUT/status.txt"
