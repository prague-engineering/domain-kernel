#!/usr/bin/env bash
# Run inside the locked SDK environment. Each database test owns a fresh file or schema.
set -euo pipefail

report=${1:?Supply a fresh SDK report directory}
mkdir "$report"

run_suite() {
  local name=$1
  shift
  local work="$report/$name"
  mkdir "$work"
  COVERAGE_FILE="$work/.coverage" python -m pytest -m "not notebook" \
    --cov --cov-report= --durations=10 --junitxml="$report/$name.xml" \
    --basetemp="$work/tmp" -o "cache_dir=$work/cache" "$@"
}

# Keep new test directories in the default selection. Derive exclusions from the
# same paths so the other two workers cannot leave gaps or run a case twice.
discovery=(tests/integration/discovery)
workspaces=(tests/integration/sdk tests/integration/review)
run_suite discovery "${discovery[@]}" > "$report/discovery.log" 2>&1 &
discovery_pid=$!
run_suite workspaces "${workspaces[@]}" > "$report/workspaces.log" 2>&1 &
workspaces_pid=$!
status=0
run_suite remaining "${discovery[@]/#/--ignore=}" "${workspaces[@]/#/--ignore=}" || status=1
wait "$discovery_pid" || status=1
cat "$report/discovery.log"
wait "$workspaces_pid" || status=1
cat "$report/workspaces.log"
if (( status )); then exit 1; fi

export COVERAGE_FILE="$report/.coverage"
python -m coverage combine "$report"/{discovery,workspaces,remaining}/.coverage
python -m coverage report --show-missing
python -m coverage json -o "$report/coverage.json"
