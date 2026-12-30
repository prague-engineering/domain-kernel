"""Exercise the public document journey against independent, local source records."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel.configuration import FilesystemReader, Retention
from domain_kernel.sources.application import deadlines
from tests.support.document_parser import TextParser
from tests.support.evidence_reader import OfflineResolver

if TYPE_CHECKING:
    from pathlib import Path


pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_DEFAULT_TIMEOUT = 300
_LONG_TIMEOUT = 600
_ORDER = "Order 27, €420. Order 27, €420."


def _client(*, root: Path, version: str = "1", timeout: int | None = 300) -> dk.Client:
    parser = TextParser()
    parser.parser_version = version
    return dk.Client(
        actor="recorder",
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(parse_timeout_seconds=timeout),
            retention=Retention(extracted_text=True),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"document": parser},
            parsed_source_providers=[
                dk.ParsedSourceProvider(name="ledger", resolver=OfflineResolver())
            ],
        ),
    )


def _authored(*, statement: bool, text: str) -> dk.Statement | dk.ParsedSource:
    if statement:
        return dk.Statement(
            text=text,
            speaker=dk.Person(id=dk.PersonId("clerk"), name="Ava", role="Buyer"),
            context="Invoice review",
            form=dk.StatementForm.QUOTATION,
            intent=dk.StatementIntent.ASSERTION,
        )
    return dk.ParsedSource(
        origin=dk.ParsedSourceOrigin(
            provider="ledger",
            document_id="orders",
            document_revision="1" if text == _ORDER else "2",
            captured_at=datetime(2026, 12, 1, tzinfo=UTC),
        ),
        parts=(dk.ParsedText(text=text, locator=dk.ExternalLocation(key="order-27")),),
    )


@pytest.mark.parametrize("statement", [True, False])
@pytest.mark.parametrize(
    ("name", "display", "expected"),
    [
        ("order-27", None, ("order-27", "order-27")),
        (None, "Order 27", ("order-27", "Order 27")),
        ("order-copy", "Order 27", ("order-copy", "Order 27")),
        ("order-copy", "27", ("order-copy", "27")),
    ],
)
async def test_authored_identity_survives_revision_and_restart(
    tmp_path: Path,
    *,
    statement: bool,
    name: str | None,
    display: str | None,
    expected: tuple[str, str],
) -> None:
    project = await _client(root=tmp_path).create_project(name="orders")
    document = _authored(statement=statement, text=_ORDER)
    with pytest.raises(ValueError, match="display name or an explicit name"):
        _ = await project.ingest_document(document=document)
    with pytest.raises(ValueError, match="explicit name"):
        _ = await project.ingest_document(document=document, display_name="27")
    assert not (await project.list_sources()).items
    first = await project.ingest_document(
        document=document, name=name, display_name=display, idempotency_key="original"
    )
    assert first.revision_id.value == _authored_digest(statement=statement)
    assert first.intake is not None
    (item,) = first.evidence
    assert first.intake.processing == item.processing
    timer = first.intake.limits["processing.parse_timeout_seconds"]
    assert project.inspect_document_limits(document=document)[timer.path] == timer
    assert timer.configured == _DEFAULT_TIMEOUT
    assert timer.state is dk.LimitState.INAPPLICABLE
    assert timer.effective is None
    assert "does not enforce" in timer.explanation
    assert "increase" not in timer.explanation.lower()
    assert first.intake.coverage == (
        dk.CoverageUnit(locator=item.locator, status=dk.CoverageStatus.PROCESSED),
    )
    inspected = await project.get_source(name=expected[0])
    assert (inspected.name, inspected.display_name) == expected
    updated = await project.ingest_document_revision(
        source=inspected, document=_authored(statement=statement, text="Corrected order.")
    )
    assert updated.revision_id != first.revision_id
    reopened = await _client(root=tmp_path).get_project(name="orders")
    current = await reopened.get_source(source_id=first.source_id)
    assert current == replace(inspected, version=2)
    assert updated.source_id == first.source_id
    assert (
        await reopened.ingest_document(
            document=document, name=name, display_name=display, idempotency_key="original"
        )
        == first
    )
    exact = await reopened.get_evidence(evidence=item)
    assert exact.excerpt == _ORDER
    if statement:
        assert isinstance(exact.origin, dk.StatementOrigin)
        assert exact.origin.recorded_by == "recorder"
        assert exact.origin.speaker.role == "Buyer"
        assert item.locator == dk.StatementSpan(start=0, end=len(_ORDER))
    else:
        assert item.locator == dk.ExternalLocation(key="order-27")
    with pytest.raises(dk.StaleStateError):
        _ = await reopened.ingest_document_revision(source=inspected, document=document)
    assert await reopened.get_source(name=expected[0]) == current


def _markdown(*, path: str) -> dk.Document:
    return dk.Document(path=path, kind=dk.DocumentFormat.MD)


@pytest.mark.parametrize("filename", ["2026.md", "订单.md"], ids=["numeric", "unicode"])
async def test_legacy_batch_uses_display_name_when_path_needs_a_key(
    tmp_path: Path, filename: str
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / filename).write_text(_ORDER)
    project = await _client(root=tmp_path).create_project(name="orders")
    file = _markdown(path=filename)
    item = dk.SourceInput(source=file, display_name="Annual order")
    legacy = await project.ingest_sources(sources=[item])
    (success,) = legacy.successes
    reopened = await _client(root=tmp_path).get_project(name="orders")
    source = await reopened.get_source(name="annual-order")
    assert source.id == success.ingested_source.source_id
    assert source.display_name == "Annual order"
    with pytest.raises(ValueError, match="explicit name when the file path"):
        _ = await reopened.ingest_documents(documents=[item])
    chosen = dk.SourceInput(source=file, display_name="Annual order", name="year-2026")
    batch = await reopened.ingest_documents(documents=[chosen])
    (resolved,) = batch.successes
    assert resolved.input.name == "year-2026"
    assert resolved.input.display_name == "Annual order"


@pytest.mark.parametrize("seconds", [_DEFAULT_TIMEOUT, None])
async def test_only_document_operations_advertise_the_parser_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: int | None
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "order.md").write_text(_ORDER)
    file = _markdown(path="order.md")
    client = _client(root=tmp_path, timeout=seconds)
    project = await client.create_project(name="orders")
    setting = "processing.parse_timeout_seconds"
    timer = project.source_limits[setting]
    assert timer == client.inspect_configuration().limits[setting]
    assert setting not in {r.path for r in dk.inspect_limits(operation=project.ingest_sources)}
    for operation in (
        project.ingest_document,
        project.ingest_document_revision,
        project.ingest_documents,
        project.get_evidence,
    ):
        inspected = dk.inspect_limits(operation=operation)[setting]
        assert inspected == replace(timer, operation=operation.__name__)
        assert operation.__name__ in inspected.explanation
    ticks = iter((0, 300_001_000_000))
    monkeypatch.setattr(deadlines, "monotonic_ns", lambda: next(ticks))
    legacy = await project.ingest_sources(sources=[dk.SourceInput(source=file, name="legacy")])
    (result,) = legacy.successes
    assert result.ingested_source.intake is None
    if seconds is None:
        receipt = await project.ingest_document(document=file)
        assert receipt.intake is not None
        assert receipt.intake.limits[setting] == timer
        assert timer.state is dk.LimitState.DISABLED
        assert next(ticks) == 0
    else:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=file)
        assert caught.value.limit == timer
    assert project.inspect_document_limits(document=file)[setting] == timer
    assert "ingest_sources" not in timer.explanation


@pytest.mark.parametrize("slots", [None, 1])
async def test_path_names_order_and_exclusive_folder_selector(
    tmp_path: Path, slots: int | None
) -> None:
    root = tmp_path / "inputs" / "Year 26"
    root.mkdir(parents=True)
    for filename in ("Net.Fees.md", "Alpha.md"):
        _ = (root / filename).write_text(_ORDER)
    client = _client(root=tmp_path)
    project = await client.create_project(name="orders")
    folder = dk.SourceFolder(location=dk.ReaderLocation(reader="inputs", path="Year 26"))
    one = _markdown(path="Year 26/Net.Fees.md")
    with pytest.raises(ValueError, match="exactly one"):
        _ = await project.ingest_documents()
    with pytest.raises(ValueError, match="exactly one"):
        _ = await project.ingest_documents(documents=[one], folder=folder)
    assert not (await project.list_sources()).items
    first = await project.ingest_document(document=one)
    assert first.revision_id.value == "sha256:" + sha256(_ORDER.encode()).hexdigest()
    assert first.intake is not None
    assert first.intake.processing.parser_id == "fixture-prose"
    assert first.intake.processing.parser_version == "1"
    assert first.intake.limits["processing.parse_timeout_seconds"].configured == _DEFAULT_TIMEOUT
    inspected = await project.get_source(name="year-26-net-fees")
    assert inspected.display_name == "Net.Fees"
    with pytest.raises(dk.SourceAlreadyExistsError):
        _ = await project.ingest_document(document=one, display_name="Another label")
    batch = await project.ingest_documents(
        documents=[
            dk.SourceInput(source=one, name="fees"),
            _markdown(path="other.md"),
            dk.SourceInput(
                source=dk.Document(
                    location=dk.ReaderLocation(reader="inputs", path="Year 26/Alpha.md"),
                    kind=dk.DocumentFormat.MD,
                ),
                display_name="27",
            ),
            dk.SourceInput(source=one, name="copy", display_name="A copy"),
        ],
        max_concurrent_sources=slots,
    )
    assert [(item.stage, item.code) for item in batch.failures] == [
        (dk.IngestionStage.INGESTION, "source_not_found")
    ], [(item.code, item.message) for item in batch.failures]
    assert [item.input.name for item in batch.successes] == ["fees", "year-26-alpha", "copy"]
    assert batch.items[1] == batch.failures[0]
    assert [item.input.display_name for item in batch.successes] == ["Net.Fees", "27", "A copy"]
    assert batch.successes[0].ingested_source.processing_fingerprint == first.processing_fingerprint
    scanned = await (await client.create_project(name="folder")).ingest_documents(folder=folder)
    assert not scanned.failures, [(item.code, item.message) for item in scanned.failures]
    assert [item.input.name for item in scanned.successes] == ["year-26-alpha", "year-26-net-fees"]
    _ = (root / "Renamed.md").write_text("New text")
    next_version = await project.ingest_document_revision(
        source=inspected, document=_markdown(path="Year 26/Renamed.md")
    )
    assert next_version.source_id == first.source_id
    with pytest.raises(dk.StaleStateError):
        _ = await project.ingest_document_revision(
            source=inspected, document=_markdown(path="not-present.md")
        )
    reopened = await _client(root=tmp_path).get_project(name="orders")
    assert await reopened.get_source(name=inspected.name) == replace(inspected, version=2)
    assert (await reopened.get_evidence(evidence=first.evidence[0])).excerpt == _ORDER


async def test_changed_parser_or_policy_requires_reacquisition_before_any_read(
    tmp_path: Path,
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    original = root / "orders.md"
    _ = original.write_text(_ORDER)
    document = _markdown(path=original.name)
    project = await _client(root=tmp_path).create_project(name="orders")
    first = await project.ingest_document(document=document, idempotency_key="frozen")
    original.unlink()
    for version, timeout in (("2", 300), ("1", 600), ("1", None)):
        other = await _client(root=tmp_path, version=version, timeout=timeout).get_project(
            name="orders"
        )
        with pytest.raises(dk.IdempotencyConflictError, match="reacquire"):
            _ = await other.ingest_document(document=document, idempotency_key="frozen")
    restored = await _client(root=tmp_path).get_project(name="orders")
    assert await restored.ingest_document(document=document, idempotency_key="frozen") == first
    _ = original.write_text("Corrected order")
    changed = await _client(root=tmp_path, timeout=600).get_project(name="orders")
    revised = await changed.ingest_document_revision(
        source=await changed.get_source(name="orders"), document=document, idempotency_key="fresh"
    )
    assert revised.source_id == first.source_id
    assert revised.revision_id != first.revision_id
    assert revised.intake is not None
    assert revised.intake.limits["processing.parse_timeout_seconds"].effective == _LONG_TIMEOUT


async def test_exact_row_and_cell_coordinates_and_passage_occurrences(tmp_path: Path) -> None:
    project = await _client(root=tmp_path).create_project(name="orders")
    input_text = _authored(statement=False, text=_ORDER)
    assert isinstance(input_text, dk.ParsedSource)
    table = dk.ParsedTable(
        name="orders",
        columns=("Order", "Amount"),
        rows=(("A", "€420"), ("B", "€420")),
        locator=dk.CellRange(sheet="Amounts", cells="Z7:AA9"),
        row_locators=(
            dk.CellRange(sheet="Amounts", cells="Z8:AA8"),
            dk.CellRange(sheet="Amounts", cells="Z9:AA9"),
        ),
    )
    document = dk.ParsedSource(origin=input_text.origin, parts=(*input_text.parts, table))
    captured = await project.ingest_document(document=document, name="orders")
    text, _, first, second = captured.evidence
    assert first.id != second.id
    assert (first.locator, second.locator) == table.row_locators
    new_client = await _client(root=tmp_path).get_project(name="orders")
    exact = await new_client.get_evidence(evidence=text)
    assert exact.occurrences(text="€420") == (10, 26)
    assert exact.occurrences(text="absent") == ()
    with pytest.raises(ValueError, match="nonblank"):
        _ = exact.occurrences(text="")
    for citation, row, order in ((first, 8, "A"), (second, 9, "B")):
        record = await new_client.get_evidence(evidence=citation)
        assert record.cell(locator=dk.CellRange(sheet="Amounts", cells=f"Z{row}")) == order
        assert record.cell(locator=dk.CellRange(sheet="Amounts", cells=f"AA{row}")) == "€420"
    for wrong in (
        dk.CellRange(sheet="Amounts", cells="AA8"),
        dk.CellRange(sheet="Amounts", cells="AB9"),
        dk.CellRange(sheet="Other", cells="AA9"),
        dk.CellRange(sheet="Amounts", cells="Z9:AA9"),
    ):
        with pytest.raises(ValueError, match="cell"):
            _ = record.cell(locator=wrong)


def _authored_digest(*, statement: bool) -> str:
    """Reconstruct the controlled public canonical input without the SDK codec."""
    original: dict[str, object]
    if statement:
        original = {
            "kind": "statement",
            "version": 1,
            "text": _ORDER,
            "stated_at": None,
            "speaker": {"id": "clerk", "name": "Ava", "role": "Buyer"},
            "recorded_by": "recorder",
            "context": "Invoice review",
            "form": "quotation",
            "intent": "assertion",
        }
    else:
        original = {
            "format": "normalized",
            "schema_version": 1,
            "origin": {
                "kind": "supplied",
                "provider": "ledger",
                "document_id": "orders",
                "document_revision": "1",
                "claimed_original_digest": None,
            },
            "parts": [
                {"kind": "text", "locator": {"kind": "external", "key": "order-27"}, "text": _ORDER}
            ],
        }
    wire = json.dumps(original, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + sha256(wire).hexdigest()


async def test_authored_list_is_ordered_attributed_and_individually_guarded(tmp_path: Path) -> None:
    project = await _client(root=tmp_path).create_project(name="orders")
    chosen = [
        dk.SourceInput(source=_authored(statement=statement, text=_ORDER), display_name=display)
        for statement, display in ((True, "Statement A"), (False, "Supplied B"))
    ]
    batch = await project.ingest_documents(documents=chosen)
    assert not batch.failures
    opened = await _client(root=tmp_path).get_project(name="orders")
    for item, statement, name in zip(
        batch.successes, (True, False), ("statement-a", "supplied-b"), strict=True
    ):
        assert item.input.name == name
        receipt = item.ingested_source
        assert receipt.revision_id.value == _authored_digest(statement=statement)
        assert (await opened.get_source(name=name)).id == receipt.source_id
        (citation,) = receipt.evidence
        assert (await opened.get_evidence(evidence=citation)).excerpt == _ORDER


async def test_host_tables_charge_all_cells_and_tables_before_issuance(tmp_path: Path) -> None:
    original = _authored(statement=False, text=_ORDER)
    assert isinstance(original, dk.ParsedSource)
    parts = tuple(
        dk.ParsedTable(
            name=sheet,
            columns=("Order", "Amount"),
            rows=(("B", "€420"),),
            locator=dk.CellRange(sheet=sheet, cells="A1:B2"),
            row_locators=(dk.CellRange(sheet=sheet, cells="A2:B2"),),
        )
        for sheet in ("orders", "copy")
    )
    document = dk.ParsedSource(origin=original.origin, parts=parts)
    for field, charge in (("max_table_cells", 8), ("max_tables", 2)):
        for margin in (-1, 0, 1):
            processing = dk.InMemoryProcessing.model_validate({field: charge + margin})
            client = dk.Client(
                config=dk.ClientConfiguration(base_dir=tmp_path, processing=processing),
                integrations=dk.ClientIntegrations(
                    parsed_source_providers=[
                        dk.ParsedSourceProvider(name="ledger", resolver=OfflineResolver())
                    ]
                ),
            )
            project = await client.create_project(name=f"orders-{charge}-{margin + 1}")
            if margin < 0:
                with pytest.raises(dk.ResourceLimitError) as caught:
                    _ = await project.ingest_document(document=document, name="marked")
                assert (
                    caught.value.limit
                    == project.inspect_document_limits(document=document)[f"processing.{field}"]
                )
                assert caught.value.observed == charge
                assert not (await project.list_sources()).items
            else:
                result = await project.ingest_document(document=document, name="marked")
                assert tuple(c.locator for c in result.evidence) == tuple(
                    item for part in parts for item in (part.locator, *part.row_locators)
                )


@pytest.mark.parametrize("maximum", [4, 5, 6])
async def test_attributed_statement_expansion_counts_utf8_prose_only(
    tmp_path: Path, maximum: int
) -> None:
    project = await dk.Client(
        actor="clerk",
        config=dk.ClientConfiguration(
            base_dir=tmp_path, processing=dk.InMemoryProcessing(max_expanded_bytes=maximum)
        ),
    ).create_project(name="orders")
    document = _authored(statement=True, text="café")
    length = len("café".encode())
    if length > maximum:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=document, name="order")
        assert caught.value.limit is not None
        assert caught.value.limit.path == "processing.max_expanded_bytes"
        assert caught.value.observed == length
        assert not (await project.list_sources()).items
    else:
        receipt = await project.ingest_document(document=document, name="order")
        assert (await project.get_evidence(evidence=receipt.evidence[0])).excerpt == "café"


@pytest.mark.parametrize(("statement", "extract"), [(True, False), (False, True), (False, False)])
@pytest.mark.parametrize("dimension", ["max_expanded_bytes", "max_source_bytes"])
async def test_authored_citations_use_active_canonical_limits(
    tmp_path: Path, dimension: str, *, statement: bool, extract: bool
) -> None:
    text = "café"

    def client(*, maximum: int) -> dk.Client:
        limits = dk.InMemoryProcessing.model_validate({dimension: maximum})
        return dk.Client(
            actor="recorder",
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                processing=limits,
                retention=dk.DataRetentionPolicy.confidential().with_changes(
                    extracted_text=extract, evidence_excerpts=not extract
                ),
            ),
            integrations=dk.ClientIntegrations(
                parsed_source_providers=[
                    dk.ParsedSourceProvider(name="ledger", resolver=OfflineResolver())
                ]
            ),
        )

    project = await client(maximum=4096).create_project(name="orders")
    receipt = await project.ingest_document(
        document=_authored(statement=statement, text=text), name="order"
    )
    size = (
        len(text.encode())
        if statement and dimension == "max_expanded_bytes"
        else receipt.revision.byte_length
    )
    (citation,) = receipt.evidence
    exact = await client(maximum=size).get_project(name="orders")
    assert (await exact.get_evidence(evidence=citation)).excerpt == text
    tight = await client(maximum=size - 1).get_project(name="orders")
    with pytest.raises(dk.ResourceLimitError) as failure:
        _ = await tight.get_evidence(evidence=citation)
    assert failure.value.limit is not None
    assert failure.value.limit.path == f"processing.{dimension}"
    assert failure.value.limit.operation == "get_evidence"
    assert failure.value.limit.effective == size - 1
    assert failure.value.observed == size
    assert (await exact.get_evidence(evidence=citation)).excerpt == text


@pytest.mark.parametrize("dimension", ["max_pages", "max_table_cells"])
async def test_retained_host_excerpt_respects_active_shape(tmp_path: Path, dimension: str) -> None:
    original = _authored(statement=False, text=_ORDER)
    assert isinstance(original, dk.ParsedSource)
    size = 4
    part = (
        dk.ParsedText(text="A", locator=dk.DocumentSpan(page=size, start=0, end=1))
        if dimension == "max_pages"
        else dk.ParsedTable(
            name="orders",
            columns=("Order", "Amount"),
            rows=(("B", "€420"),),
            locator=dk.CellRange(sheet="orders", cells="A1:B2"),
        )
    )

    def host(*, maximum: int) -> dk.Client:
        return dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                processing=dk.InMemoryProcessing.model_validate({dimension: maximum}),
                retention=dk.DataRetentionPolicy.confidential().with_changes(
                    extracted_text=False, evidence_excerpts=True
                ),
            ),
            integrations=dk.ClientIntegrations(
                parsed_source_providers=[
                    dk.ParsedSourceProvider(name="ledger", resolver=OfflineResolver())
                ]
            ),
        )

    project = await host(maximum=size).create_project(name="orders")
    receipt = await project.ingest_document(
        document=dk.ParsedSource(origin=original.origin, parts=(part,)), name="order"
    )
    (citation,) = receipt.evidence
    tight = await host(maximum=size - 1).get_project(name="orders")
    with pytest.raises(dk.ResourceLimitError) as failure:
        _ = await tight.get_evidence(evidence=citation)
    assert (
        failure.value.limit
        == dk.inspect_limits(operation=tight.get_evidence)[f"processing.{dimension}"]
    )
    assert failure.value.observed == size
    reopened = await host(maximum=size).get_project(name="orders")
    assert (await reopened.get_evidence(evidence=citation)).part == part


async def test_batch_preserves_per_item_permission_refusal(tmp_path: Path) -> None:
    class FilesOnly:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return access.category is not dk.DataCategory.STATEMENT

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "legal.md").write_bytes(b"Order")
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path, readers=[dk.FilesystemReader(name="inputs", root="inputs")]
        ),
        integrations=dk.ClientIntegrations(
            data_authority=FilesOnly(), format_parsers={"document": TextParser()}
        ),
    )
    project = await client.create_project(name="orders")
    statement_text = "unretained statement"
    statement = dk.SourceInput(
        source=_authored(statement=True, text=statement_text), name="restricted"
    )
    batch = await project.ingest_documents(
        documents=[statement, _markdown(path="legal.md")], max_concurrent_sources=1
    )
    (failure,) = batch.failures
    (acquired,) = batch.successes
    assert batch.items == (failure, acquired)
    assert failure.code == "retention_denied"
    assert statement_text not in failure.message
    assert acquired.input.name == "legal"
    reopened = await client.get_project(name="orders")
    assert [s.name for s in (await reopened.list_sources()).items] == ["legal"]


@pytest.mark.parametrize("file", [False, True])
@pytest.mark.parametrize(
    ("legacy", "key"),
    [
        (True, "dk-document-entry-order-73"),
        (True, "dk-document-entry-sha256:" + "c" * 64),
        (False, "dk-document-entry-order-73"),
    ],
)
async def test_user_keys_are_distinct_from_manifest_guards(
    tmp_path: Path, key: str, *, legacy: bool, file: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    original = inputs / "ordinary.md"
    _ = original.write_text(_ORDER)
    client = _client(root=tmp_path)
    source = _markdown(path=original.name) if file else _authored(statement=True, text=_ORDER)

    async def capture(*, project: dk.Project) -> dk.IngestedSource:
        if legacy:
            return await project.ingest_source(source=source, name="ordinary", idempotency_key=key)
        return await project.ingest_document(document=source, name="ordinary", idempotency_key=key)

    first = await capture(project=await client.create_project(name="orders"))
    original.unlink()
    assert await capture(project=await client.get_project(name="orders")) == first


@pytest.mark.parametrize(
    "second",
    ["$Z$8:$AA$8", "AA8:AB8", "Z9:AA10", "Z9:AB9", "Z10:AA10", "AA9:Z9"],
)
async def test_authored_rows_must_resolve_to_distinct_cells(tmp_path: Path, second: str) -> None:
    project = await _client(root=tmp_path).create_project(name="orders")
    source = _authored(statement=False, text=_ORDER)
    assert isinstance(source, dk.ParsedSource)
    table = dk.ParsedTable(
        name="orders",
        columns=("Order", "Amount"),
        rows=(("A", "€420"), ("B", "€480")),
        locator=dk.CellRange(sheet="Amounts", cells="Z7:AA9"),
        row_locators=(
            dk.CellRange(sheet="Amounts", cells="Z8:AA8"),
            dk.CellRange(sheet="Amounts", cells=second),
        ),
    )
    document = dk.ParsedSource(origin=source.origin, parts=(table,))
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document(document=document, name="orders")
    assert not (await project.list_sources()).items

    corrected = replace(
        table,
        row_locators=(table.row_locators[0], dk.CellRange(sheet="Amounts", cells="$Z9:AA$9")),
    )
    result = await project.ingest_document(
        document=dk.ParsedSource(origin=source.origin, parts=(corrected,)), name="orders"
    )
    reopened = await _client(root=tmp_path).get_project(name="orders")
    last = await reopened.get_evidence(evidence=result.evidence[-1])
    assert last.cell(locator=dk.CellRange(sheet="Amounts", cells="AA9")) == "€480"


async def test_authored_cell_positions_cannot_overlap_between_tables(tmp_path: Path) -> None:
    project = await _client(root=tmp_path).create_project(name="orders")
    source = _authored(statement=False, text=_ORDER)
    assert isinstance(source, dk.ParsedSource)

    def table(*, name: str, position: str) -> dk.ParsedTable:
        return dk.ParsedTable(
            name=name,
            locator=dk.ExternalLocation(key=name),
            columns=("Order", "Amount"),
            rows=((name, "€420"),),
            row_locators=(dk.CellRange(sheet="Amounts", cells=position),),
        )

    first = table(name="first", position="B7:C7")
    second = table(name="second", position="$C$7:D7")
    good = table(name="separate", position="D7:E7")
    result = await project.ingest_documents(
        documents=[
            dk.SourceInput(
                name=name, source=dk.ParsedSource(origin=source.origin, parts=(first, other))
            )
            for name, other in (("bad", second), ("valid", good))
        ]
    )
    (refusal,) = result.failures
    (success,) = result.successes
    assert refusal.code == "source_read"
    assert result.items == (refusal, success)
    assert [item.name for item in (await project.list_sources()).items] == ["valid"]


async def test_single_cell_alias_cannot_replace_an_existing_order(tmp_path: Path) -> None:
    client = _client(root=tmp_path)
    project = await client.create_project(name="orders")
    source = _authored(statement=False, text=_ORDER)
    assert isinstance(source, dk.ParsedSource)
    first = dk.ParsedTable(
        name="orders",
        columns=("Order",),
        rows=(("A",),),
        locator=dk.CellRange(sheet="Orders", cells="A2"),
    )
    second = replace(
        first, name="other", rows=(("B",),), locator=dk.CellRange(sheet="Other", cells="A2")
    )
    prior = await project.ingest_document(
        document=dk.ParsedSource(origin=source.origin, parts=(first, second)), name="orders"
    )
    current = await project.get_source(source_id=prior.source_id)
    alias = dk.CellRange(sheet="Orders", cells="$A$2:A2")
    for duplicate in (replace(second, locator=alias), dk.ParsedText(text="B", locator=alias)):
        with pytest.raises(dk.SourceReadError):
            _ = await project.ingest_document_revision(
                source=current,
                document=dk.ParsedSource(
                    origin=replace(source.origin, document_revision="2"), parts=(first, duplicate)
                ),
            )
    reopened = await client.get_project(name="orders")
    assert await reopened.get_source(name="orders") == current
    for citation, expected in zip(prior.evidence, ("A", "B"), strict=True):
        record = await reopened.get_evidence(evidence=citation)
        assert isinstance(citation.locator, dk.CellRange)
        assert record.cell(locator=citation.locator) == expected
