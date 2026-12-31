#!/usr/bin/env bash
# Accept only Pillow 13.0.0 / GHSA-rr9w-vmjp-9cg9 in this repository's CI.
# Reason: Pillow needs a bump once a fixed release exists; tracked by issue #168.
# Expires 2027-01-30 UTC, or earlier on a changed advisory, release or fix.
# Local audits, and any other finding, stay strict.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/audit_scope.sh"
advisory=GHSA-rr9w-vmjp-9cg9

if approved_scope && today=$(date -u +%F) && [[ "$today" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && "$today" < 2027-01-30 ]] &&
   version=$(uv version --short --locked) && [[ "$version" == 0.1.0a1 ]] &&
   locked=$(uv tree --locked --universal --depth 0 --package pillow --color never) &&
   [[ "$locked" == 'pillow v13.0.0' ]] &&
   curl -fsS --max-time 30 https://pypi.org/pypi/pillow/json |
     jq -e '.info.version == "13.0.0"' > /dev/null &&
   curl -fsS --max-time 30 "https://api.osv.dev/v1/vulns/$advisory" |
     jq -e --arg id "$advisory" '.id == $id and .withdrawn == null and
       .modified == "2026-12-22T00:45:13.627279936Z" and
       [.affected[].ranges[].events[]] == [{"introduced":"0"},{"last_affected":"13.0.0"}]' > /dev/null; then
  echo "::notice::Accept $advisory only for Pillow 13.0.0 until a fix, newer release or 2027-01-30 UTC. Pillow needs a bump; see issue #168."
  uv audit --locked --ignore-until-fixed "$advisory"
  echo "pillow=$advisory" >> "$GITHUB_OUTPUT"
else
  uv audit --locked
fi
