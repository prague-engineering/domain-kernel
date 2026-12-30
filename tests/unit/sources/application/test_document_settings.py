"""Public document selection and clock settings require exact input types."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

import domain_kernel as dk
from domain_kernel.sources.application import deadlines

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("model", [dk.Document, dk.CSV, dk.Excel, dk.Word, dk.PDF])
def test_each_file_descriptor_needs_one_location(
    model: type[dk.Document | dk.CSV | dk.Excel | dk.Word | dk.PDF],
) -> None:
    options = {"kind": dk.DocumentFormat.MD} if model is dk.Document else {}
    location = dk.ReaderLocation(reader="inputs", path="Reports/Orders.txt")
    for fields in ({}, {"path": location.path, "location": location}):
        with pytest.raises(ValidationError, match="exactly one"):
            _ = model.model_validate({**options, **fields})
    for fields in ({"path": location.path}, {"location": location}):
        assert model.model_validate({**options, **fields}).resolved_location() == location


@pytest.mark.parametrize("seconds", [None, 30, 300, 600])
def test_parse_limit_preserves_default_and_python_origin(seconds: int | None) -> None:
    path = "processing.parse_timeout_seconds"
    default = dk.Client().inspect_configuration().limits[path]
    assert (default.configured, default.origin) == (300, dk.LimitOrigin.DEFAULT)
    assert default.operation == "ingest_document"
    config = dk.ClientConfiguration(processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds))
    report = dk.Client(config=config).inspect_configuration().limits
    timer = report[path]
    assert timer.operation == "ingest_document"
    assert "ingest_sources" not in timer.explanation
    assert timer.origin is dk.LimitOrigin.PYTHON
    assert timer.configured == timer.effective == seconds
    assert timer.unit == "seconds"
    assert timer.state is (dk.LimitState.DISABLED if seconds is None else dk.LimitState.KNOWN)
    assert path in timer.explanation
    assert str(seconds if seconds is not None else "disabled") in timer.explanation
    if seconds is None:
        assert "disabled disabled" not in timer.explanation
        assert "disabled seconds" not in timer.explanation
    assert report["source_selection.listing_timeout_seconds"].effective == 60  # noqa: PLR2004


@pytest.mark.parametrize("literal", ["30", "300", "600", "false", "0", "-1", "1.5", '"300"'])
def test_toml_parse_timeout(tmp_path: Path, literal: str) -> None:
    path = tmp_path / "intake.toml"
    _ = path.write_text(f"[processing]\nparse_timeout_seconds = {literal}\n")
    if literal not in {"30", "300", "600"}:
        with pytest.raises(dk.ConfigurationError):
            _ = dk.Client(config=path)
        return
    record = (
        dk.Client(config=path).inspect_configuration().limits["processing.parse_timeout_seconds"]
    )
    assert record.operation == "ingest_document"
    assert record.origin is dk.LimitOrigin.TOML
    assert record.configured == int(literal)


@pytest.mark.parametrize("bad", [True, False, 0, -1, 0.5, "600"])
def test_processing_limits_reject_invalid_settings(bad: object) -> None:
    defaults = dk.ClientConfiguration()
    for model in (defaults.processing, defaults.source_selection):
        for key in type(model).model_fields:
            if key != "mode":
                with pytest.raises(ValidationError):
                    _ = type(model).model_validate({key: bad})


def test_pdf_selection_keeps_source_order_and_normalizes_document_pages() -> None:
    assert dk.PDF(path="one.pdf", pages=4).pages == (4,)
    assert dk.PDF(path="all.pdf").pages is None
    original = [8, 4]
    selection = dk.PDF(path="two.pdf", pages=original)
    original.clear()
    assert selection.selected_pages(max_pages=8) == (4, 8)
    assert selection.pages == (8, 4)
    assert dk.PDF.model_validate_json(selection.model_dump_json()).pages == (8, 4)
    with pytest.raises(dk.ResourceLimitError):
        _ = selection.selected_pages(max_pages=7)
    interval = dk.PageRange(start=4, end=8)
    pdf = dk.PDF(path="five.pdf", pages=interval)
    assert dk.PDF.model_validate_json(pdf.model_dump_json()) == pdf


@pytest.mark.parametrize(
    "bad", [True, 0, -1, "4", 1.0, [], [1, 1], [1, False], [None], [0, 4], {1, 2}]
)
def test_pdf_rejects_malformed_pages(bad: object) -> None:
    with pytest.raises(ValidationError):
        _ = dk.PDF.model_validate({"path": "bad.pdf", "pages": bad})


def test_reject_ambiguous_intervals_before_expansion() -> None:
    for start, end in ((0, 1), (8, 4), (True, 2), (1, 1.0), ("4", 8)):
        with pytest.raises(ValidationError):
            _ = dk.PageRange.model_validate({"start": start, "end": end})
    interval = dk.PageRange(start=4, end=2**60)
    for conflict in (5, interval, dk.PageRange(start=3, end=4), dk.PageRange(start=6, end=8)):
        with pytest.raises(ValueError, match="overlap"):
            _ = dk.PDF(path="input.pdf", pages=[interval, conflict])


def test_pdf_page_bounds_precede_expansion() -> None:
    pages = dk.PDF(path="file.pdf", pages=[9, dk.PageRange(start=4, end=6), 1])
    assert pages.selected_pages(max_pages=9) == (1, 4, 5, 6, 9)
    with pytest.raises(dk.ResourceLimitError):
        _ = dk.PDF(path="file.pdf", pages=dk.PageRange(start=1, end=2**60)).selected_pages(
            max_pages=1000
        )


def test_lazy_integer_sequences_check_final_position_before_allocation() -> None:
    huge = 1_000_000_000_000_000_000_000_000_000_000
    for inputs in (range(huge, 0, -1), range(1, huge, 2), range(huge, 0, -3)):
        requested = dk.PDF(path="orders.pdf", pages=inputs)
        with pytest.raises(dk.ResourceLimitError):
            _ = requested.selected_pages(max_pages=1000)
    for inputs in (range(8, 3, -2), range(4, 9, 2)):
        requested = dk.PDF(path="orders.pdf", pages=inputs)
        assert requested.selected_pages(max_pages=8) == (4, 6, 8)
        restored = dk.PDF.model_validate_json(requested.model_dump_json())
        assert restored.selected_pages(max_pages=8) == (4, 6, 8)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "setting", ["processing.parse_timeout_seconds", "source_selection.listing_timeout_seconds"]
)
@pytest.mark.parametrize("delta_ms", [-1, 0, 1])
async def test_completed_work_excludes_time_until_supervisor_resumes(
    monkeypatch: pytest.MonkeyPatch, setting: str, delta_ms: int
) -> None:
    limit = dk.Client().inspect_configuration().limits[setting]
    assert isinstance(limit.effective, int)
    completion = limit.effective * 1_000 + delta_ms
    elapsed = 0
    delivered: list[int] = []

    def third_party_delay() -> None:
        nonlocal elapsed
        delivered.append(elapsed)
        elapsed += 5

    async def finish() -> str:
        nonlocal elapsed
        elapsed = completion
        _ = asyncio.get_running_loop().call_soon(third_party_delay)
        return "ready"

    monkeypatch.setattr(deadlines, "monotonic_ns", lambda: elapsed * 1_000_000)
    if delta_ms > 0:
        with pytest.raises(dk.ResourceLimitError) as refusal:
            _ = await deadlines.supervise(limit=limit, work=finish())
        assert refusal.value.observed == completion / 1_000
    else:
        assert await deadlines.supervise(limit=limit, work=finish()) == "ready"
    assert delivered == [completion]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "setting", ["processing.parse_timeout_seconds", "source_selection.listing_timeout_seconds"]
)
async def test_large_admitted_clock_preserves_integer_seconds(setting: str) -> None:
    # Larger than a floating-point event loop delay. Only the scheduled wait needs a bound.
    seconds = 10**310
    client = dk.Client(
        config=dk.ClientConfiguration(
            processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds),
            source_selection=dk.SourceSelectionLimits(listing_timeout_seconds=seconds),
        )
    )
    limit = client.inspect_configuration().limits[setting]
    assert limit.configured == limit.effective == seconds

    async def finish() -> str:
        await asyncio.sleep(0)
        return "ready"

    assert await deadlines.supervise(limit=limit, work=finish()) == "ready"
