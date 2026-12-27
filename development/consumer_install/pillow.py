"""Temporary, issue-specific disposition for an unpatched optional document dependency."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel

from development.consumer_install.audit import fetch_metadata
from development.consumer_install.matrix import project_metadata

if TYPE_CHECKING:
    from development.consumer_install.inventory import Selection

_ADVISORY: Final = "GHSA-rr9w-vmjp-9cg9"
_BASE: Final = "e4527aca764e5ddef5abb3cfed083e9a5c8501f0"
_EXPIRES: Final = datetime(2027, 1, 7, tzinfo=UTC)
_REVIEWED: Final = "2026-12-22T00:45:13.627279936Z"
_PROFILES: Final = frozenset(
    {
        "documents",
        "documents-specialty",
        "documents+documents-specialty",
        "documents+documents-media",
        "documents+inference",
        "combined",
    }
)


class _Info(BaseModel):
    version: str


class _PyPI(BaseModel):
    info: _Info


class _Range(BaseModel):
    events: list[dict[str, str]]


class _Affected(BaseModel):
    ranges: list[_Range]


class _Record(BaseModel):
    id: str
    modified: str
    affected: list[_Affected]
    withdrawn: datetime | None = None


class PillowException(BaseModel):
    """Retain the finding, its reviewed OSV revision and the latest registry version."""

    advisory: str
    reviewed: str
    latest: str
    expires: datetime

    @classmethod
    def assess(
        cls,
        *,
        selections: tuple[Selection, ...],
        findings: dict[str, list[str]],
        profile: str,
        revision: str,
        now: datetime,
    ) -> PillowException | None:
        """Fail closed on any other finding, release, OSV change or expired authorization."""
        affected = {key: items for key, items in findings.items() if items}
        authorized = (
            os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("DK75_PILLOW") == _ADVISORY
            if "GITHUB_ACTIONS" in os.environ
            else revision.startswith(_BASE + "+")
        )
        if (
            not authorized
            or now >= _EXPIRES
            or profile not in _PROFILES
            or [(s.version, s.role) for s in selections if s.name == "pillow"]
            != [("13.0.0", "transitive")]
            or affected != {"pillow==13.0.0": [_ADVISORY]}
            or project_metadata().version != "0.1.0a1"
        ):
            return None
        release = _PyPI.model_validate_json(
            fetch_metadata(host="pypi.org", path="/pypi/pillow/json")
        )
        record = _Record.model_validate_json(
            fetch_metadata(host="api.osv.dev", path=f"/v1/vulns/{_ADVISORY}")
        )
        # Re-review even a non-fix change to the precise unpatched OSV record.
        if (
            release.info.version != "13.0.0"
            or record.id != _ADVISORY
            or record.modified != _REVIEWED
            or record.withdrawn is not None
            or [e for a in record.affected for r in a.ranges for e in r.events]
            != [{"introduced": "0"}, {"last_affected": "13.0.0"}]
        ):
            return None
        return cls(
            advisory=record.id,
            reviewed=record.modified,
            latest=release.info.version,
            expires=_EXPIRES,
        )
