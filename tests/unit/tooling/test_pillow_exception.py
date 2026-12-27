"""Exercise the temporary #75 exception separately from the raw audit."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from development.consumer_install import pillow
from development.consumer_install.inventory import Selection
from development.consumer_install.pillow import PillowException

_ADVISORY = "GHSA-rr9w-vmjp-9cg9"
_BASE = "e4527aca764e5ddef5abb3cfed083e9a5c8501f0"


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
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("DK75_PILLOW", raising=False)
    base = "a" * 40 if case == "other-base" else _BASE
    revision = base + "+" + "b" * 64
    if case in {"ci", "no-permission"}:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        revision = "c" * 40
        if case == "ci":
            monkeypatch.setenv("DK75_PILLOW", _ADVISORY)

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
    if case in {"ci", "local"}:
        assert receipt is not None
        assert receipt.advisory == _ADVISORY
        assert receipt.latest == "13.0.0"
        assert receipt.expires == datetime(2027, 1, 7, tzinfo=UTC)
    else:
        assert receipt is None
