#!/bin/sh
# End-to-end check: replays the example walkthrough (running its 4 checkpoints) and rebuilds the page
# in a temp copy, then runs the unit tests. Usage: sh tests/smoke.sh
set -eu
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
  || { echo "smoke.sh needs Python 3.10+ (the example app does; the skill's scripts need 3.8+)"; exit 2; }
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -r "$here/examples/tasks-app" "$tmp/"
src="$tmp/tasks-app/walkthrough/src"
python3 "$here/scripts/replay.py" "$src" --list-checkpoints
code=$(python3 "$here/scripts/replay.py" "$src" --list-checkpoints | sed -n 's/^approval code: //p')
python3 "$here/scripts/replay.py" "$src" --run --approve "$code"
python3 "$here/scripts/build.py" "$src"
# (the page is not compared with the committed one: checkpoint output holds timestamps and test timings)
(cd "$here" && python3 -m unittest discover -s tests)
echo "smoke OK"
