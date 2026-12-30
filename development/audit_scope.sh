#!/usr/bin/env bash
# The maintainer approved one PR for #171 and the first run on its verified squash.
base=9f626823bbe1eeb040b150197686ccbfc992d204
repository=prague-engineering/domain-kernel
branch=feat/104-reader-diagnostic-baseline

approved_scope() {
  [[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_REPOSITORY:-}" == "$repository" &&
     "${BASE_SHA:-}" == "$base" ]] || return 1
  if [[ "$GITHUB_EVENT_NAME" == pull_request ]]; then
    [[ "$GITHUB_BASE_REF" == main && "$GITHUB_HEAD_REF" == "$branch" &&
       "$HEAD_REPOSITORY" == "$repository" && -n "${HEAD_SHA:-}" ]] || return 1
  elif [[ "$GITHUB_EVENT_NAME" != push || "$GITHUB_REF" != refs/heads/main ||
          "$GITHUB_RUN_ATTEMPT" != 1 ]]; then
    return 1
  fi
  [[ "$(git rev-parse HEAD:benchmarks)" == e9b5f4e52718d8692b0b11c9ba8e5976ba922159 ]] || return 1
  shasum -a 256 -c <<'HASHES' || return 1
ba76b0d0df90189a80f69950b4677502c8720c8afe96658c569eaabb14353e3e  pyproject.toml
c96a44ac0fd677d17a0cf6a1fd69975ef7f106e16fad0b1b4e7366ccab9a6d4d  uv.lock
HASHES

  # Freeze precedes PR creation. Require exactly one match across open AND closed PRs.
  gh api --method GET "repos/$repository/pulls" -f state=all -f base=main \
    -f "head=prague-engineering:$branch" -F per_page=2 |
    jq -se --arg ref "$GITHUB_REF" --arg head "${HEAD_SHA:-}" --arg sha "$GITHUB_SHA" \
      --arg branch "$branch" --arg repo "$repository" '
      length == 1 and (.[0] | type == "array" and length == 1 and (.[0] |
        .user.login == "matejpalenik" and .base.ref == "main" and
        .head.ref == $branch and .head.repo.full_name == $repo and
        (.body | split("\n") | map(rtrimstr("\r")) | index("Closes #171") != null) and
        (if $ref == "refs/heads/main" then
           .state == "closed" and .merged_at != null and .merge_commit_sha == $sha
         else
           .state == "open" and .head.sha == $head and $ref == "refs/pull/\(.number)/merge"
         end)))
    ' > /dev/null
}
