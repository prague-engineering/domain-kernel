"""Interrupt storage, replay exact outcomes and compare the permitted data inventory."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.sources.infrastructure.sqlite_sources import SQLiteSources
from tests.support.document_parser import TextParser

if TYPE_CHECKING:
    from pathlib import Path


pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_FIRST = b"controlled-marker-first-copy"
_NEXT = b"controlled-marker-replacement-copy"


def _client(*, root: Path, retention: dk.DataRetentionPolicy) -> dk.Client:
    parser = TextParser()
    parser.counter = root / "parses"
    return dk.Client(
        actor="registrar",
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            retention=retention,
        ),
        integrations=dk.ClientIntegrations(format_parsers={"document": parser}),
    )


def _inventory(*, root: Path) -> tuple[int, int, int, int, int]:
    with closing(sqlite3.connect(database=root / ".domain-kernel/state.sqlite3")) as db:
        rows: list[tuple[int, int, int, int, int]] = db.execute(
            """SELECT
               (SELECT count(*) FROM dk_source_revision),
               (SELECT count(*) FROM dk_source_ingestion),
               (SELECT count(*) FROM dk_source_document),
               (SELECT count(*) FROM dk_source_excerpt),
               (SELECT count(*) FROM dk_source_copy_intent)"""
        ).fetchall()
        return rows[0]


def _payloads(*, root: Path, marker: bytes) -> set[str]:
    with closing(sqlite3.connect(database=root / ".domain-kernel/state.sqlite3")) as db:
        return {
            line.split('"', 2)[1]
            for line in db.iterdump()
            if line.startswith("INSERT INTO ")
            and (marker.hex().upper() in line or marker.decode() in line)
        }


async def _interrupt(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("Storage interrupted at receipt insertion")


async def test_recover_authorized_original_after_storage_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    path = root / "report.md"
    _ = path.write_bytes(_FIRST)
    retention = dk.DataRetentionPolicy(extracted_text=True)
    project = await _client(root=tmp_path, retention=retention).create_project(name="orders")
    file = dk.Document(kind=dk.DocumentFormat.MD, path=path.name)
    first = await project.ingest_document(document=file)
    inspected = await project.get_source(source_id=first.source_id)
    _ = path.write_bytes(_NEXT)
    copied = dk.CopyTo(store="artifacts")
    with monkeypatch.context() as injection:
        injection.setattr(SQLiteSources, "add_result", _interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            _ = await project.ingest_document_revision(
                source=inspected,
                document=file,
                retain_original=copied,
                idempotency_key="authorized",
            )
    assert _inventory(root=tmp_path) == (1, 1, 1, 0, 1)
    assert _payloads(root=tmp_path, marker=_NEXT) == {"dk_source_copy_intent"}
    path.unlink()
    reopened = await _client(root=tmp_path, retention=retention).get_project(name="orders")
    assert await reopened.get_source(source_id=first.source_id) == inspected
    assert (await reopened.get_evidence(evidence=first.evidence[0])).excerpt.encode() == _FIRST
    recovered = await reopened.ingest_document_revision(
        source=inspected, document=file, retain_original=copied, idempotency_key="authorized"
    )
    assert recovered.revision_id.value == "sha256:" + sha256(_NEXT).hexdigest()
    assert recovered.intake is not None
    assert recovered.retained_original is not None
    key = recovered.retained_original.artifact.key
    assert (tmp_path / ".domain-kernel/artifacts" / key).read_bytes() == _NEXT
    assert (tmp_path / "parses").read_text().splitlines() == ["1", "1"]
    # A completed copy keeps its recovery record until the corresponding data is removed.
    assert _inventory(root=tmp_path) == (2, 2, 2, 0, 1)
    assert _payloads(root=tmp_path, marker=_NEXT) == {"dk_source_document", "dk_source_copy_intent"}
    assert (await reopened.get_evidence(evidence=recovered.evidence[0])).excerpt.encode() == _NEXT
    inventory = await reopened.inspect_retained_data(source_revision=recovered.revision)
    targets = tuple(
        item.reference
        for item in inventory.items
        if item.removal_capability is dk.RemovalCapability.REMOVABLE
    )
    assert {t.category for t in targets} == {
        dk.DataCategory.EXTRACTED_TEXT,
        dk.DataCategory.ORIGINAL,
    }
    plan = await reopened.plan_data_removal(targets=targets)
    removal = await reopened.remove_data(plan=plan, idempotency_key="remove-recovered")
    assert removal.verified
    restart = await _client(root=tmp_path, retention=retention).get_project(name="orders")
    assert await restart.verify_data_removal(removal_id=removal.id) == removal
    assert not (tmp_path / ".domain-kernel/artifacts" / key).exists()
    assert not _payloads(root=tmp_path, marker=_NEXT)
    assert (await restart.get_evidence(evidence=first.evidence[0])).excerpt.encode() == _FIRST


@pytest.mark.parametrize(
    ("parsed", "excerpts"), [(False, False), (False, True), (True, False), (True, True)]
)
async def test_only_permitted_derived_data_survives_failure_and_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    parsed: bool,
    excerpts: bool,
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    file = root / "orders.md"
    _ = file.write_bytes(_FIRST)
    retention = dk.DataRetentionPolicy.confidential().with_changes(
        extracted_text=parsed, evidence_excerpts=excerpts
    )
    client = _client(root=tmp_path, retention=retention)
    project = await client.create_project(name="orders")
    descriptor = dk.Document(path=file.name, kind=dk.DocumentFormat.MD)
    with pytest.raises(dk.RetentionDeniedError):
        _ = await project.ingest_document(
            document=descriptor, retain_original=dk.CopyTo(store="artifacts")
        )
    assert not (tmp_path / "parses").exists()
    with monkeypatch.context() as injection:
        injection.setattr(SQLiteSources, "add_result", _interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            _ = await project.ingest_document(document=descriptor, idempotency_key="retry")
    assert _inventory(root=tmp_path) == (0, 0, 0, 0, 0)
    assert not _payloads(root=tmp_path, marker=_FIRST)
    reopened = await _client(root=tmp_path, retention=retention).get_project(name="orders")
    valid = await reopened.ingest_document(document=descriptor, idempotency_key="retry")
    assert _inventory(root=tmp_path) == (1, 1, int(parsed), int(excerpts), 0)
    expected: set[str] = set()
    if parsed:
        expected.add("dk_source_document")
    if excerpts:
        expected.add("dk_source_excerpt")
    assert _payloads(root=tmp_path, marker=_FIRST) == expected
    assert not any(path.is_file() for path in (tmp_path / ".domain-kernel/artifacts").rglob("*"))
    file.unlink()
    if expected:
        assert (await reopened.get_evidence(evidence=valid.evidence[0])).excerpt.encode() == _FIRST
    else:
        with pytest.raises((dk.SourceNotFoundError, dk.EvidenceUnavailableError)):
            _ = await reopened.get_evidence(evidence=valid.evidence[0])


async def test_existing_source_receipts_round_trip_without_new_keys(tmp_path: Path) -> None:
    path = tmp_path / "inputs"
    path.mkdir()
    _ = (path / "legacy.md").write_bytes(_FIRST)
    client = _client(root=tmp_path, retention=dk.DataRetentionPolicy.confidential())
    project = await client.create_project(name="archive")
    source = dk.Document(kind=dk.DocumentFormat.MD, path="legacy.md")
    legacy = await project.ingest_source(source=source, name="legacy", idempotency_key="prior")
    assert legacy.intake is None
    wire = RecordCodec.encode(value=legacy)
    assert b'"intake"' not in wire
    assert RecordCodec.decode(content=wire, expected=dk.IngestedSource) == legacy
    (path / "legacy.md").unlink()
    reopened = await client.get_project(name="archive")
    assert (
        await reopened.ingest_source(source=source, name="legacy", idempotency_key="prior")
        == legacy
    )
