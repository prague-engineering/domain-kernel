"""Verify the independently marked Office inventory before conversion."""

from __future__ import annotations

import sys
from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

import domain_kernel as dk
from development.public_api import document_ledger as ledger
from domain_kernel.configuration import FilesystemReader

if TYPE_CHECKING:
    from pathlib import Path
    from zipfile import ZipInfo

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]


def _client(*, root: Path, processing: dk.InMemoryProcessing) -> dk.Client:
    reader = FilesystemReader(name="inputs", root="inputs")
    (root / "inputs").mkdir(exist_ok=True)
    return dk.Client(
        config=dk.ClientConfiguration(base_dir=root, readers=[reader], processing=processing),
        integrations=dk.ClientIntegrations(
            format_parsers=dict.fromkeys(("word", "excel", "csv", "document"), dk.DoclingParser())
        ),
    )


async def _project(*, root: Path, processing: dk.InMemoryProcessing) -> dk.Project:
    return await _client(root=root, processing=processing).create_project(name="orders")


def _entries(*, excel: bool) -> dict[str, bytes]:
    raw = ledger.order_xlsx() if excel else ledger.order_docx()
    with ZipFile(BytesIO(raw)) as archive:
        return {key: archive.read(key) for key in archive.namelist()}


@pytest.mark.parametrize("excel", [False, True])
async def test_reject_unapproved_member_before_opening_any_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, excel: bool
) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing())
    source = dk.Excel(path="orders.xlsx") if excel else dk.Word(path="orders.docx")
    parts = _entries(excel=excel)
    root = "xl" if excel else "word"
    path = tmp_path / "inputs" / source.resolved_location().path
    _ = path.write_bytes(ledger.archive(entries=parts))
    admitted = await project.ingest_document(document=source)
    inspected = await project.get_source(source_id=admitted.source_id)
    opened: list[str] = []

    def observe_open(
        _archive: ZipFile, name: str | ZipInfo, *_args: object, **_kwargs: object
    ) -> None:
        opened.append(name if isinstance(name, str) else name.filename)
        raise AssertionError("inventory must be decided before payload access")

    cases = (
        f"{root}/embeddings/unapproved.bin",
        f"{root}/other.xml",
        f"{root}/nested.zip",
        f"{root}/../data.xml",
        f"{root}/vbaProject.bin",
    )
    archives = [
        ledger.archive(entries={**parts, name: b"controlled unopened marker"}) for name in cases
    ]
    monkeypatch.setattr(ZipFile, "open", observe_open)
    for raw in archives:
        _ = path.write_bytes(raw)
        with pytest.raises(dk.SourceReadError, match="approved"):
            _ = await project.ingest_document_revision(source=inspected, document=source)
    _ = path.write_bytes(b"malformed")
    with pytest.raises(dk.SourceReadError, match="container"):
        _ = await project.ingest_document_revision(source=inspected, document=source)
    assert not opened
    assert await project.get_source(source_id=admitted.source_id) == inspected


@pytest.mark.parametrize("excel", [False, True])
async def test_reject_nonlocal_relationship_and_invalid_xml(tmp_path: Path, *, excel: bool) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing())
    source = dk.Excel(path="orders.xlsx") if excel else dk.Word(path="orders.docx")
    parts = _entries(excel=excel)
    path = tmp_path / "inputs" / source.resolved_location().path
    for target in (b'TargetMode="External" Target=', b"Invalid="):
        changed = parts["_rels/.rels"].replace(b"Target=", target)
        _ = path.write_bytes(ledger.archive(entries={**parts, "_rels/.rels": changed}))
        with pytest.raises(dk.SourceReadError):
            _ = await project.ingest_document(document=source)
    assert not (await project.list_sources()).items


@pytest.mark.parametrize("excel", [False, True])
@pytest.mark.parametrize("margin", [-1, 0, 1])
async def test_measure_expansion_independently(tmp_path: Path, margin: int, *, excel: bool) -> None:
    parts = _entries(excel=excel)
    size = sum(map(len, parts.values()))
    project = await _project(
        root=tmp_path, processing=dk.InMemoryProcessing(max_expanded_bytes=size + margin)
    )
    source = dk.Excel(path="orders.xlsx") if excel else dk.Word(path="orders.docx")
    path = tmp_path / "inputs" / source.resolved_location().path
    _ = path.write_bytes(ledger.archive(entries=parts))
    if margin < 0:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=source)
        limit = project.inspect_document_limits(document=source)["processing.max_expanded_bytes"]
        assert caught.value.limit == limit
        assert caught.value.observed == size
        assert not (await project.list_sources()).items
    else:
        receipt = await project.ingest_document(document=source)
        assert receipt.intake is not None
        assert receipt.intake.limits["processing.max_expanded_bytes"].effective == size + margin


async def test_refuse_unsupported_encoding_and_family(tmp_path: Path) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing())
    _ = (tmp_path / "inputs" / "orders.md").write_bytes(b"unsupported\xff")
    _ = (tmp_path / "inputs" / "orders.csv").write_bytes(b"Amount\n\xff\n")
    for descriptor in (
        dk.Document(path="orders.md", kind=dk.DocumentFormat.MD),
        dk.CSV(path="orders.csv"),
        dk.CSV(path="orders.csv", encoding="latin1"),
        dk.Document(path="orders.html", kind=dk.DocumentFormat.HTML),
    ):
        with pytest.raises(dk.SourceReadError, match=r"UTF-8|format"):
            _ = await project.ingest_document(document=descriptor)
    assert not (await project.list_sources()).items


async def test_explain_omitted_header_prefix_unselected_sheet_and_blank_row(tmp_path: Path) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing())
    parts = _entries(excel=True)
    sheet = "xl/worksheets/sheet1.xml"
    # Physically remove row 3. Preserve row 4 and its original coordinates.
    data = parts[sheet]
    parts[sheet] = data[: data.index(b'<row r="3"')] + data[data.index(b'<row r="4"') :]
    _ = (tmp_path / "inputs" / "orders.xlsx").write_bytes(ledger.archive(entries=parts))
    result = await project.ingest_document(document=dk.Excel(path="orders.xlsx", sheets=["Orders"]))
    assert result.intake is not None
    assert result.intake.omitted == (dk.CellRange(sheet="Notes", cells="A1:B2"),)
    assert (
        dk.CoverageUnit(
            locator=dk.CellRange(sheet="Orders", cells="A3:B3"), status=dk.CoverageStatus.EMPTY
        )
        in result.intake.coverage
    )
    assert [citation.locator for citation in result.evidence] == [
        dk.CellRange(sheet="Orders", cells="A2:B2"),
        dk.CellRange(sheet="Orders", cells="A4:B4"),
    ]
    _ = (tmp_path / "inputs" / "extra.csv").write_bytes(b"Title,Code\n" + ledger.CSV)
    selected = await project.ingest_document(document=dk.CSV(path="extra.csv", header_row=2))
    assert selected.intake is not None
    assert selected.intake.omitted == (dk.CellRange(sheet="csv", cells="A1:B1"),)
    assert selected.evidence[1].locator == dk.CellRange(sheet="csv", cells="A4:B4")


@pytest.mark.parametrize(
    ("source", "original", "cells"),
    [
        (dk.CSV(path="orders.csv"), ledger.CSV, 8),
        (dk.Word(path="orders.docx"), ledger.order_docx(), 8),
        (dk.Excel(path="orders.xlsx", sheets=["Orders"]), ledger.order_xlsx(), 12),
    ],
)
@pytest.mark.parametrize("margin", [-1, 0, 1])
async def test_cells_including_header_and_scanned_sheets(
    tmp_path: Path, source: dk.FileDescriptor, original: bytes, cells: int, margin: int
) -> None:
    project = await _project(
        root=tmp_path, processing=dk.InMemoryProcessing(max_table_cells=cells + margin)
    )
    _ = (tmp_path / "inputs" / source.resolved_location().path).write_bytes(original)
    if margin < 0:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=source)
        assert (
            caught.value.limit
            == project.inspect_document_limits(document=source)["processing.max_table_cells"]
        )
        assert caught.value.observed == cells
        assert not (await project.list_sources()).items
    else:
        receipt = await project.ingest_document(document=source)
        assert receipt.evidence


async def test_charge_decoded_csv_without_synthetic_parser_directive(tmp_path: Path) -> None:
    size = len(ledger.CSV)
    project = await _project(
        root=tmp_path, processing=dk.InMemoryProcessing(max_expanded_bytes=size)
    )
    path = tmp_path / "inputs" / "amounts.csv"
    _ = path.write_bytes(ledger.CSV)
    receipt = await project.ingest_document(document=dk.CSV(path=path.name))
    _ = path.write_bytes(ledger.CSV + b"\n")
    with pytest.raises(dk.ResourceLimitError) as caught:
        _ = await project.ingest_document_revision(
            source=await project.get_source(source_id=receipt.source_id),
            document=dk.CSV(path=path.name),
        )
    assert caught.value.observed == size + 1
    assert caught.value.limit is not None
    assert caught.value.limit.path == "processing.max_expanded_bytes"


@pytest.mark.parametrize(
    ("cap", "row", "dimension"),
    [(2_000_000, 1_048_577, "format.max_rows"), (12, 13, "processing.max_table_cells")],
)
async def test_excel_header_beyond_the_applicable_bound(
    tmp_path: Path, cap: int, row: int, dimension: str
) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing(max_table_cells=cap))
    _ = (tmp_path / "inputs" / "orders.xlsx").write_bytes(ledger.order_xlsx())
    descriptor = dk.Excel(path="orders.xlsx", header_row=row)
    expected = project.inspect_document_limits(document=descriptor)[dimension]
    with pytest.raises(dk.ResourceLimitError) as failure:
        _ = await project.ingest_document(document=descriptor)
    assert failure.value.limit == expected
    assert failure.value.observed == row
    assert not (await project.list_sources()).items


@pytest.mark.parametrize(
    ("preamble", "header", "omitted"),
    [
        (b"Label,Context,Third\n", 2, ("A1:C1",)),
        (b"Label\n", 2, ("A1",)),
        (b"First\nSecond\nLonger,Title,Here\n", 4, ("A1:A2", "A3:C3")),
        (b'"Title\ncontinued",Context,Third\n', 2, ("A1:C1",)),
        (b"Label,Context\n", 2, ("A1:B1",)),
    ],
)
async def test_csv_omissions_follow_actual_record_widths(
    tmp_path: Path,
    preamble: bytes,
    header: int,
    omitted: tuple[str, ...],
) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing())
    source = dk.CSV(path="report.csv", header_row=header)
    _ = (tmp_path / "inputs" / "report.csv").write_bytes(preamble + ledger.CSV)
    result = await project.ingest_document(document=source, idempotency_key="saved")
    assert result.intake is not None
    assert result.intake.omitted == tuple(
        dk.CellRange(sheet="csv", cells=address) for address in omitted
    )
    assert result.evidence[1].locator == dk.CellRange(
        sheet="csv", cells=f"A{header + 2}:B{header + 2}"
    )
    (tmp_path / "inputs" / "report.csv").unlink()
    reopened = await _client(root=tmp_path, processing=dk.InMemoryProcessing()).get_project(
        name="orders"
    )
    assert await reopened.ingest_document(document=source, idempotency_key="saved") == result


@pytest.mark.parametrize("maximum", [sys.maxsize - 1, sys.maxsize, sys.maxsize + 1])
async def test_positive_source_ceiling_does_not_determine_read_allocation(
    tmp_path: Path, maximum: int
) -> None:
    processing = dk.InMemoryProcessing(max_source_bytes=maximum)
    project = await _project(root=tmp_path, processing=processing)
    _ = (tmp_path / "inputs" / "notes.md").write_bytes(b"Depot\n")
    source = dk.Document(path="notes.md", kind=dk.DocumentFormat.MD)
    result = await project.ingest_document(document=source, idempotency_key="notes")
    assert result.intake is not None
    assert result.intake.limits["processing.max_source_bytes"].effective == maximum
    batch = await project.ingest_documents(
        documents=[dk.SourceInput(source=source, name=name) for name in ("first", "second")]
    )
    assert not batch.failures
    assert [entry.input.name for entry in batch.successes] == ["first", "second"]
    assert all(entry.ingested_source.revision_id == result.revision_id for entry in batch.successes)
    fresh = await _client(root=tmp_path, processing=processing).get_project(name="orders")
    (citation,) = result.evidence
    assert (await fresh.get_evidence(evidence=citation)).excerpt == "Depot"
    (tmp_path / "inputs" / "notes.md").unlink()
    assert await fresh.ingest_document(document=source, idempotency_key="notes") == result


async def test_docling_charges_selected_worksheets_to_the_page_ceiling(tmp_path: Path) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing(max_pages=1))
    _ = (tmp_path / "inputs" / "book.xlsx").write_bytes(ledger.order_xlsx())
    descriptor = dk.Excel(path="book.xlsx")
    expected = project.inspect_document_limits(document=descriptor)["processing.max_pages"]
    with pytest.raises(dk.ResourceLimitError) as error:
        _ = await project.ingest_document(document=descriptor)
    assert error.value.limit == expected
    assert error.value.observed == len(("Orders", "Notes"))
    assert "worksheets" in str(error.value)
    first = await project.ingest_document(
        document=dk.Excel(path="book.xlsx", sheets=["Orders"]), name="first"
    )
    assert first.intake is not None
    assert first.intake.omitted == (dk.CellRange(sheet="Notes", cells="A1:B2"),)
    selected = await project.ingest_document(document=dk.Excel(path="book.xlsx", sheets=["Notes"]))
    assert selected.intake is not None
    assert selected.intake.omitted == (dk.CellRange(sheet="Orders", cells="A1:B4"),)
    assert tuple(item.locator for item in selected.evidence) == (
        dk.CellRange(sheet="Notes", cells="A2:B2"),
    )


@pytest.mark.parametrize("maximum", [2, 3])
async def test_all_worksheets_fit_inclusive_page_ceiling(tmp_path: Path, maximum: int) -> None:
    project = await _project(root=tmp_path, processing=dk.InMemoryProcessing(max_pages=maximum))
    _ = (tmp_path / "inputs" / "book.xlsx").write_bytes(ledger.order_xlsx())
    result = await project.ingest_document(document=dk.Excel(path="book.xlsx"))
    assert result.intake is not None
    assert not result.intake.omitted
    assert {
        item.locator.sheet for item in result.evidence if isinstance(item.locator, dk.CellRange)
    } == {"Notes", "Orders"}
