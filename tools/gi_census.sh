#!/bin/sh
# Census of a gi_regen.sh output directory as JSON on stdout: gi_census.sh GI_CHECKOUT DIR
here=$(cd "$(dirname "$0")/.." && pwd)
"$here/out/venv/bin/wayward-eagle" census --json "$2"/*.c -I "$2" -I "$1/c64" 2>/dev/null
