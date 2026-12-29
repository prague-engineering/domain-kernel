"""Check authorized copies before releasing any bytes to a historical decoder."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import AfterValidator, PlainSerializer, PositiveInt, model_validator

from benchmarks.diagnostics.trace import Artifact, Digest, Text, fingerprint
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase

if TYPE_CHECKING:
    from pathlib import Path

READER = "794dd04b3a5a84cf22a63cea87a53168c6c925dc"
SCORECARD = "fc2911f40ed783633965cac4ccf4523b724c56843bd605ba5fa0211c3ef08563"


class Entry(Artifact):
    """One exact payload in a flat custodian export."""

    name: Text
    size: PositiveInt
    sha256: Digest


class Manifest(Artifact):
    """Trusted inventory held separately from the isolated copies."""

    reader: Literal["794dd04b3a5a84cf22a63cea87a53168c6c925dc"]
    files: tuple[Entry, ...]

    @model_validator(mode="after")
    def check(self) -> Self:
        """Require distinct plain names before filesystem access."""
        names = {entry.name for entry in self.files}
        if (
            not names
            or len(names) != len(self.files)
            or any(
                name in (".", "..") or "/" in name or "\\" in name or "\0" in name for name in names
            )
        ):
            raise ValueError("Invalid archive manifest")
        return self


MINIATURE = Manifest(
    reader=READER,
    files=(
        Entry(
            name="estimate.json",
            size=53,
            sha256="41d0c4f5a64ab355f76b4cacfd1f6dc81e3d00eb7ccf9a619fb876d44911c5eb",
        ),
        Entry(
            name="invoice.json",
            size=52,
            sha256="de28a36aa82ba97ffa409fa0fb0c8c34fa36138a2cf223472936d48a214c33b9",
        ),
    ),
)


def miniature(root: Path) -> None:
    """Create only the two redistributable synthetic responses in a new directory."""
    root.mkdir(mode=0o700)
    for name in ("estimate", "invoice"):
        path = root / f"{name}.json"
        _ = path.write_bytes(
            b'{"output_json":"{}","model_id":"miniature/' + name.encode() + b'"}\n'
        )
        path.chmod(0o600)


type Identity = tuple[int, int, int, int, int, int, int]


def _identity(info: os.stat_result) -> Identity:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _snapshot(root: Path, manifest: Manifest) -> tuple[Identity, ...]:
    try:
        PrivateDatabase.require_private(path=root, directory=True)
        if {path.name for path in root.iterdir()} != {entry.name for entry in manifest.files}:
            raise ValueError("Invalid archive inventory")
        identities = [_identity(root.lstat())]
        for entry in manifest.files:
            path = root / entry.name
            PrivateDatabase.require_private(path=path)
            identities.append(_identity(path.lstat()))
    except (OSError, ReplayUnavailableError) as error:
        raise ValueError("Unsafe or changed archive") from error
    return tuple(identities)


def _payload(path: Path, entry: Entry, identity: Identity) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if _identity(os.fstat(fd)) != identity:
            raise ValueError("Changed archive object")
        data = stream.read(entry.size + 1)
    if len(data) != entry.size or fingerprint(data) != entry.sha256:
        raise ValueError("Invalid archive digest")
    return data


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Verified:
    """Bind the final metadata check and decoder input to the original bytes."""

    root: Path
    manifest: Manifest
    identities: tuple[Identity, ...]
    _data: tuple[bytes, ...]

    def payloads(self) -> tuple[bytes, ...]:
        """Refuse replacements and never reopen names for semantic reads."""
        if _snapshot(self.root, self.manifest) != self.identities:
            raise ValueError("Changed archive object")
        return self._data


def verified(root: Path, *, manifest: Manifest, authorized_digest: str | None) -> Verified | None:
    """Return unavailable before access without a host grant. Reject a partial archive."""
    if authorized_digest is None:
        return None
    if manifest.digest() != authorized_digest:
        raise ValueError("Unexpected archive manifest")
    try:
        _ = root.lstat()
    except FileNotFoundError:
        return None
    identities = _snapshot(root, manifest)
    data = tuple(
        _payload(root / entry.name, entry, identity)
        for entry, identity in zip(manifest.files, identities[1:], strict=True)
    )
    return Verified(root=root, manifest=manifest, identities=identities, _data=data)


type _FrozenMap[T] = Annotated[
    Mapping[str, T],
    AfterValidator(MappingProxyType),
    PlainSerializer(dict, return_type=dict[str, T]),
]


class Coverage(Artifact):
    """Historical single-assessor key. Clarifications have their own convention."""

    matched: tuple[str, ...]
    missed: tuple[str, ...]
    clarifications_matched: tuple[str, ...]
    clarifications_missed: tuple[str, ...]
    fixtures: _FrozenMap[bool]


class Case(Artifact):
    """One public scorecard row, including failures and both passes."""

    complete: bool
    status: Text
    initial: Coverage
    final: Coverage
    exact: _FrozenMap[int]
    calls: _FrozenMap[int]
    metered_tokens: int
    unmetered_calls: int
    projected_draft_bytes: int


class Series(Artifact):
    """Reconcile the published totals against the disjoint study rows."""

    packets: int
    drafts_saved: int
    reviews_finished: int
    required_meanings: tuple[int, int]
    pdf_checks: tuple[int, int] | None
    provider_calls: int
    metered_tokens: int
    cases: _FrozenMap[Case]

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        """Validate both passes, counts and coverage independently of offline recovery."""
        rows = tuple(self.cases.values())
        fixtures = [passed for row in rows for passed in row.final.fixtures.values()]
        hits = sum(len(row.final.matched) for row in rows)
        expected = (
            len(rows),
            sum(row.complete for row in rows),
            (hits, hits + sum(len(row.final.missed) for row in rows)),
            (sum(fixtures), len(fixtures)) if fixtures else None,
            sum(sum(row.calls.values()) for row in rows),
            sum(row.metered_tokens for row in rows),
        )
        actual = (
            self.packets,
            self.reviews_finished,
            self.required_meanings,
            self.pdf_checks,
            self.provider_calls,
            self.metered_tokens,
        )
        if (
            actual != expected
            or self.drafts_saved != len(rows)
            or any(row.initial != row.final or row.unmetered_calls for row in rows)
        ):
            raise ValueError("Inconsistent historical series")
        return self


class Scorecard(Artifact):
    """Only the public original and fix runs. No archive or provider access."""

    workflow: Literal["schema-discovery-v23"]
    grading: Text
    recipe: _FrozenMap[str | int]
    runs: _FrozenMap[Series]

    @classmethod
    def read(cls, path: Path) -> Self:
        """Verify reference bytes before parsing the published scorecard."""
        data = path.read_bytes()
        if fingerprint(data) != SCORECARD:
            raise ValueError("Changed v23 reference")
        return cls.model_validate_json(data)
