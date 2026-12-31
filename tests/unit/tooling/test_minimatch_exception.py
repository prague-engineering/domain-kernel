"""Check both the temporary docs audit disposition and the strict fallback offline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from tests.support.repository_root import REPOSITORY_ROOT

if TYPE_CHECKING:
    from pathlib import Path

_ADVISORY = "GHSA-p9q2-3w37-w9wr"
_REPO = "prague-engineering/domain-kernel"
_BRANCH = "feat/85-discovery-execution-limits"
_SHA = "c" * 40

_FIXTURES = r"""
git() { echo "$TREE"; }
gh() { echo "$PULLS"; }
date() { echo "$NOW"; }
shasum() { cat >/dev/null; return "$CHANGED"; }
curl() {
  case "$*" in
    *registry.npmjs.org/minimatch*) echo "$NPM" ;;
    *api.osv.dev/v1/vulns/GHSA-p9q2-3w37-w9wr*) echo "$OSV" ;;
    *) return 1 ;;
  esac
}
pnpm() {
  [[ "$*" == "--silent run audit:docs --json" ]] || exit 2
  echo "$REPORT"
  return "$STATUS"
}
"""


def _audit(case: str) -> str:
    paths = [f"apps__docs>eslint>plugin-{i}>minimatch" for i in range(65)]
    if case == "other-path":
        paths[0] = "other>minimatch"
    finding = {
        "version": "11.0.10" if case == "wrong-version" else "11.0.22",
        "dev": case != "runtime",
        "optional": False,
        "bundled": False,
        "paths": paths,
    }
    entry = {
        "id": 1255162,
        "github_advisory_id": "GHSA-other" if case == "other-advisory" else _ADVISORY,
        "module_name": "minimatch",
        "severity": "moderate",
        "vulnerable_versions": ">=11.0.0 <11.0.25",
        "patched_versions": ">=11.0.25",
        "findings": [finding],
    }
    advisories = {"1255162": entry}
    if case == "other-finding":
        advisories["2"] = entry
    counts = {
        "info": 0,
        "low": 0,
        "moderate": 1,
        "high": int(case == "other-severity"),
        "critical": 0,
    }
    if case == "malformed":
        return "missing report"
    if case == "clean":
        advisories.clear()
        counts["moderate"] = 0
    return json.dumps({"advisories": advisories, "metadata": {"vulnerabilities": counts}})


@pytest.mark.parametrize(
    "case",
    [
        "pr",
        "merge",
        "other-pr",
        "previous-pr",
        "second-pr",
        "no-pr",
        "wrong-head",
        "wrong-tree",
        "previous-tree",
        "wrong-issue",
        "wrong-owner",
        "other-branch",
        "fork",
        "other-base",
        "other-repository",
        "other-target",
        "other-merge",
        "unconfirmed",
        "rerun",
        "local",
        "schedule",
        "manual",
        "tag",
        "expired",
        "missing-time",
        "changed-inputs",
        "new-release",
        "cooldown",
        "revised",
        "withdrawn",
        "unavailable",
        "wrong-version",
        "runtime",
        "other-path",
        "other-finding",
        "other-severity",
        "other-advisory",
        "audit-error",
        "malformed",
        "clean",
    ],
)
def test_minimatch_disposition(tmp_path: Path, case: str) -> None:
    bash = shutil.which("bash")
    if not bash or not shutil.which("jq"):
        pytest.skip("The GitHub runner uses bash and jq")
    push = case in {"merge", "other-merge", "rerun", "unconfirmed", "tag"}
    pull = {
        "number": 172 if case == "previous-pr" else 173,
        "user": {"login": "another" if case == "wrong-owner" else "matejpalenik"},
        "state": "closed" if push else "open",
        "body": "Refs #85" if case == "wrong-issue" else "Closes #85\r\nRefs #84",
        "merged_at": "today" if push and case != "other-merge" else None,
        "merge_commit_sha": "d" * 40 if case == "unconfirmed" else _SHA,
        "base": {"ref": "main"},
        "head": {"ref": _BRANCH, "repo": {"full_name": _REPO}, "sha": _SHA},
    }
    npm = {
        "dist-tags": {"latest": "11.0.32" if case == "new-release" else "11.0.31"},
        "time": {
            "11.0.25": "2026-12-25T21:29:13.651Z" if case != "cooldown" else "2026-12-01T00:00:00Z"
        },
    }
    osv = {
        "id": _ADVISORY,
        "modified": "changed" if case == "revised" else "2026-12-30T00:45:46.662424028Z",
        "withdrawn": "today" if case == "withdrawn" else None,
        "affected": [
            {
                "package": {"name": "minimatch", "ecosystem": "npm", "purl": "pkg:npm/minimatch"},
                "ranges": [
                    {"type": "SEMVER", "events": [{"introduced": "11.0.0"}, {"fixed": "11.0.25"}]}
                ],
            }
        ],
    }
    env = {
        "PATH": os.environ["PATH"],
        "GITHUB_ACTIONS": "false" if case == "local" else "true",
        "GITHUB_REPOSITORY": "other/repo" if case == "other-repository" else _REPO,
        "GITHUB_EVENT_NAME": "push" if push else "pull_request",
        "GITHUB_REF": "refs/heads/main" if push else "refs/pull/173/merge",
        "GITHUB_BASE_REF": "other" if case == "other-target" else "main",
        "GITHUB_HEAD_REF": "other" if case == "other-branch" else _BRANCH,
        "GITHUB_RUN_ATTEMPT": "2" if case == "rerun" else "1",
        "GITHUB_SHA": _SHA,
        "HEAD_REPOSITORY": "other/repo" if case == "fork" else _REPO,
        "BASE_SHA": "8e1410a98868a88e6ba4a32cf1ffa3b7b3fe9807"
        if case == "other-base"
        else "7937ee335d153ce79ab7dc7a066d6d1d1f0f22e3",
        "NOW": {"expired": "1798838953", "missing-time": ""}.get(case, "1798838952"),
        "HEAD_SHA": "a" * 40 if case == "wrong-head" else _SHA,
        "TREE": "a" * 40 if case == "wrong-tree" else "b09224fbde88ca7b066c135d33ed923a39cc65ab",
        "PULLS": json.dumps([pull] * {"no-pr": 0, "second-pr": 2}.get(case, 1)),
        "OSV": "" if case == "unavailable" else json.dumps(osv),
        "NPM": json.dumps(npm),
        "CHANGED": "1" if case == "changed-inputs" else "0",
        "REPORT": _audit(case),
        "STATUS": {"clean": "0", "audit-error": "2"}.get(case, "1"),
    }
    if case == "previous-tree":
        env["TREE"] = "d93fc48f43919057d20984c05d6980afcaf29dc8"
    if case in {"other-pr", "tag"}:
        env["GITHUB_REF"] = "refs/pull/165/merge" if case == "other-pr" else "refs/tags/v0.1.0a1"
    if case in {"schedule", "manual"}:
        env["GITHUB_EVENT_NAME"] = "schedule" if case == "schedule" else "workflow_dispatch"
    script = REPOSITORY_ROOT / "development/audit_docs.sh"
    result = subprocess.run(  # noqa: S603 - fixed audit script and offline command fixtures
        [bash, "-c", _FIXTURES + 'source "$1"', "audit", str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    granted = case in {"pr", "merge"}
    assert result.returncode == (0 if granted else int(env["STATUS"])), result.stderr
    assert env["REPORT"] in result.stdout
    assert ("::notice::Issue #85" in result.stdout) == granted
