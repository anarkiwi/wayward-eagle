#!/bin/sh
# Run CMD in docker image IMAGE (/scratch mounted, working directory DIR, default the current one)
# with this checkout of wayward-eagle (WE=DIR another) installed, pickling each reduce_function
# call's arguments to OUT/<pid>-<k>.pkl for tools/reduce_bench.sh: reduce_capture.sh OUT CMD...
set -e
OUT=$(realpath -m "$1"); shift
WE=${WE:-$(cd "$(dirname "$0")/.." && pwd)}
mkdir -p "$OUT"
docker run --rm -v /scratch:/scratch -v "$WE":/we:ro -e HOME=/tmp -e OWNER="$(id -u):$(id -g)" \
  -e REDUCE_CAPTURE="$OUT" -w "${DIR:-$PWD}" "${IMAGE:-gi-deps-main:latest}" bash -c '
  mkdir -p /tmp/we /tmp/hook
  (cd /we && tar --exclude=./out --exclude=./.claude -cf - . | tar -xf - -C /tmp/we)
  pip install -q --no-deps /tmp/we >/dev/null 2>&1
  python3 /tmp/we/tools/reduce_hook.py /tmp/hook
  PYTHONPATH=/tmp/hook "$@"; s=$?; chown -R "$OWNER" "$REDUCE_CAPTURE"; exit $s' sh "$@"
