#!/usr/bin/env bash
# Only the #84 implementation PR and its first confirmed merge into the reviewed base.
base=8428a58f2ea85988798d412645ae9f08fd40432f
repository=prague-engineering/domain-kernel
branch=feat/84-discovery-request-history

approved_scope() {
  [[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_REPOSITORY:-}" == "$repository" &&
     "${BASE_SHA:-}" == "$base" ]] || return 1
  if [[ "$GITHUB_EVENT_NAME" == pull_request ]]; then
    [[ "$GITHUB_REF" == refs/pull/166/merge && "$GITHUB_BASE_REF" == main &&
       "$GITHUB_HEAD_REF" == "$branch" && "$HEAD_REPOSITORY" == "$repository" ]]
  elif [[ "$GITHUB_EVENT_NAME" == push && "$GITHUB_REF" == refs/heads/main &&
          "$GITHUB_RUN_ATTEMPT" == 1 ]]; then
    gh api "repos/$repository/commits/$GITHUB_SHA/pulls" |
      jq -e --arg sha "$GITHUB_SHA" --arg branch "$branch" --arg repo "$repository" '
        any(.[]; .number == 166 and .merged_at != null and .base.ref == "main" and .merge_commit_sha == $sha
            and .head.ref == $branch and .head.repo.full_name == $repo)
      ' > /dev/null
  else
    return 1
  fi
}
