#!/usr/bin/env bash
# Exercise the exact checked-in action lock without writing to it.
set -euo pipefail

if (( $# == 0 )); then set -- gh actions-lock; fi
root=$PWD
scratch=$(mktemp -d)
mkdir -p "$scratch/.github"
cp -R .github/workflows "$scratch/.github/"
cd "$scratch"

verify() { "$@" --verify-local --no-narrow; }
verify "$@"

# A tag replacing a SHA must fail even when the action is otherwise known.
sed -E 's#actions/checkout@[a-f0-9]{40}#actions/checkout@v7#g' \
  "$root/.github/workflows/ci.yml" > .github/workflows/ci.yml
if verify "$@" > unpinned.log 2>&1; then exit 1; fi
grep -F 'Ref changed actions/checkout@v7' unpinned.log
cp "$root/.github/workflows/ci.yml" .github/workflows/ci.yml
verify "$@"

# Replace a pinned action with another existing pin, leaving a stale entry.
checkout=$(grep -Eo 'actions/checkout@[0-9a-f]{40}' .github/workflows/ci.yml | sed -n '1p')
sed -E "s#actions/download-artifact@[0-9a-f]{40}#$checkout#g" \
  "$root/.github/workflows/ci.yml" > .github/workflows/ci.yml
if verify "$@" > stale.log 2>&1; then exit 1; fi
grep -F 'Unused lockfile entry actions/download-artifact@' stale.log
cp "$root/.github/workflows/ci.yml" .github/workflows/ci.yml
verify "$@"
