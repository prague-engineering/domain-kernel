"""Pin public document intake to independently marked digital source positions."""

from __future__ import annotations

from hashlib import sha256
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from development.public_api import document_ledger as ledger
from domain_kernel._database import SQLiteSettings
from domain_kernel.configuration import FilesystemReader, Retention
from domain_kernel.discovery.application.value_objects.capture_selection import CaptureSelection
from tests.support.evidence_reader import reading
from tests.support.persistence.database_backend import DatabaseBackend

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_ALL = tuple(range(1, 9))
_DISTRACTOR_PAGE = 6
_PAIR = (4, 8)
_RANGE = (4, 5, 6, 7, 8)


def _client(*, root: Path, retain: bool = True, max_pages: int = 8) -> dk.Client:
    parser = dk.DoclingParser.for_discovery(chunking="hierarchical")
    return dk.Client(
        actor="recorder",
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_pages=max_pages),
            retention=Retention(extracted_text=retain),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers=dict.fromkeys(("document", "csv", "pdf", "word", "excel"), parser)
        ),
    )


def _pages(*, receipt: dk.IngestedSource) -> tuple[dk.Evidence, ...]:
    return tuple(
        item
        for item in receipt.evidence
        if isinstance(item.locator, dk.DocumentSpan) and item.locator.section is None
    )


async def _check_pdf(
    *, project: dk.Project, receipt: dk.IngestedSource, expected: tuple[int, ...]
) -> None:
    assert receipt.revision_id.value == "sha256:" + sha256(ledger.report_pdf()).hexdigest()
    info = receipt.intake
    assert info is not None
    assert info.selected_pages == expected
    assert {
        unit.locator.page for unit in info.coverage if isinstance(unit.locator, dk.DocumentSpan)
    } == set(expected)
    assert {item.page for item in info.omitted if isinstance(item, dk.DocumentSpan)} == set(
        _ALL
    ) - set(expected)
    assert all(unit.status is dk.CoverageStatus.PROCESSED for unit in info.coverage)
    citations = _pages(receipt=receipt)
    assert len(citations) == len(expected)
    assert len({citation.id for citation in citations}) == len(expected)
    for page, citation in zip(expected, citations, strict=True):
        text = ledger.PAGES[page - 1]
        assert citation.locator == dk.DocumentSpan(page=page, start=0, end=len(text))
        assert citation.processing == info.processing
        assert (await project.get_evidence(evidence=citation)).excerpt == text
    if _DISTRACTOR_PAGE not in expected:
        for citation in receipt.evidence:
            resolved = await project.get_evidence(evidence=citation)
            assert ledger.DISTRACTOR not in resolved.excerpt


async def test_same_stem_files_need_distinct_lookups_before_first_capture(tmp_path: Path) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "Fees.md").write_bytes(ledger.MARKDOWN)
    _ = (root / "Fees.csv").write_bytes(ledger.CSV)
    project = await _client(root=tmp_path).create_project(name="orders")
    prose = dk.Document(kind=dk.DocumentFormat.MD, path="Fees.md")
    rows = dk.CSV(location=dk.ReaderLocation(reader="inputs", path="Fees.csv"))
    with pytest.raises(dk.SourceAlreadyExistsError):
        _ = await project.ingest_documents(documents=[prose, rows])
    assert not (await project.list_sources()).items
    result = await project.ingest_documents(
        documents=[
            dk.SourceInput(source=prose, name="fees-prose"),
            dk.SourceInput(source=rows, name="fees-rows"),
        ]
    )
    assert not result.failures
    reopened = await _client(root=tmp_path).get_project(name="orders")
    for success, name, content in zip(
        result.successes, ("fees-prose", "fees-rows"), (ledger.MARKDOWN, ledger.CSV), strict=True
    ):
        source = await reopened.get_source(name=name)
        assert source.display_name == "Fees"
        assert source.id == success.ingested_source.source_id
        assert success.ingested_source.revision_id.value == "sha256:" + sha256(content).hexdigest()


async def test_selected_pdf_clips_gaps_and_reopens_second_order(tmp_path: Path) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    raw = ledger.report_pdf()
    _ = (root / "orders.pdf").write_bytes(raw)
    client = _client(root=tmp_path)
    project = await client.create_project(name="orders")
    first = await project.ingest_document(document=dk.PDF(path="orders.pdf", pages=[8, 4]))
    reopened = await _client(root=tmp_path).get_project(name="orders")
    await _check_pdf(project=reopened, receipt=first, expected=_PAIR)
    inspected = await project.get_source(source_id=first.source_id)
    interval = await project.ingest_document_revision(
        source=inspected, document=dk.PDF(path="orders.pdf", pages=dk.PageRange(start=4, end=8))
    )
    assert interval.revision == first.revision
    assert interval.processing_fingerprint != first.processing_fingerprint
    reopened = await _client(root=tmp_path).get_project(name="orders")
    await _check_pdf(project=reopened, receipt=interval, expected=_RANGE)
    await _check_pdf(project=reopened, receipt=first, expected=_PAIR)
    left, right = _pages(receipt=first)
    assert left.id != right.id
    assert (await reopened.get_evidence(evidence=right)).excerpt == ledger.DUPLICATE
    await _eligible_pages(root=tmp_path, receipt=first)


async def _eligible_pages(*, root: Path, receipt: dk.IngestedSource) -> None:
    """Supply this exact capture to the later reader without creating a discovery run."""
    backend = DatabaseBackend(
        config=dk.ClientConfiguration(base_dir=root, retention=Retention(extracted_text=True)),
        settings=SQLiteSettings(path=root / ".domain-kernel/state.sqlite3"),
    )
    selected = CaptureSelection(inspected=receipt, role="reference")
    async with reading(backend=backend, selections=(selected,)) as service:
        result = await dk.EvidenceReader(service=service).page(byte_limit=8192)
        assert result.status is dk.EvidencePageStatus.COMPLETE
        assert receipt.intake is not None
        assert result.coverage == receipt.intake.coverage
        # Delivery sorts by page and section. Intake retains parser order.
        expected = {item.id: item.locator for item in receipt.evidence}
        assert {entry.evidence_id for entry in result.entries} == expected.keys()
        pages: list[int] = []
        assert len({entry.witness_id for entry in result.entries}) == len(receipt.evidence)
        for entry in result.entries:
            assert entry.source_role == "reference"
            assert entry.revision_id == receipt.revision_id
            assert isinstance(entry.part, dk.ParsedText)
            assert isinstance(entry.part.locator, dk.DocumentSpan)
            assert entry.part.locator == expected[entry.evidence_id]
            assert entry.part.locator.page is not None
            pages.append(entry.part.locator.page)
            assert ledger.DISTRACTOR not in entry.part.text
        assert tuple(dict.fromkeys(pages)) == _PAIR
        assert pages == sorted(pages)


@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        ((4, [4], dk.PageRange(start=4, end=4)), (4,)),
        (([8, 4], [4, 8]), _PAIR),
        ((dk.PageRange(start=4, end=8), list(_RANGE)), _RANGE),
        ((None, list(_ALL)), _ALL),
    ],
)
async def test_equivalent_forms_have_one_capture_across_entry_points(
    tmp_path: Path,
    selection: Sequence[int | dk.PageRange | Sequence[int] | None],
    expected: tuple[int, ...],
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "orders.pdf").write_bytes(ledger.report_pdf())
    project = await _client(root=tmp_path).create_project(name="orders")
    descriptors = tuple(dk.PDF(path="orders.pdf", pages=value) for value in selection)
    one = await project.ingest_document(document=descriptors[0])
    inspected = await project.get_source(source_id=one.source_id)
    revised = await project.ingest_document_revision(source=inspected, document=descriptors[1])
    batch = await project.ingest_documents(
        documents=[dk.SourceInput(source=descriptors[-1], name="another")]
    )
    assert not batch.failures
    separate = batch.successes[0].ingested_source
    assert (
        one.processing_fingerprint
        == revised.processing_fingerprint
        == separate.processing_fingerprint
    )
    assert revised.evidence == one.evidence
    assert separate.source_id != one.source_id
    reopened = await _client(root=tmp_path).get_project(name="orders")
    for result in (one, revised, separate):
        await _check_pdf(project=reopened, receipt=result, expected=expected)


def _inputs() -> dict[str, bytes]:
    return {
        "a.md": ledger.MARKDOWN,
        "b.csv": ledger.CSV,
        "c.docx": ledger.order_docx(),
        "d.xlsx": ledger.order_xlsx(),
        "e.pdf": ledger.report_pdf(),
    }


async def _check_file(*, name: str, receipt: dk.IngestedSource, project: dk.Project) -> None:
    info = receipt.intake
    assert info is not None
    assert info.processing.parser_id == "domain-kernel/docling-native-v2"
    assert info.processing.parser_version.endswith("/hierarchical-v1")
    assert receipt.revision_id.value == "sha256:" + sha256(_inputs()[name]).hexdigest()
    assert info.coverage
    assert receipt.normalized_evidence_digest is not None
    if name.endswith(".pdf"):
        await _check_pdf(project=project, receipt=receipt, expected=_ALL)
    elif name.endswith((".csv", ".xlsx")):
        sheet = "csv" if name.endswith(".csv") else "Orders"
        for index, key in enumerate(("A", "B", "C"), start=2):
            citation = receipt.evidence[index - 2]
            assert citation.locator == dk.CellRange(sheet=sheet, cells=f"A{index}:B{index}")
            row = await project.get_evidence(evidence=citation)
            assert row.cell(locator=dk.CellRange(sheet=sheet, cells=f"A{index}")) == key
            assert (
                row.cell(locator=dk.CellRange(sheet=sheet, cells=f"B{index}"))
                == ledger.ROWS[index - 1][1]
            )
    else:
        marked: list[dk.Evidence] = []
        tables: list[dk.ParsedTable] = []
        for citation in receipt.evidence:
            locator = citation.locator
            assert isinstance(locator, dk.DocumentSpan)
            if (locator.section or "").startswith("docling-chunk/"):
                continue
            resolved = await project.get_evidence(evidence=citation)
            if isinstance(resolved.part, dk.ParsedTable):
                tables.append(resolved.part)
            if resolved.excerpt == ledger.DUPLICATE:
                marked.append(citation)
        first, second = marked
        assert first.id != second.id
        # Word starts with the first heading. Markdown starts with "Orders" plus
        # a normalized newline. Both join consecutive paragraphs with one newline.
        start = 0 if name.endswith(".docx") else len("Orders\n")
        size = len(ledger.DUPLICATE)
        for item, offset in ((first, start), (second, start + size + 1)):
            assert isinstance(item.locator, dk.DocumentSpan)
            assert (item.locator.start, item.locator.end) == (offset, offset + size)
        if name.endswith(".docx"):
            (table,) = tables
            assert isinstance(table.locator, dk.DocumentSpan)
            assert table.rows[-3:] == ledger.ROWS[1:]
        else:
            assert not tables


async def test_automatic_folder_matches_the_controlled_ledger(tmp_path: Path) -> None:
    root = tmp_path / "inputs" / "reports"
    root.mkdir(parents=True)
    inputs = _inputs()
    for path, data in reversed(inputs.items()):
        _ = (root / path).write_bytes(data)
    project = await _client(root=tmp_path).create_project(name="orders")
    result = await project.ingest_documents(
        folder=dk.SourceFolder(
            location=dk.ReaderLocation(reader="inputs", path="reports"), idempotency_key="folder"
        )
    )
    assert not result.failures
    assert [s.input.name for s in result.successes] == [
        "reports-a",
        "reports-b",
        "reports-c",
        "reports-d",
        "reports-e",
    ]
    reopened = await _client(root=tmp_path).get_project(name="orders")
    for name, result_item in zip(inputs, result.successes, strict=True):
        await _check_file(name=name, receipt=result_item.ingested_source, project=reopened)


def _descriptor(*, name: str, data: bytes) -> dk.FileDescriptor:
    location = dk.ReaderLocation(reader="inputs", path=name)
    digest = dk.ContentHash(value="sha256:" + sha256(data).hexdigest())
    if name.endswith(".docx"):
        return dk.Word(location=location, expected_hash=digest)
    if name.endswith(".xlsx"):
        return dk.Excel(location=location, expected_hash=digest)
    if name.endswith(".csv"):
        return dk.CSV(location=location, expected_hash=digest)
    if name.endswith(".pdf"):
        return dk.PDF(location=location, expected_hash=digest)
    return dk.Document(location=location, kind=dk.DocumentFormat.MD, expected_hash=digest)


def _replacement(*, name: str) -> bytes:
    if name.endswith(".docx"):
        return ledger.order_docx(text="Order total €480")
    if name.endswith(".xlsx"):
        return ledger.order_xlsx(rows=(*ledger.ROWS[:2], ("B", "€480"), ledger.ROWS[3]))
    if name.endswith(".pdf"):
        return ledger.report_pdf(pages=(*ledger.PAGES[:-1], "Order total €480"))
    return _inputs()[name].replace("€420".encode(), "€480".encode())


@pytest.mark.parametrize("name", tuple(_inputs()))
async def test_real_location_list_and_renamed_revision_reopen_exact_earlier_coordinates(
    tmp_path: Path, name: str
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    original = _inputs()[name]
    _ = (root / name).write_bytes(original)
    project = await _client(root=tmp_path).create_project(name="orders")
    descriptor = _descriptor(name=name, data=original)
    first = await project.ingest_document(document=descriptor, display_name="First report")
    inspected = await project.get_source(source_id=first.source_id)
    assert (inspected.name, inspected.display_name) == (name[0], "First report")
    batch = await project.ingest_documents(
        documents=[
            dk.SourceInput(source=descriptor, name="another", display_name="Copy"),
            dk.SourceInput(source=descriptor, name="independent"),
        ]
    )
    assert not batch.failures
    other, named = batch.successes
    assert (other.input.name, other.input.display_name) == ("another", "Copy")
    assert named.input.display_name == name[0]
    assert first.processing_fingerprint == other.ingested_source.processing_fingerprint
    assert first.intake is not None
    assert other.ingested_source.intake is not None
    assert first.intake.coverage == other.ingested_source.intake.coverage
    replacement = "revised-" + name
    data = _replacement(name=name)
    _ = (root / replacement).write_bytes(data)
    with pytest.raises(dk.SourceRevisionMismatchError):
        _ = await project.ingest_document_revision(
            source=inspected, document=_descriptor(name=replacement, data=original)
        )
    assert await project.get_source(source_id=first.source_id) == inspected
    changed = await project.ingest_document_revision(
        source=inspected, document=_descriptor(name=replacement, data=data)
    )
    assert changed.source_id == first.source_id
    assert changed.revision_id.value == "sha256:" + sha256(data).hexdigest()
    assert {e.id for e in changed.evidence}.isdisjoint(e.id for e in first.evidence)
    with pytest.raises(dk.StaleStateError):
        _ = await project.ingest_document_revision(source=inspected, document=descriptor)
    (root / name).unlink()
    reopened = await _client(root=tmp_path).get_project(name="orders")
    current = await reopened.get_source(name=name[0])
    assert (current.id, current.display_name, current.version) == (
        inspected.id,
        "First report",
        inspected.version + 1,
    )
    for result in (first, other.ingested_source, named.ingested_source):
        await _check_file(name=name, receipt=result, project=reopened)
    exact = [await reopened.get_evidence(evidence=citation) for citation in changed.evidence]
    assert any("€480" in row.excerpt for row in exact)


async def test_exclude_pdf_then_select_pair_once_and_reparse_with_no_retained_text(
    tmp_path: Path,
) -> None:
    reports = tmp_path / "inputs" / "reports"
    reports.mkdir(parents=True)
    _ = (reports / "orders.pdf").write_bytes(ledger.report_pdf())
    _ = (reports / "other.md").write_bytes(ledger.MARKDOWN)
    project = await _client(root=tmp_path, retain=False).create_project(name="orders")
    default = await project.ingest_documents(
        folder=dk.SourceFolder(
            location=dk.ReaderLocation(reader="inputs", path="reports"),
            exclude=["*.pdf"],
            idempotency_key="exclude",
        )
    )
    assert [item.input.name for item in default.successes] == ["reports-other"]
    assert not default.failures
    manual = await project.ingest_documents(
        documents=[dk.PDF(path="reports/orders.pdf", pages=[4, 8])]
    )
    (selected,) = manual.successes
    assert selected.ingested_source.intake is not None
    assert selected.ingested_source.intake.selected_pages == _PAIR
    _, second = _pages(receipt=selected.ingested_source)
    reopened = await _client(root=tmp_path, retain=False).get_project(name="orders")
    assert (await reopened.get_evidence(evidence=second)).excerpt == ledger.DUPLICATE
    _ = (reports / "orders.pdf").write_bytes(_replacement(name="e.pdf"))
    with pytest.raises(dk.SourceRevisionMismatchError):
        _ = await reopened.get_evidence(evidence=second)


async def test_pdf_rejects_nonexistent_physical_page_and_full_over_limit(tmp_path: Path) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "orders.pdf").write_bytes(ledger.report_pdf())
    project = await _client(root=tmp_path, max_pages=10).create_project(name="orders")
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document(document=dk.PDF(path="orders.pdf", pages=[4, 9]))
    assert not (await project.list_sources()).items
    reduced = await _client(root=tmp_path, max_pages=7).get_project(name="orders")
    with pytest.raises(dk.ResourceLimitError) as caught:
        _ = await reduced.ingest_document(document=dk.PDF(path="orders.pdf"))
    assert caught.value.limit is not None
    assert caught.value.limit.path == "processing.max_pages"
    assert caught.value.observed == len(ledger.PAGES)
    assert not (await project.list_sources()).items
    allowed = await reduced.ingest_document(document=dk.PDF(path="orders.pdf", pages=[4, 7]))
    assert allowed.intake is not None
    assert allowed.intake.selected_pages == (4, 7)
    assert dk.ExternalLocation(key="pdf/pages/8-8") in allowed.intake.omitted


@pytest.mark.parametrize("chunks", [False, True])
@pytest.mark.parametrize("margin", [-1, 0, 1])
async def test_native_pdf_counts_text_and_chunks_before_page_selection(
    tmp_path: Path, margin: int, *, chunks: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    original = ledger.report_pdf()
    _ = (inputs / "report.pdf").write_bytes(original)
    # Each ledger page has one paragraph, with one additional copy per native chunk.
    span = sum(len(text.encode()) for text in ledger.PAGES[3:8])
    expected = span * (2 if chunks else 1)
    parser = (
        dk.DoclingParser.for_discovery(chunking="hierarchical") if chunks else dk.DoclingParser()
    )
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_expanded_bytes=expected + margin),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": parser}),
    ).create_project(name="orders")
    chosen = dk.PDF(path="report.pdf", pages=[4, 8])
    if margin < 0:
        with pytest.raises(dk.ResourceLimitError) as refusal:
            _ = await project.ingest_document(document=chosen)
        assert (
            refusal.value.limit
            == project.inspect_document_limits(document=chosen)["processing.max_expanded_bytes"]
        )
        assert refusal.value.observed == expected
        assert not (await project.list_sources()).items
    else:
        result = await project.ingest_document(document=chosen)
        assert result.intake is not None
        assert result.intake.selected_pages == (4, 8)
        assert all(
            isinstance(item.locator, dk.DocumentSpan) and item.locator.page in (4, 8)
            for item in result.evidence
        )
        assert [
            item.locator
            for item in result.evidence
            if isinstance(item.locator, dk.DocumentSpan) and item.locator.section is None
        ] == [dk.DocumentSpan(page=p, start=0, end=len(ledger.DUPLICATE)) for p in (4, 8)]


@pytest.mark.parametrize(("initial", "changed"), [(7, 8), (8, 7)])
async def test_reopen_pdf_after_a_page_cap_change_preserves_exact_capture(
    tmp_path: Path, initial: int, changed: int
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "report.pdf").write_bytes(ledger.report_pdf())
    limited = await _client(root=tmp_path, retain=False, max_pages=initial).create_project(
        name="orders"
    )
    selected = dk.PDF(path="report.pdf", pages=[4, 7])
    original = await limited.ingest_document(document=selected, idempotency_key="earlier")
    assert original.intake is not None
    tail = dk.ExternalLocation(key="pdf/pages/8-8")
    assert (tail in original.intake.omitted) is (initial < len(ledger.PAGES))
    citation, _ = _pages(receipt=original)
    other = await _client(root=tmp_path, retain=False, max_pages=changed).get_project(name="orders")
    assert (await other.get_evidence(evidence=citation)).excerpt == ledger.DUPLICATE
    with pytest.raises(dk.IdempotencyConflictError, match="reacquire"):
        _ = await other.ingest_document(document=selected, idempotency_key="earlier")
    fresh = await other.ingest_document_revision(
        source=await other.get_source(source_id=original.source_id),
        document=selected,
        idempotency_key="again",
    )
    assert fresh.intake is not None
    assert (tail in fresh.intake.omitted) is (changed < len(ledger.PAGES))
    assert fresh.revision == original.revision
    assert fresh.intake.policy_fingerprint != original.intake.policy_fingerprint
    assert fresh.processing_fingerprint == original.processing_fingerprint
    assert fresh.evidence == original.evidence
    assert (await limited.get_evidence(evidence=citation)).excerpt == ledger.DUPLICATE
    strict = await _client(root=tmp_path, retain=False, max_pages=6).get_project(name="orders")
    with pytest.raises(dk.ResourceLimitError) as denied:
        _ = await strict.get_evidence(evidence=citation)
    assert (
        denied.value.limit
        == dk.inspect_limits(operation=strict.get_evidence)["processing.max_pages"]
    )
    assert denied.value.observed == original.intake.selected_pages[-1]
