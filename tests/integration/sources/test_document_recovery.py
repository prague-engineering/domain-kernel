"""Interrupt storage, replay exact outcomes and compare the permitted data inventory."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from contextlib import closing, contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from threading import Event, current_thread, main_thread
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from development.public_api import document_ledger as ledger
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.domain.validators.path_validation import PathValidation
from domain_kernel.sources.application import deadlines
from domain_kernel.sources.infrastructure.sqlite_sources import SQLiteSources
from tests.support.document_parser import ObservedOfficeParser, TextParser, office_input

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator
    from typing import BinaryIO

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


@pytest.mark.parametrize(
    ("extracted", "excerpts"), [(False, False), (True, False), (False, True), (True, True)]
)
async def test_retention_uses_normalized_bytes_without_locator_overhead(
    tmp_path: Path, *, extracted: bool, excerpts: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    doc = inputs / "total.md"
    _ = doc.write_text("€")
    limit = len(doc.read_bytes())
    policy = dk.DataRetentionPolicy.confidential().with_changes(
        extracted_text=extracted, evidence_excerpts=excerpts
    )

    def host(*, size: int, source_limit: int = limit) -> dk.Client:
        return dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                readers=[dk.FilesystemReader(name="inputs", root="inputs")],
                retention=policy,
                processing=dk.InMemoryProcessing(
                    max_expanded_bytes=size, max_source_bytes=source_limit
                ),
            ),
            integrations=dk.ClientIntegrations(format_parsers={"document": TextParser()}),
        )

    project = await host(size=limit).create_project(name="orders")
    receipt = await project.ingest_document(
        document=dk.Document(kind=dk.DocumentFormat.MD, path=doc.name)
    )
    if extracted or excerpts:
        doc.unlink()
    reopened = await host(size=limit).get_project(name="orders")
    (citation,) = receipt.evidence
    assert (await reopened.get_evidence(evidence=citation)).excerpt == "€"
    reduced = await host(size=limit - 1).get_project(name="orders")
    with pytest.raises(dk.ResourceLimitError) as refusal:
        _ = await reduced.get_evidence(evidence=citation)
    assert refusal.value.limit is not None
    assert refusal.value.limit.path == "processing.max_expanded_bytes"
    assert refusal.value.limit.operation == "get_evidence"
    assert (
        refusal.value.limit
        == dk.inspect_limits(operation=reduced.get_evidence)["processing.max_expanded_bytes"]
    )
    assert refusal.value.limit.effective == limit - 1
    assert refusal.value.observed == limit
    if not extracted and not excerpts:
        narrow = await host(size=limit, source_limit=limit - 1).get_project(name="orders")
        with pytest.raises(dk.ResourceLimitError) as original:
            _ = await narrow.get_evidence(evidence=citation)
        assert original.value.limit is not None
        assert original.value.limit.path == "processing.max_source_bytes"
        assert original.value.limit.operation == "get_evidence"
        assert original.value.limit.configured == limit - 1
        assert original.value.observed == limit
    assert (await reopened.get_evidence(evidence=citation)).excerpt == "€"


@pytest.mark.parametrize("extract", [False, True])
async def test_exact_input_csv_preserves_all_retained_row_values(
    tmp_path: Path, *, extract: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    original = inputs / "rows.csv"
    size = original.write_bytes(ledger.CSV)
    cfg = dk.ClientConfiguration(
        base_dir=tmp_path,
        readers=[dk.FilesystemReader(name="inputs", root="inputs")],
        processing=dk.InMemoryProcessing(max_source_bytes=size, max_expanded_bytes=size),
        retention=dk.DataRetentionPolicy.confidential().with_changes(
            extracted_text=extract, evidence_excerpts=not extract
        ),
    )
    integrations = dk.ClientIntegrations(
        format_parsers={"csv": dk.DoclingParser.for_discovery(chunking="hierarchical")}
    )
    project = await dk.Client(config=cfg, integrations=integrations).create_project(name="orders")
    first = await project.ingest_document(document=dk.CSV(path=original.name))
    original.unlink()
    reopened = await dk.Client(config=cfg, integrations=integrations).get_project(name="orders")
    values = (("A", "€420"), ("B", "€420"), ("C", "€42"))
    for number, (citation, (order, amount)) in enumerate(
        zip(first.evidence, values, strict=True), start=2
    ):
        actual = await reopened.get_evidence(evidence=citation)
        assert actual.cell(locator=dk.CellRange(sheet="csv", cells=f"A{number}")) == order
        assert actual.cell(locator=dk.CellRange(sheet="csv", cells=f"B{number}")) == amount


def _office_client(*, root: Path) -> dk.Client:
    parser = ObservedOfficeParser(counter=root / "parses", parser_version="1")
    return dk.Client(
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_concurrent_sources=1),
            retention=dk.DataRetentionPolicy(extracted_text=True),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"word": parser, "excel": parser}),
    )


async def _interrupt_office(
    *, root: Path, project: dk.Project, current: dk.Source, document: dk.Excel | dk.Word
) -> None:
    hold = root / "hold"
    hold.touch()
    marker = root / "active"
    task = asyncio.create_task(
        project.ingest_document_revision(source=current, document=document, idempotency_key="new")
    )
    try:
        async with asyncio.timeout(60):
            while not marker.exists() or not marker.read_text():
                if task.done():
                    _ = await task
                    pytest.fail("The parser did not pause after its first native part.")
                await asyncio.sleep(0.01)
        pid, scratch = marker.read_text().split("|")
        assert await asyncio.to_thread(Path(scratch).is_dir)
    finally:
        _ = task.cancel()
        with suppress(asyncio.CancelledError):
            _ = await task
        hold.unlink()
    assert task.cancelled()
    assert not await asyncio.to_thread(Path(scratch).exists)
    if os.name == "posix":
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)


async def _verify_office_amount(
    *, project: dk.Project, receipt: dk.IngestedSource, excel: bool, amount: str
) -> None:
    second = receipt.evidence[1]
    content = await project.get_evidence(evidence=second)
    if excel:
        assert second.locator == dk.CellRange(sheet="Orders", cells="A3:B3")
        assert content.cell(locator=dk.CellRange(sheet="Orders", cells="A3")) == "B"
        assert content.cell(locator=dk.CellRange(sheet="Orders", cells="B3")) == amount
    else:
        text = f"Order total {amount}"
        assert isinstance(second.locator, dk.DocumentSpan)
        assert second.locator.start == len(text) + 1
        assert content.excerpt == text


@pytest.mark.parametrize("excel", [False, True], ids=["word", "excel"])
async def test_office_prior_evidence_survives_timeout_interruption_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, excel: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    original = office_input(inputs=inputs, excel=excel)
    project = await _office_client(root=tmp_path).create_project(name="orders")
    with monkeypatch.context() as clock:
        ticks = iter((0, 300_000_000_000, 0, 300_001_000_000))
        clock.setattr(deadlines, "monotonic_ns", lambda: next(ticks))
        first = await project.ingest_document(document=original, idempotency_key="prior")
        current = await project.get_source(source_id=first.source_id)
        revised = office_input(inputs=inputs, excel=excel, revised=True)
        with pytest.raises(dk.ResourceLimitError) as timeout:
            _ = await project.ingest_document_revision(
                source=current, document=revised, idempotency_key="new"
            )
        assert timeout.value.limit is not None
        assert timeout.value.limit.path == "processing.parse_timeout_seconds"
        assert timeout.value.observed == pytest.approx(300.001)
    prior = (1, 1, 1, 0, 0)
    assert _inventory(root=tmp_path) == prior
    await _interrupt_office(root=tmp_path, project=project, current=current, document=revised)
    assert _inventory(root=tmp_path) == prior
    with monkeypatch.context() as injection:
        injection.setattr(SQLiteSources, "add_result", _interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            _ = await project.ingest_document_revision(
                source=current, document=revised, idempotency_key="new"
            )
    assert _inventory(root=tmp_path) == prior
    reopened = await _office_client(root=tmp_path).get_project(name="orders")
    assert await reopened.get_source(source_id=first.source_id) == current
    await _verify_office_amount(project=reopened, receipt=first, excel=excel, amount="€420")
    recovered = await reopened.ingest_document_revision(
        source=current, document=revised, idempotency_key="new"
    )
    assert recovered.revision_id != first.revision_id
    assert _inventory(root=tmp_path) == (2, 2, 2, 0, 0)
    (inputs / revised.resolved_location().path).unlink()
    final = await _office_client(root=tmp_path).get_project(name="orders")
    await _verify_office_amount(project=final, receipt=first, excel=excel, amount="€420")
    await _verify_office_amount(project=final, receipt=recovered, excel=excel, amount="€480")
    assert (tmp_path / "parses").read_text().splitlines() == ["1"] * 5


def _original_host(*, root: Path, maximum: int) -> dk.Client:
    return dk.Client(
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_source_bytes=maximum, max_concurrent_sources=1),
            retention=dk.DataRetentionPolicy(extracted_text=False, evidence_excerpts=False),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"document": TextParser()}),
    )


async def test_retained_original_reports_live_read_budget_after_restart(tmp_path: Path) -> None:
    file = tmp_path / "inputs" / "orders.md"
    file.parent.mkdir()
    size = file.write_bytes(_FIRST)
    initial = await _original_host(root=tmp_path, maximum=len(_FIRST)).create_project(name="orders")
    receipt = await initial.ingest_document(
        document=dk.Document(kind=dk.DocumentFormat.MD, path=file.name),
        retain_original=dk.CopyTo(store="artifacts"),
    )
    assert receipt.retained_original is not None
    archived = tmp_path / ".domain-kernel/artifacts" / receipt.retained_original.artifact.key
    (citation,) = receipt.evidence
    assert _inventory(root=tmp_path) == (1, 1, 0, 0, 1)
    for retained in (False, True):
        if retained:
            file.unlink()
        for maximum in (size - 1, size // 2, size, size + 1):
            project = await _original_host(root=tmp_path, maximum=maximum).get_project(
                name="orders"
            )
            if maximum < size:
                expected = dk.inspect_limits(operation=project.get_evidence)[
                    "processing.max_source_bytes"
                ]
                with pytest.raises(dk.ResourceLimitError) as refusal:
                    _ = await project.get_evidence(evidence=citation)
                assert refusal.value.limit == expected
                assert refusal.value.observed == size
                summary = str(refusal.value)
                assert expected.explanation in summary
                assert file.name not in summary
                assert str(tmp_path) not in summary
            else:
                assert (await project.get_evidence(evidence=citation)).excerpt.encode() == _FIRST
            assert archived.read_bytes() == _FIRST
    assert _inventory(root=tmp_path) == (1, 1, 0, 0, 1)


async def test_cancelled_archive_read_holds_slot_until_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "inputs" / "orders.md"
    file.parent.mkdir()
    _ = file.write_bytes(_FIRST)
    initial = await _original_host(root=tmp_path, maximum=len(_FIRST)).create_project(name="orders")
    receipt = await initial.ingest_document(
        document=dk.Document(kind=dk.DocumentFormat.MD, path=file.name),
        retain_original=dk.CopyTo(store="artifacts"),
    )
    file.unlink()
    project = await _original_host(root=tmp_path, maximum=len(_FIRST)).get_project(name="orders")
    (citation,) = receipt.evidence
    entered, release, closed, overlap = Event(), Event(), Event(), Event()

    @contextmanager
    def held(*, root: Path, parts: tuple[str, ...]) -> Generator[BinaryIO]:
        first = not entered.is_set()
        with (root.joinpath(*parts)).open("rb") as source:
            if first:
                entered.set()
                assert release.wait(timeout=20)
            elif not closed.is_set():
                overlap.set()
            yield source
        if first:
            closed.set()

    with monkeypatch.context() as patch:
        patch.setattr("domain_kernel.sources.infrastructure.filesystem_store._read_file", held)
        task = asyncio.create_task(project.get_evidence(evidence=citation))
        try:
            assert await asyncio.to_thread(entered.wait, 10)
            _ = task.cancel()
            await asyncio.sleep(0)
            _ = task.cancel()
            retry = asyncio.create_task(project.get_evidence(evidence=citation))
            await asyncio.sleep(0.25)
            departed = task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            _ = await task
        assert (await retry).excerpt.encode() == _FIRST
    assert closed.is_set()
    assert not departed
    assert not overlap.is_set()
    assert (await project.get_evidence(evidence=citation)).excerpt.encode() == _FIRST
    assert _inventory(root=tmp_path) == (1, 1, 0, 0, 1)


@pytest.mark.parametrize("stage", ["verify", "write"])
async def test_cancelled_archive_operation_drains_before_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    file = tmp_path / "inputs" / "orders.md"
    file.parent.mkdir()
    _ = file.write_bytes(_FIRST)
    initial = await _original_host(root=tmp_path, maximum=len(_FIRST)).create_project(name="orders")
    entered, release, exited = Event(), Event(), Event()
    resolve = PathValidation.relative_parts
    calls: list[str] = []

    def hold(*, path: str, allow_root: bool = False) -> tuple[str, ...]:
        parts = resolve(path=path, allow_root=allow_root)
        if current_thread() is not main_thread() and parts[:1] == ("sources",):
            calls.append(path)
            if len(calls) == (1 if stage == "verify" else 2):
                entered.set()
                assert release.wait(timeout=20)
                exited.set()
        return parts

    async def intake(*, project: dk.Project) -> dk.IngestedSource:
        return await project.ingest_document(
            document=dk.Document(kind=dk.DocumentFormat.MD, path=file.name),
            retain_original=dk.CopyTo(store="artifacts"),
            idempotency_key="archive",
        )

    with monkeypatch.context() as patch:
        patch.setattr(PathValidation, "relative_parts", staticmethod(hold))
        operation = asyncio.create_task(intake(project=initial))
        try:
            assert await asyncio.to_thread(entered.wait, 10)
            _ = operation.cancel()
            await asyncio.sleep(0)
            _ = operation.cancel()
            await asyncio.sleep(0.25)
            departed = operation.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            _ = await operation
        assert await asyncio.to_thread(exited.wait, 10)
    assert not departed
    assert _inventory(root=tmp_path) == (0, 0, 0, 0, 1)
    reopened = await _original_host(root=tmp_path, maximum=len(_FIRST)).get_project(name="orders")
    recovered = await intake(project=reopened)
    assert recovered.retained_original is not None
    archived = tmp_path / ".domain-kernel/artifacts" / recovered.retained_original.artifact.key
    assert archived.read_bytes() == _FIRST
    assert _inventory(root=tmp_path) == (1, 1, 0, 0, 1)
    assert await intake(project=reopened) == recovered


_SECOND_ORDER_PAGE = 8


class _OrderedPages:
    parser_id: str = "ordered-pages"
    parser_version: str = "1"

    def __init__(self) -> None:
        self.observed: list[tuple[int, ...]] = []

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        assert content.byte_length <= limits.max_source_bytes
        assert content.stream.read() == ledger.report_pdf()
        assert isinstance(descriptor, dk.PDF)
        assert descriptor.pages is not None
        order: list[int] = []
        for page in descriptor.pages:
            assert isinstance(page, int)
            order.append(page)
            text = ledger.PAGES[page - 1]
            yield dk.ParsedText(
                text=text, locator=dk.DocumentSpan(page=page, start=0, end=len(text))
            )
        self.observed.append(tuple(order))


def _ordered_client(*, root: Path, parser: _OrderedPages) -> dk.Client:
    return dk.Client(
        actor="clerk",
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            retention=dk.DataRetentionPolicy(extracted_text=False, evidence_excerpts=False),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": parser}),
    )


@pytest.mark.parametrize(
    ("pages", "fingerprint"),
    [
        ((4, 8), "sha256:7f6bd064ab30c9d6f6e68631621fdec9ce3d956c632f351d0fbf6bb520a41298"),
        ((8, 4), "sha256:aed66c24f6f5f27594969dc99a0473e39c142064df95b259533aeea4675c18e5"),
        ((5, 4, 8), "sha256:897529b8a53733100a82397357b4e56a84a50174ec982e76775a4311ba592cab"),
    ],
)
async def test_legacy_pdf_order_preserves_historical_processing_and_replay(
    tmp_path: Path, pages: tuple[int, ...], fingerprint: str
) -> None:
    # Recorded by the earlier source API on the same ledger, parser ID and version.
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "orders.pdf").write_bytes(ledger.report_pdf())
    parser = _OrderedPages()
    project = await _ordered_client(root=tmp_path, parser=parser).create_project(name="orders")
    file = dk.PDF(path="orders.pdf", pages=pages)
    first = await project.ingest_source(source=file, name="orders", idempotency_key="saved")
    assert first.processing_fingerprint == fingerprint
    assert parser.observed == [pages]
    assert (
        tuple(
            entry.locator.page
            for entry in first.evidence
            if isinstance(entry.locator, dk.DocumentSpan)
        )
        == pages
    )
    (second,) = (
        entry
        for entry in first.evidence
        if isinstance(entry.locator, dk.DocumentSpan) and entry.locator.page == _SECOND_ORDER_PAGE
    )
    reopened = await _ordered_client(root=tmp_path, parser=parser).get_project(name="orders")
    hit = await reopened.get_evidence(evidence=second)
    assert hit.evidence == second
    assert hit.excerpt == ledger.DUPLICATE
    assert parser.observed == [pages, pages]
    same = await reopened.ingest_source(source=file, name="orders", idempotency_key="saved")
    assert same == first
    for changed in (pages[::-1], (4, 6)):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await reopened.ingest_source(
                source=dk.PDF(path="orders.pdf", pages=changed),
                name="orders",
                idempotency_key="saved",
            )
    assert parser.observed == [pages, pages]


async def test_legacy_pdf_order_distinguishes_overlapping_batch_requests(tmp_path: Path) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "orders.pdf").write_bytes(ledger.report_pdf())
    parser = _OrderedPages()
    project = await _ordered_client(root=tmp_path, parser=parser).create_project(name="orders")
    with pytest.raises(ValueError, match="equivalent"):
        _ = await project.ingest_sources(
            sources=[
                dk.SourceInput(source=dk.PDF(path="orders.pdf", pages=pages), name="same")
                for pages in ([4, 8], [8, 4])
            ]
        )
    assert not parser.observed
    assert not (await project.list_sources()).items
