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
_EXTRA = "GHSA-69rp-mmxg-f33g"
_GLOB = "@isaacs/nonrecursive-glob-match"
_REPO = "prague-engineering/domain-kernel"
_BRANCH = "feat/85-discovery-execution-limits"
_SHA = "c" * 40

_FIXTURES = r"""
git() { echo "$TREE"; }
gh() { echo "$PULLS"; }
date() { echo "$NOW"; }
shasum() {
  if [[ "$*" == "-a 256" ]]; then command shasum "$@"; return; fi
  cat >/dev/null
  return "$CHANGED"
}
curl() {
  case "$*" in
    *registry.npmjs.org/minimatch*) echo "$NPM" ;;
    *registry.npmjs.org/@isaacs%2fnonrecursive-glob-match*) echo "$GLOB_NPM" ;;
    *api.osv.dev/v1/vulns/GHSA-p9q2-3w37-w9wr*) echo "$OSV" ;;
    *api.osv.dev/v1/vulns/GHSA-69rp-mmxg-f33g*) echo "$EXTRA_OSV" ;;
    *) return 1 ;;
  esac
}
pnpm() {
  [[ "$*" == "--silent run audit:docs --json" ]] || exit 2
  printf '%s\n' "$REPORT"
  return "$STATUS"
}
"""


def _audit_paths(case: str, *, path_case: str) -> list[str]:
    fixture = REPOSITORY_ROOT / "tests/unit/tooling/fixtures/minimatch_paths.txt"
    paths = fixture.read_text().splitlines()
    if path_case == "reordered":
        paths.reverse()
    if path_case == "substituted":
        paths[paths.index("apps__docs>eslint>minimatch")] = "apps__docs>eslint>different>minimatch"
    if case == "other-path":
        paths[0] = "other>minimatch"
    if case == "extra-replaced-path":
        paths[0] = "apps__docs>eslint>different>minimatch"
    return paths


def _audit(case: str, *, path_case: str) -> str:
    paths = _audit_paths(case, path_case=path_case)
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
    if case.startswith("extra-"):
        glob_paths = [f"{path}>{_GLOB}" for path in reversed(paths)]
        if case == "extra-unpaired":
            glob_paths[1] = glob_paths[0]
        advisories["1255222"] = {
            **entry,
            "id": 1255222,
            "module_name": _GLOB,
            "github_advisory_id": _EXTRA,
            "vulnerable_versions": ">=1.0.1 <=1.1.10",
            "patched_versions": ">=1.1.11",
            "findings": [
                {
                    **finding,
                    "version": "1.1.9" if case == "extra-glob-version" else "1.1.10",
                    "paths": glob_paths,
                    "dev": case != "extra-runtime",
                }
            ],
        }
        advisories["1255223"] = {
            **entry,
            "id": 1255223,
            "github_advisory_id": "GHSA-other" if case == "extra-id" else _EXTRA,
            "vulnerable_versions": ">=11.0.0 <=11.0.22",
            "patched_versions": ">=11.0.23",
            "findings": [
                {
                    **finding,
                    "version": "11.0.21" if case == "extra-version" else "11.0.22",
                    "paths": paths[1:] if case == "extra-missing-path" else paths[::-1],
                }
            ],
        }
        if case == "extra-partial":
            del advisories["1255222"]
        if case == "extra-fourth":
            advisories["1255224"] = entry
    if case == "other-finding":
        advisories["2"] = entry
    counts = {
        "info": 0,
        "low": 0,
        "moderate": 3 if case.startswith("extra-") and case != "extra-count" else 1,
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
        "extra-pr",
        "extra-merge",
        "extra-rerun",
        "extra-expired",
        "extra-stale-head",
        "extra-wrong-base",
        "extra-changed-inputs",
        "extra-glob-version",
        "extra-version",
        "extra-id",
        "extra-partial",
        "extra-fourth",
        "extra-count",
        "extra-runtime",
        "extra-unpaired",
        "extra-missing-path",
        "extra-replaced-path",
        "extra-revised",
        "extra-withdrawn",
        "extra-no-osv",
        "extra-glob-release",
        "extra-glob-cooldown",
        "extra-cooldown",
        "extra-old-revised",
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
    granted = case not in {
        "extra-expired",
        "extra-changed-inputs",
        "extra-glob-version",
        "extra-version",
        "extra-id",
        "extra-partial",
        "extra-fourth",
        "extra-count",
        "extra-runtime",
        "extra-unpaired",
        "extra-missing-path",
        "extra-replaced-path",
        "extra-revised",
        "extra-withdrawn",
        "extra-no-osv",
        "extra-glob-release",
        "extra-glob-cooldown",
        "extra-cooldown",
        "extra-old-revised",
        "other-repository",
        "local",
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
    }
    _check_disposition(tmp_path=tmp_path, case=case, granted=granted)


@pytest.mark.parametrize("event", ["pr", "merge"])
@pytest.mark.parametrize(
    "now",
    [pytest.param("1801267199", id="before"), pytest.param("1801267200", id="after")],
)
@pytest.mark.parametrize("path_case", ["unchanged", "reordered", "substituted"])
def test_original_paths(tmp_path: Path, event: str, now: str, path_case: str) -> None:
    """Keep the original path set exact on both sides of the additional decision's expiry."""
    _check_disposition(
        tmp_path=tmp_path,
        case=event,
        granted=path_case != "substituted" and now < "1801267200",
        now=now,
        path_case=path_case,
    )


def _check_disposition(
    *,
    tmp_path: Path,
    case: str,
    granted: bool,
    now: str | None = None,
    path_case: str = "unchanged",
) -> None:
    bash = shutil.which("bash")
    if not bash or not shutil.which("jq"):
        pytest.skip("The GitHub runner uses bash and jq")
    push = case in {
        "merge",
        "other-merge",
        "rerun",
        "unconfirmed",
        "tag",
        "extra-merge",
        "extra-rerun",
    }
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
            "11.0.23": "" if case == "extra-cooldown" else "2026-12-25T00:35:59.577Z",
            "11.0.25": "2026-12-25T21:29:13.651Z" if case != "cooldown" else "2026-12-01T00:00:00Z",
        },
    }
    glob_npm = {
        "dist-tags": {"latest": "1.1.15" if case == "extra-glob-release" else "1.1.14"},
        "time": {"1.1.11": "" if case == "extra-glob-cooldown" else "2026-12-25T00:32:55.374Z"},
    }
    extra_osv = {
        "id": _EXTRA,
        "modified": "changed" if case == "extra-revised" else "2026-12-31T00:45:47.190020467Z",
        "withdrawn": "today" if case == "extra-withdrawn" else None,
        "affected": [
            {
                "package": {"name": name, "ecosystem": "npm"},
                "ranges": [{"type": "SEMVER", "events": [{"introduced": start}, {"fixed": end}]}],
            }
            for name, start, end in (("minimatch", "11.0.0", "11.0.23"), (_GLOB, "1.0.1", "1.1.11"))
        ],
    }
    osv = {
        "id": _ADVISORY,
        "modified": "changed"
        if case in {"revised", "extra-old-revised"}
        else "2026-12-30T00:45:46.662424028Z",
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
        "GITHUB_RUN_ATTEMPT": "2" if case in {"rerun", "extra-rerun"} else "1",
        "GITHUB_SHA": _SHA,
        "HEAD_REPOSITORY": "other/repo" if case == "fork" else _REPO,
        "BASE_SHA": "8e1410a98868a88e6ba4a32cf1ffa3b7b3fe9807"
        if case in {"other-base", "extra-wrong-base"}
        else "7937ee335d153ce79ab7dc7a066d6d1d1f0f22e3",
        "NOW": {"expired": "1801267200", "missing-time": ""}.get(case, "1801267199"),
        "HEAD_SHA": "a" * 40 if case in {"wrong-head", "extra-stale-head"} else _SHA,
        "TREE": "a" * 40 if case == "wrong-tree" else "b09224fbde88ca7b066c135d33ed923a39cc65ab",
        "PULLS": json.dumps([pull] * {"no-pr": 0, "second-pr": 2}.get(case, 1)),
        "OSV": "" if case == "unavailable" else json.dumps(osv),
        "NPM": json.dumps(npm),
        "GLOB_NPM": json.dumps(glob_npm),
        "EXTRA_OSV": "" if case == "extra-no-osv" else json.dumps(extra_osv),
        "CHANGED": "1" if case in {"changed-inputs", "extra-changed-inputs"} else "0",
        "REPORT": _audit(case, path_case=path_case),
        "STATUS": {"clean": "0", "audit-error": "2"}.get(case, "1"),
    }
    if now is not None:
        env["NOW"] = now
    if case.startswith("extra-"):
        env["NOW"] = "1801267200" if case == "extra-expired" else "1801267199"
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
    assert result.returncode == (0 if granted else int(env["STATUS"])), result.stderr
    assert env["REPORT"] in result.stdout
    assert ("::notice::Accept " in result.stdout) == granted
    notices = [line for line in result.stdout.splitlines() if line.startswith("::notice::")]
    assert any(_EXTRA in line for line in notices) == (granted and case.startswith("extra-"))
