#!/usr/bin/env bash
# The maintainer approved PR #175 and the first run on its verified squash.
base=8e1410a98868a88e6ba4a32cf1ffa3b7b3fe9807
repository=prague-engineering/domain-kernel
branch=docs/verification-cleanup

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
  [[ "$(git rev-parse HEAD:benchmarks)" == d93fc48f43919057d20984c05d6980afcaf29dc8 ]] || return 1
  shasum -a 256 -c <<'HASHES' || return 1
ba76b0d0df90189a80f69950b4677502c8720c8afe96658c569eaabb14353e3e  pyproject.toml
c96a44ac0fd677d17a0cf6a1fd69975ef7f106e16fad0b1b4e7366ccab9a6d4d  uv.lock
52fc9e3cd01e613822e01a4d12229b9f5a6fa57d865af830a36986255d2d383c  AGENTS.md
9732ece91d2955fa7965e00e791a016eff40fa3e544e964e757e11f7845926ff  .agents/skills/domain-kernel-maintainer-docs/SKILL.md
ab2237839bdee1dd08a60d600ebc94f44468543ac02d14f4f1b7b7b6eb0672b9  .agents/skills/domain-kernel-testing/SKILL.md
03f8d3d1b242b6bba340252b53eadcc39f1a818c323b78a7bd429df87c408ebe  .agents/skills/domain-kernel-testing/references/cleanup.md
HASHES

  # Require the same unique PR across open and closed matches.
  gh api --method GET "repos/$repository/pulls" -f state=all -f base=main \
    -f "head=prague-engineering:$branch" -F per_page=2 |
    jq -se --arg ref "$GITHUB_REF" --arg head "${HEAD_SHA:-}" --arg sha "$GITHUB_SHA" \
      --arg branch "$branch" --arg repo "$repository" '
      length == 1 and (.[0] | type == "array" and length == 1 and (.[0] |
        .number == 175 and .user.login == "matejpalenik" and .base.ref == "main" and
        .head.ref == $branch and .head.repo.full_name == $repo and
        (.body | split("\n") | map(rtrimstr("\r")) | index("## Audit scope for PR #175") != null) and
        (if $ref == "refs/heads/main" then
           .state == "closed" and .merged_at != null and .merge_commit_sha == $sha
         else
           .state == "open" and .head.sha == $head and $ref == "refs/pull/\(.number)/merge"
         end)))
    ' > /dev/null
}
