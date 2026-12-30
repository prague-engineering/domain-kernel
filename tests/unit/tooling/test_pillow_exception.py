"""Exercise the Issue #85 locked audit and the independent installation decision."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from development.consumer_install import pillow
from development.consumer_install.inventory import Selection
from development.consumer_install.pillow import PillowException
from tests.support.repository_root import REPOSITORY_ROOT

if TYPE_CHECKING:
    from pathlib import Path

_ADVISORY = "GHSA-rr9w-vmjp-9cg9"
_BASE = "8e1410a98868a88e6ba4a32cf1ffa3b7b3fe9807"
_REPO = "prague-engineering/domain-kernel"
_BRANCH = "feat/85-discovery-execution-limits"
_SHA = "c" * 40


@pytest.mark.parametrize(
    "case",
    [
        "local",
        "ci",
        "other-base",
        "other-profile",
        "no-permission",
        "expired",
        "other-version",
        "other-finding",
        "build",
        "newer",
        "fixed",
        "revised",
        "unavailable",
    ],
)
def test_pillow_disposition(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    def fetch(*, host: str, path: str) -> bytes:
        if case == "unavailable":
            raise OSError("offline")
        if host == "pypi.org":
            assert path == "/pypi/pillow/json"
            latest = "13.0.1" if case == "newer" else "13.0.0"
            return json.dumps({"info": {"version": latest}}).encode()
        assert (host, path) == ("api.osv.dev", f"/v1/vulns/{_ADVISORY}")
        end = {"fixed": "13.0.1"} if case == "fixed" else {"last_affected": "13.0.0"}
        events = [{"introduced": "0"}, end]
        return json.dumps(
            {
                "id": _ADVISORY,
                "modified": "2026-12-22T00:45:13.627279936Z"
                if case != "revised"
                else "2026-12-24T00:00:00Z",
                "affected": [{"ranges": [{"events": events}]}],
            }
        ).encode()

    monkeypatch.setattr(pillow, "fetch_metadata", fetch)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_SHA", _SHA)
    monkeypatch.setenv("DK_PR173_PILLOW", _ADVISORY)
    revision = "a" * 40 if case == "other-base" else _SHA
    if case == "local":
        monkeypatch.delenv("GITHUB_ACTIONS")
    if case == "no-permission":
        monkeypatch.delenv("DK_PR173_PILLOW")
        monkeypatch.setenv("DK_171_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK_PR170_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK_PR166_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK_PR165_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK_PR164_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK78_PR162_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK_PR163_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK_PR157_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK76_PR161_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK107_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK76_PILLOW", _ADVISORY)
        monkeypatch.setenv("DK89_PILLOW", _ADVISORY)

    version = "12.0.0" if case == "other-version" else "13.0.0"
    item = Selection(
        name="pillow",
        version=version,
        filename="pillow.whl",
        role="build" if case == "build" else "transitive",
    )
    findings = {f"pillow=={version}": [_ADVISORY]}
    if case == "other-finding":
        findings["other==1"] = ["GHSA-control"]

    def assess() -> PillowException | None:
        return PillowException.assess(
            selections=(item,),
            findings=findings,
            revision=revision,
            profile="core-wheel" if case == "other-profile" else "documents",
            now=datetime(2027, 1, 7 if case == "expired" else 6, tzinfo=UTC),
        )

    if case == "unavailable":
        with pytest.raises(OSError, match="offline"):
            _ = assess()
        return
    receipt = assess()
    if case == "ci":
        assert receipt is not None
        assert receipt.advisory == _ADVISORY
        assert receipt.latest == "13.0.0"
        assert receipt.expires == datetime(2027, 1, 7, tzinfo=UTC)
    else:
        assert receipt is None


_MERGE = {"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"}
_AUDIT_FIXTURES = r"""
date() { echo "$TODAY"; }
git() { echo "$TREE"; }
shasum() { cat >/dev/null; return "$CHANGED"; }
gh() { echo "$PULLS"; }
curl() {
  case "$*" in
    *pypi.org*) printf '{"info":{"version":"%s"}}' "$LATEST" ;;
    *api.osv.dev*) echo "$OSV" ;;
    *) return 1 ;;
  esac
}
uv() {
  case "$*" in
    "version --short --locked") echo 0.1.0a1 ;;
    "tree --locked --universal --depth 0 --package pillow --color never") echo 'pillow v13.0.0' ;;
    "audit --locked") echo strict; return 1 ;;
    "audit --locked --ignore-until-fixed GHSA-rr9w-vmjp-9cg9") return "$AUDIT_STATUS" ;;
    *) exit 2 ;;
  esac
}
"""


@pytest.mark.parametrize(
    ("change", "accepted"),
    [
        pytest.param({}, True, id="pr"),
        pytest.param({"GITHUB_REF": "refs/pull/165/merge"}, False, id="other-pr"),
        pytest.param({"HEAD_REPOSITORY": "other/repo"}, False, id="fork"),
        pytest.param({"GITHUB_REPOSITORY": "other/repo"}, False, id="other-repository"),
        pytest.param({"GITHUB_BASE_REF": "other"}, False, id="other-target"),
        pytest.param({"GITHUB_ACTIONS": "false"}, False, id="local"),
        pytest.param({"GITHUB_HEAD_REF": "other"}, False, id="other-branch"),
        pytest.param(
            {"BASE_SHA": "d31793e4174d25b5003ad9f31f87545df1c38eaf"}, False, id="other-base"
        ),
        pytest.param({"GITHUB_EVENT_NAME": "schedule"}, False, id="schedule"),
        pytest.param({"GITHUB_EVENT_NAME": "workflow_dispatch"}, False, id="manual"),
        pytest.param({**_MERGE, "GITHUB_REF": "refs/tags/v0.1.0a1"}, False, id="tag"),
        pytest.param(_MERGE, True, id="merge"),
        pytest.param({**_MERGE, "ISSUE": "166"}, False, id="other-merge"),
        pytest.param({"ISSUE": "166"}, False, id="other-issue"),
        pytest.param({"HEAD_SHA": "b" * 40}, False, id="other-head"),
        pytest.param({"CHANGED": "1"}, False, id="changed-inputs"),
        pytest.param({"TREE": "a" * 40}, False, id="other-tree"),
        pytest.param(
            {"TREE": "d93fc48f43919057d20984c05d6980afcaf29dc8"}, False, id="previous-tree"
        ),
        pytest.param({**_MERGE, "MERGED_SHA": "d" * 40}, False, id="unconfirmed"),
        pytest.param({**_MERGE, "GITHUB_RUN_ATTEMPT": "2"}, False, id="rerun"),
        pytest.param({"TODAY": "2027-01-07"}, False, id="expired"),
        pytest.param({"LATEST": "13.0.1"}, False, id="new-release"),
        pytest.param({"OSV": ""}, False, id="no-evidence"),
        pytest.param({"AUDIT_STATUS": "1"}, False, id="other-finding"),
    ],
)
def test_locked_pillow_scope(tmp_path: Path, change: dict[str, str], *, accepted: bool) -> None:
    """Run the actual audit script with fixed GitHub, registry and uv responses."""
    bash = shutil.which("bash")
    if not bash or not shutil.which("jq"):
        pytest.skip("The GitHub runner uses bash and jq")
    output = tmp_path / "output"
    env = {
        "PATH": os.environ["PATH"],
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": _REPO,
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_REF": "refs/pull/173/merge",
        "GITHUB_BASE_REF": "main",
        "GITHUB_HEAD_REF": _BRANCH,
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": _SHA,
        "GITHUB_OUTPUT": str(output),
        "HEAD_REPOSITORY": _REPO,
        "BASE_SHA": _BASE,
        "HEAD_SHA": _SHA,
        "ISSUE": "85",
        "TREE": "b09224fbde88ca7b066c135d33ed923a39cc65ab",
        "CHANGED": "0",
        "MERGED_SHA": _SHA,
        "TODAY": "2027-01-06",
        "LATEST": "13.0.0",
        "OSV": json.dumps(
            {
                "id": _ADVISORY,
                "modified": "2026-12-22T00:45:13.627279936Z",
                "affected": [
                    {"ranges": [{"events": [{"introduced": "0"}, {"last_affected": "13.0.0"}]}]}
                ],
            }
        ),
        "AUDIT_STATUS": "0",
        **change,
    }
    push = env["GITHUB_EVENT_NAME"] == "push"
    env["PULLS"] = json.dumps(
        [
            {
                "number": 173,
                "user": {"login": "matejpalenik"},
                "body": f"Closes #{env['ISSUE']}\nRefs #84",
                "state": "closed" if push else "open",
                "merged_at": "today" if push else None,
                "merge_commit_sha": env["MERGED_SHA"],
                "base": {"ref": "main"},
                "head": {"ref": _BRANCH, "repo": {"full_name": _REPO}, "sha": _SHA},
            }
        ]
    )
    script = REPOSITORY_ROOT / "development/audit_locked.sh"
    result = subprocess.run(  # noqa: S603 - fixed audit script and offline command fixtures
        [bash, "-c", _AUDIT_FIXTURES + 'source "$1"', "audit", str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if accepted:
        assert result.returncode == 0, result.stderr
        assert output.read_text() == f"pillow={_ADVISORY}\n"
    else:
        assert result.returncode == 1, result.stderr
        assert not output.exists()
        if "AUDIT_STATUS" not in change:
            assert "strict" in result.stdout
