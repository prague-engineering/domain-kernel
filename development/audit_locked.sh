#!/usr/bin/env bash
# The maintainer's temporary exception covers PR #153 and its first confirmed merge run.
# Local audits, tags, schedules, dispatches and all other changes stay strict.
set -euo pipefail

base=b9d5215a29f05ee015d11407ce86e166e3d616b7
repository=prague-engineering/domain-kernel
branch=dependabot/npm_and_yarn/npm-versions-c593ab9a2d
advisory=GHSA-rr9w-vmjp-9cg9

approved_scope() {
  [[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_REPOSITORY:-}" == "$repository" &&
     "${BASE_SHA:-}" == "$base" ]] || return 1
  if [[ "$GITHUB_EVENT_NAME" == pull_request ]]; then
    [[ "$GITHUB_REF" == refs/pull/153/merge && "$GITHUB_BASE_REF" == main &&
       "$GITHUB_HEAD_REF" == "$branch" && "$HEAD_REPOSITORY" == "$repository" ]]
  elif [[ "$GITHUB_EVENT_NAME" == push && "$GITHUB_REF" == refs/heads/main &&
          "$GITHUB_RUN_ATTEMPT" == 1 ]]; then
    gh api "repos/$repository/commits/$GITHUB_SHA/pulls" |
      jq -e --arg sha "$GITHUB_SHA" --arg branch "$branch" --arg repo "$repository" '
        any(.[]; .number == 153 and .merged_at != null and .base.ref == "main" and .merge_commit_sha == $sha
            and .head.ref == $branch and .head.repo.full_name == $repo)
      ' > /dev/null
  else
    return 1
  fi
}

if approved_scope && today=$(date -u +%F) && [[ "$today" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && "$today" < 2027-01-07 ]] &&
   version=$(uv version --short --locked) && [[ "$version" == 0.1.0a1 ]] &&
   locked=$(uv tree --locked --universal --depth 0 --package pillow --color never) &&
   [[ "$locked" == 'pillow v13.0.0' ]] &&
   curl -fsS --max-time 30 https://pypi.org/pypi/pillow/json |
     jq -e '.info.version == "13.0.0"' > /dev/null &&
   curl -fsS --max-time 30 "https://api.osv.dev/v1/vulns/$advisory" |
     jq -e --arg id "$advisory" '.id == $id and .withdrawn == null and
       .modified == "2026-12-22T00:45:13.627279936Z" and
       [.affected[].ranges[].events[]] == [{"introduced":"0"},{"last_affected":"13.0.0"}]' > /dev/null; then
  echo "::notice::PR #153 accepts $advisory only for Pillow 13.0.0 until a fix, newer release or 2027-01-07 UTC."
  uv audit --locked --ignore-until-fixed "$advisory"
  echo "pillow=$advisory" >> "$GITHUB_OUTPUT"
else
  uv audit --locked
fi
