"""Independent format bounds, without large allocations or live document services."""

from __future__ import annotations

from io import BytesIO
from zipfile import ZipFile

import pytest

import domain_kernel as dk
from development.public_api import document_ledger as ledger
from domain_kernel.sources.application import document_inputs
from domain_kernel.sources.domain.bounds import BoundExceededError
from domain_kernel.sources.infrastructure import parser_process
from domain_kernel.sources.infrastructure.docling_tables import check_workbook

pytestmark = pytest.mark.integration
_COLUMNS = 16_384
_ROWS = 1_048_576
_LIMITS = dk.ProcessingLimits(
    max_source_bytes=64 * 1024 * 1024,
    max_concurrent_sources=1,
    max_expanded_bytes=256 * 1024 * 1024,
    max_pages=1_000,
    max_table_cells=2_000_000,
)


@pytest.mark.parametrize("margin", [-1, 0, 1])
def test_parser_transport_includes_its_tag(monkeypatch: pytest.MonkeyPatch, margin: int) -> None:
    wire = b"normalized record"
    actual = len(wire) + 1
    monkeypatch.setattr(parser_process, "MAX_REPLY_BYTES", actual - margin)
    if margin <= 0:
        assert parser_process.frame_result(wire=wire) == b"+" + wire
        return
    with pytest.raises(BoundExceededError) as caught:
        _ = parser_process.frame_result(wire=wire)
    assert caught.value.path == "parser.max_result_bytes"
    assert caught.value.observed == actual


@pytest.mark.parametrize("margin", [-1, 0, 1])
@pytest.mark.parametrize("axis", ["rows", "columns"])
def test_workbook_coordinate_caps_without_materializing_the_rectangle(
    *, margin: int, axis: str
) -> None:
    row = _ROWS + margin if axis == "rows" else 1
    column = ("XFC", "XFD", "XFE")[margin + 1] if axis == "columns" else "A"
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData><row r="{row}"><c r="{column}{row}"/></row></sheetData></worksheet>'
    )
    raw = ledger.archive(entries={"xl/worksheets/sheet1.xml": sheet})
    if margin <= 0:
        check_workbook(raw=raw, limits=_LIMITS)
        return
    with pytest.raises(BoundExceededError) as caught:
        check_workbook(raw=raw, limits=_LIMITS)
    assert caught.value.path == f"format.max_{axis}"
    assert caught.value.observed == (_ROWS if axis == "rows" else _COLUMNS) + margin


@pytest.mark.parametrize("margin", [-1, 0, 1])
def test_csv_column_cap(margin: int) -> None:
    count = _COLUMNS + margin
    descriptor = dk.CSV(path="rows.csv")
    raw = (",".join(f"c{index}" for index in range(count)) + "\n").encode()
    if margin <= 0:
        _ = document_inputs.check_payload(descriptor=descriptor, content=raw, limits=_LIMITS)
        return
    with pytest.raises(BoundExceededError) as caught:
        _ = document_inputs.check_payload(descriptor=descriptor, content=raw, limits=_LIMITS)
    assert caught.value.path == "format.max_columns"
    assert caught.value.observed == count


@pytest.mark.parametrize("margin", [-1, 0, 1])
def test_csv_field_ceiling_in_characters(monkeypatch: pytest.MonkeyPatch, margin: int) -> None:
    # Drive the actual CSV engine with a small stand-in for the 2**31 - 1 ceiling.
    cap = 5
    monkeypatch.setattr(document_inputs, "CSV_FIELD_CHARACTERS", cap)
    descriptor = dk.CSV(path="rows.csv")
    raw = ("A\n" + "é" * (cap + margin) + "\n").encode()
    if margin <= 0:
        _ = document_inputs.check_payload(descriptor=descriptor, content=raw, limits=_LIMITS)
        return
    with pytest.raises(BoundExceededError) as caught:
        _ = document_inputs.check_payload(descriptor=descriptor, content=raw, limits=_LIMITS)
    assert caught.value.path == "format.max_field_characters"
    assert caught.value.observed == cap + 1


@pytest.mark.parametrize("margin", [-1, 0, 1])
@pytest.mark.parametrize(
    ("constant", "path"),
    [
        ("ARCHIVE_ENTRIES", "format.max_archive_entries"),
        ("DOCX_MEMBER_BYTES", "format.max_member_bytes"),
        ("DOCX_TOTAL_BYTES", "processing.max_expanded_bytes"),
    ],
)
def test_independent_office_directory_caps(
    monkeypatch: pytest.MonkeyPatch, margin: int, constant: str, path: str
) -> None:
    # Keep the qualified archive intact and move one fixed ceiling around its actual size.
    raw = ledger.order_docx()
    with ZipFile(BytesIO(raw)) as archive:
        sizes = [len(archive.read(entry)) for entry in archive.namelist()]
    actual = {
        "ARCHIVE_ENTRIES": len(sizes),
        "DOCX_MEMBER_BYTES": max(sizes),
        "DOCX_TOTAL_BYTES": sum(sizes),
    }[constant]
    monkeypatch.setattr(document_inputs, constant, actual - margin)
    if margin <= 0:
        document_inputs.check_inventory(kind=dk.DocumentFormat.DOCX, content=raw, limits=_LIMITS)
        return
    with pytest.raises(BoundExceededError) as caught:
        document_inputs.check_inventory(kind=dk.DocumentFormat.DOCX, content=raw, limits=_LIMITS)
    assert caught.value.path == path
    assert caught.value.observed == actual
