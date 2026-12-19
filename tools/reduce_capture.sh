#!/bin/sh
# reduce_capture.sh OUT CMD...: run CMD in Docker, each reduce_function call pickled (docs/tools.md).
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
