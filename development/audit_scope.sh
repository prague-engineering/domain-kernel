#!/usr/bin/env bash
# Repository-wide CI may apply the named advisory exceptions below.
# Local audits stay strict. Identity, version and expiry checks remain in the callers.
repository=prague-engineering/domain-kernel

approved_scope() {
  [[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_REPOSITORY:-}" == "$repository" ]]
}
