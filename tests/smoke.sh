#!/bin/sh
# End-to-end check: replays the example walkthrough (running its 4 checkpoints) and rebuilds the page
# in a temp copy, then runs the unit tests. Usage: sh tests/smoke.sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -r "$here/examples/tasks-app" "$tmp/"
python3 "$here/scripts/replay.py" "$tmp/tasks-app/walkthrough/src" --run --yes
python3 "$here/scripts/build.py" "$tmp/tasks-app/walkthrough/src"
# (the page is not compared with the committed one: checkpoint output holds timestamps and test timings)
(cd "$here" && python3 -m unittest discover -s tests)
echo "smoke OK"
