"""Check file-level registry age and audit the observed graph, including build tools."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http import HTTPStatus
from http.client import HTTPSConnection
from typing import TYPE_CHECKING
from urllib.parse import quote

from pydantic import BaseModel, Field

from development.consumer_install import pillow
from development.consumer_install.policy import DependencyPolicy

if TYPE_CHECKING:
    from development.consumer_install.inventory import Selection


class RegistryFile(BaseModel):
    """Selected distribution metadata as returned by the registry."""

    yanked: bool | None = None
    filename: str
    upload_time_iso_8601: datetime | None = None
    digests: dict[str, str]

    def verified(self, *, selection: Selection) -> bool:
        """Bind the full timestamp even when a substituted record would appear old enough."""
        return (
            selection.name == "pillow"
            and selection.version == "13.1.0"
            and selection.filename == self.filename
            and self.yanked is False
            and (self.filename, self.digests.get("sha256"), self.upload_time_iso_8601)
            in pillow.APPROVED
        )

    def authorized(
        self, *, profile: str, selection: Selection, evaluated: datetime, now: datetime
    ) -> bool:
        """Never revive an expired authorization by replaying an earlier report."""
        uploaded = self.upload_time_iso_8601
        return (
            pillow.cutoff(profile=profile, started=evaluated)
            and selection.role == "transitive"
            and self.verified(selection=selection)
            and uploaded is not None
            and uploaded <= evaluated <= now < min(uploaded + timedelta(days=7), pillow.STOP)
        )


class _Release(BaseModel):
    urls: list[RegistryFile]


class _Advisory(BaseModel):
    id: str
    modified: str


class _Result(BaseModel, extra="forbid"):
    vulns: list[_Advisory] = Field(default_factory=list)
    next_page_token: str | None = None


class _Batch(BaseModel, extra="forbid"):
    results: list[_Result]


def fetch_metadata(*, host: str, path: str, data: bytes | None = None) -> bytes:
    """Use only the two fixed HTTPS endpoints without forwarding host credentials."""
    conn = HTTPSConnection(host, timeout=45)
    try:
        conn.request(
            "GET" if data is None else "POST",
            path,
            body=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "domain-kernel-install-verifier",
            },
        )
        response = conn.getresponse()
        if response.status != HTTPStatus.OK:
            msg = f"Dependency service {host} returned {response.status}"
            raise OSError(msg)
        return response.read()
    finally:
        conn.close()


def _registry_file(selection: Selection) -> RegistryFile:
    """Select the precise distribution file. Never use the first release upload time."""
    path = f"/pypi/{quote(selection.name, safe='')}/{quote(selection.version, safe='')}/json"
    try:
        raw = fetch_metadata(host="pypi.org", path=path)
    except TimeoutError:
        # A timed-out connection is closed. Retry this read once with a fresh connection.
        raw = fetch_metadata(host="pypi.org", path=path)
    files = [f for f in _Release.model_validate_json(raw).urls if f.filename == selection.filename]
    if len(files) != 1 or not files[0].digests.get("sha256"):
        msg = f"Unverified PyPI file {selection.filename}"
        raise ValueError(msg)
    return files[0]


class AdvisoryAudit:
    """Query OSV for the actual PyPI inventory with positional and page completeness."""

    @staticmethod
    def check(*, selections: tuple[Selection, ...]) -> dict[str, list[str]]:
        """Retain every queried name and version, including clean entries."""
        queries: dict[str, dict[str, object]] = {
            f"{s.name}=={s.version}": {
                "package": {"ecosystem": "PyPI", "name": s.name},
                "version": s.version,
            }
            for s in selections
        }
        findings: dict[str, list[str]] = {key: [] for key in queries}
        seen: set[tuple[str, str]] = set()
        while queries:
            raw = fetch_metadata(
                host="api.osv.dev",
                path="/v1/querybatch",
                data=json.dumps({"queries": list(queries.values())}).encode(),
            )
            batch = _Batch.model_validate_json(raw)
            pending: dict[str, dict[str, object]] = {}
            for (key, query), answer in zip(queries.items(), batch.results, strict=True):
                findings[key].extend(v.id for v in answer.vulns)
                if token := answer.next_page_token:
                    if (key, token) in seen:
                        raise ValueError("Repeated OSV page")
                    seen.add((key, token))
                    pending[key] = {**query, "page_token": token}
            queries = pending
        return findings

    @staticmethod
    def registry(selections: tuple[Selection, ...]) -> tuple[RegistryFile, ...]:
        """Retain the selected PyPI records separately from derived policy decisions."""
        with ThreadPoolExecutor(max_workers=6) as pool:
            return tuple(pool.map(_registry_file, selections))

    @staticmethod
    def ages(
        *,
        selections: tuple[Selection, ...],
        files: tuple[RegistryFile, ...],
        clock: datetime,
        profile: str,
        now: datetime,
    ) -> list[dict[str, object]]:
        """Cross-check selected file dates independently of uv's own cutoff."""
        ages: list[dict[str, object]] = []
        for s, f in zip(selections, files, strict=True):
            uploaded = f.upload_time_iso_8601
            ordinary = DependencyPolicy.eligible(
                uploaded_at=uploaded, evaluated_at=clock, role=s.role
            )
            if s.name == "pillow" and s.version == "13.1.0":
                ordinary = ordinary and f.verified(selection=s)
            early = not ordinary and f.authorized(
                profile=profile, selection=s, evaluated=clock, now=now
            )
            ages.append(
                {
                    **s.model_dump(),
                    "uploaded": uploaded.isoformat() if uploaded else None,
                    "registry_sha256": f.digests["sha256"],
                    "eligible": ordinary or early,
                    "early": early,
                }
            )
        return ages
