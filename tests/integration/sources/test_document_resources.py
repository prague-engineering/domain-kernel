"""Independent per-document byte, page and table controls at the public boundary."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from development.public_api import document_ledger as ledger
from domain_kernel.configuration import FilesystemReader
from tests.support.document_parser import TextParser

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_CAP = 3
_DIMENSIONS = (
    "max_source_bytes",
    "max_expanded_bytes",
    "max_pages",
    "max_table_cells",
    "max_tables",
)


@dataclass(frozen=True, kw_only=True)
class _Meter:
    dimension: str
    count: int
    log: Path
    status: dk.CoverageStatus | None = None
    parser_id: str = "meter"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.ParsedTable | dk.CoverageUnit]:
        assert descriptor.format == "document"
        assert limits.parse_timeout_seconds is None
        raw = content.stream.read()
        _ = self.log.write_text(sha256(raw).hexdigest())
        if self.status is not None:
            yield dk.ParsedText(text="x", locator=dk.DocumentSpan(start=0, end=1))
            yield dk.CoverageUnit(
                locator=dk.DocumentSpan(start=0, end=1, section="€" * self.count),
                status=self.status,
            )
        elif self.dimension in ("max_tables", "max_table_cells"):
            for index in range(self.count if self.dimension == "max_tables" else 1):
                rows = self.count - 1 if self.dimension == "max_table_cells" else 1
                yield dk.ParsedTable(
                    name=f"t{index}",
                    columns=("n",),
                    rows=tuple(("v",) for _ in range(rows)),
                    locator=dk.DocumentSpan(start=index, end=index + 1),
                )
        else:
            amount = self.count if self.dimension == "max_expanded_bytes" else 1
            for index in range(amount):
                yield dk.ParsedText(
                    text="x",
                    locator=dk.DocumentSpan(
                        start=index,
                        end=index + 1,
                        page=self.count if self.dimension == "max_pages" else None,
                        section="€" * self.count
                        if self.dimension == "max_section_characters"
                        else None,
                    ),
                )


@pytest.mark.parametrize("size", [511, 512, 513])
@pytest.mark.parametrize("status", [None, dk.CoverageStatus.UNREADABLE, dk.CoverageStatus.OMITTED])
async def test_exact_section_character_cap(
    tmp_path: Path, size: int, status: dk.CoverageStatus | None
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    _ = (root / "orders.md").write_text("Order")
    parser = _Meter(
        dimension="max_section_characters", count=size, log=tmp_path / "parser", status=status
    )
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(parse_timeout_seconds=None),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"document": parser}),
    ).create_project(name="orders")
    document = dk.Document(kind=dk.DocumentFormat.MD, path="orders.md")
    limit = project.inspect_document_limits(document=document)["format.max_section_characters"]
    cap = 512
    assert limit.effective == cap
    if size > cap:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=document)
        assert caught.value.limit == limit
        assert caught.value.observed == size
        assert limit.explanation in str(caught.value)
    else:
        receipt = await project.ingest_document(document=document)
        position = dk.DocumentSpan(start=0, end=1, section="€" * size)
        assert receipt.intake is not None
        if status is None:
            assert receipt.evidence[0].locator == position
        elif status is dk.CoverageStatus.OMITTED:
            assert receipt.intake.omitted == (position,)
        else:
            assert dk.CoverageUnit(locator=position, status=status) in receipt.intake.coverage


@pytest.mark.parametrize("dimension", _DIMENSIONS)
@pytest.mark.parametrize("count", [_CAP - 1, _CAP, _CAP + 1])
async def test_exact_independent_processing_bounds(
    tmp_path: Path, dimension: str, count: int
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    raw = b"x" * count if dimension == "max_source_bytes" else b"x"
    path = root / "private.md"
    _ = path.write_bytes(raw)
    log = tmp_path / "parser"
    limits = dk.InMemoryProcessing.model_validate({dimension: _CAP, "parse_timeout_seconds": None})
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=limits,
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"document": _Meter(dimension=dimension, count=count, log=log)}
        ),
    ).create_project(name="orders")
    document = dk.Document(path=path.name, kind=dk.DocumentFormat.MD)
    key = f"processing.{dimension}"
    inspected = dk.inspect_limits(operation=project.ingest_document)[key]
    assert inspected.origin is dk.LimitOrigin.PYTHON
    assert inspected.effective == _CAP
    if count > _CAP:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=document)
        failure = caught.value
        assert failure.limit == inspected
        assert failure.observed == count
        path.unlink()
        assert inspected.explanation in str(failure)
        assert "parse_timeout_seconds" not in str(failure)
        assert "private" not in str(failure)
        assert not (await project.list_sources()).items
    else:
        receipt = await project.ingest_document(document=document)
        assert receipt.intake is not None
        path.unlink()
        assert receipt.intake.limits[key] == inspected
        assert receipt.revision_id.value == "sha256:" + sha256(raw).hexdigest()
    if count > _CAP and dimension == "max_source_bytes":
        assert not log.exists()
    else:
        assert log.read_text() == sha256(raw).hexdigest()


@pytest.mark.parametrize("extract", [False, True])
async def test_retained_file_rechecks_physical_page_before_read(
    tmp_path: Path, *, extract: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    path = inputs / "report.md"
    _ = path.write_text("A")

    def client(*, maximum: int) -> dk.Client:
        return dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                readers=[FilesystemReader(name="inputs", root="inputs")],
                processing=dk.InMemoryProcessing(max_pages=maximum, parse_timeout_seconds=None),
                retention=dk.DataRetentionPolicy.confidential().with_changes(
                    extracted_text=extract, evidence_excerpts=not extract
                ),
            ),
            integrations=dk.ClientIntegrations(
                format_parsers={
                    "document": _Meter(dimension="max_pages", count=_CAP, log=tmp_path / "log")
                }
            ),
        )

    project = await client(maximum=_CAP).create_project(name="orders")
    receipt = await project.ingest_document(
        document=dk.Document(path=path.name, kind=dk.DocumentFormat.MD)
    )
    (citation,) = receipt.evidence
    path.unlink()
    tight = await client(maximum=_CAP - 1).get_project(name="orders")
    with pytest.raises(dk.ResourceLimitError) as failure:
        _ = await tight.get_evidence(evidence=citation)
    assert (
        failure.value.limit
        == dk.inspect_limits(operation=tight.get_evidence)["processing.max_pages"]
    )
    assert failure.value.observed == _CAP
    reopened = await client(maximum=_CAP).get_project(name="orders")
    assert (await reopened.get_evidence(evidence=citation)).excerpt == "x"


@pytest.mark.parametrize("count", [_CAP - 1, _CAP, _CAP + 1])
async def test_charge_decoded_markdown_even_if_extension_ignores_it(
    tmp_path: Path, count: int
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    raw = ("é" + "x" * (count - 2)).encode()
    assert len(raw) == count
    _ = (root / "orders.md").write_bytes(raw)
    log = tmp_path / "parser"
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_expanded_bytes=_CAP, parse_timeout_seconds=None),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"document": _Meter(dimension="max_expanded_bytes", count=1, log=log)}
        ),
    )
    project = await client.create_project(name="orders")
    document = dk.Document(kind=dk.DocumentFormat.MD, path="orders.md")
    if count > _CAP:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=document)
        assert (
            caught.value.limit
            == project.inspect_document_limits(document=document)["processing.max_expanded_bytes"]
        )
        assert caught.value.observed == count
        assert not log.exists()
        assert not (await project.list_sources()).items
    else:
        receipt = await project.ingest_document(document=document)
        assert receipt.evidence
        assert log.read_text() == sha256(raw).hexdigest()


async def test_explicit_descriptor_limit_rejects_before_acquisition(tmp_path: Path) -> None:
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path, processing=dk.InMemoryProcessing(max_pages=_CAP)
        )
    ).create_project(name="orders")
    expected = dk.inspect_limits(operation=project.ingest_document)["processing.max_pages"]
    for pages in (
        dk.PageRange(start=1, end=_CAP + 1),
        dk.PageRange(start=_CAP + 1, end=1_000_000_000_000_000_000_000_000_000_000),
    ):
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=dk.PDF(path="absent.pdf", pages=pages))
        assert caught.value.limit == expected
        assert caught.value.observed == pages.end


async def test_inspect_stricter_format_ceiling_without_opening_source(tmp_path: Path) -> None:
    mib = 1024 * 1024
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path, processing=dk.InMemoryProcessing(max_expanded_bytes=600 * mib)
        ),
        integrations=dk.ClientIntegrations(format_parsers={"word": dk.DoclingParser()}),
    ).create_project(name="orders")
    selected = project.inspect_document_limits(document=dk.Word(path="absent.docx"))
    limit = selected["processing.max_expanded_bytes"]
    assert limit.configured == 600 * mib
    assert limit.effective == 512 * mib
    assert limit.controlling == ("format.docx.max_total_bytes",)
    assert "format" in limit.next_action
    assert selected["format.max_member_bytes"].effective == 128 * mib
    entries = 10_000
    assert selected["format.max_archive_entries"].effective == entries


@dataclass(frozen=True, kw_only=True)
class _Interval:
    parser_id: str = "outer-interval"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        assert descriptor.format == "pdf"
        assert limits.max_pages >= 3  # noqa: PLR2004 - Interval ends on page three.
        assert content.stream.read().startswith(b"%PDF-")
        for page, value in ((1, "x"), (2, "yz"), (3, "x")):
            yield dk.ParsedText(
                text=value, locator=dk.DocumentSpan(page=page, start=0, end=len(value))
            )


@pytest.mark.parametrize("maximum", [3, 4, 5])
async def test_budget_counts_discarded_gap_without_releasing_it_as_evidence(
    tmp_path: Path, maximum: int
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "orders.pdf").write_bytes(b"%PDF-1.7\n% recorded\n%%EOF")
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_expanded_bytes=maximum),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": _Interval()}),
    ).create_project(name="orders")
    chosen = dk.PDF(path="orders.pdf", pages=[1, 3])
    amount = len(b"xyzx")
    if amount > maximum:
        with pytest.raises(dk.ResourceLimitError) as caught:
            _ = await project.ingest_document(document=chosen)
        assert caught.value.limit is not None
        assert caught.value.limit.path == "processing.max_expanded_bytes"
        assert caught.value.observed == amount
        assert not (await project.list_sources()).items
    else:
        result = await project.ingest_document(document=chosen)
        assert result.intake is not None
        assert result.intake.selected_pages == (1, 3)
        assert result.intake.omitted == (dk.DocumentSpan(page=2, start=0, end=2),)
        assert tuple(e.locator for e in result.evidence) == tuple(
            dk.DocumentSpan(page=page, start=0, end=1) for page in (1, 3)
        )


async def test_independent_limit_inventory_and_batch_overrides(tmp_path: Path) -> None:
    mib = 1024 * 1024
    expected = {
        "processing.max_source_bytes": (64 * mib, "bytes"),
        "processing.max_expanded_bytes": (256 * mib, "bytes"),
        "processing.max_pages": (1000, "count"),
        "processing.max_table_cells": (1_000_000, "count"),
        "processing.max_tables": (128, "count"),
        "processing.max_concurrent_sources": (2, "count"),
        "processing.parse_timeout_seconds": (300, "seconds"),
        "source_selection.max_files": (1000, "count"),
        "source_selection.max_listing_entries": (10_000, "count"),
        "source_selection.max_listing_depth": (32, "count"),
        "source_selection.listing_timeout_seconds": (60, "seconds"),
    }
    client = dk.Client(config=dk.ClientConfiguration(base_dir=tmp_path))
    project = await client.create_project(name="orders")
    all_settings = client.inspect_configuration().limits
    batch = dk.inspect_limits(operation=project.ingest_documents)
    assert {record.path for record in batch} == set(expected)
    for path, (number, unit) in expected.items():
        for report in (all_settings, batch):
            record = report[path]
            assert record.origin is dk.LimitOrigin.DEFAULT
            assert record.configured == record.effective == number
            assert record.unit == unit
            assert record.controlling == (path,)
            assert all(
                fact in record.explanation
                for fact in (path, str(number), unit, "default", record.next_action)
            )
    overridden = dk.inspect_limits(
        operation=project.ingest_documents, max_files=2, max_concurrent_sources=1
    )
    for path in ("source_selection.max_files", "processing.max_concurrent_sources"):
        ceiling = overridden[path]
        assert ceiling.origin is dk.LimitOrigin.OVERRIDE
        assert ceiling.controlling == (path.split(".")[-1],)
        assert tuple(c.value for c in ceiling.constraints) == (ceiling.effective, expected[path][0])
    files = ("format.max_section_characters", "parser.max_result_bytes")
    common = {files[0]: (512, "characters"), files[1]: (512 * mib, "bytes")}
    archive = {"format.max_archive_entries": (10_000, "count")}
    column = {"format.max_columns": (16_384, "count")}
    for descriptor, specific in (
        (dk.PDF(path="absent.pdf"), {}),
        (dk.Document(path="absent.md", kind=dk.DocumentFormat.MD), {}),
        (dk.Word(path="absent.docx"), {**archive, "format.max_member_bytes": (128 * mib, "bytes")}),
        (
            dk.Excel(path="absent.xlsx"),
            {**archive, **column, "format.max_rows": (1_048_576, "count")},
        ),
        (
            dk.CSV(path="absent.csv"),
            {**column, "format.max_field_characters": (2**31 - 1, "characters")},
        ),
    ):
        profile = project.inspect_document_limits(document=descriptor)
        host = profile["host.parse_timeout_seconds"]
        assert host.state is dk.LimitState.UNKNOWN
        assert host.origin is dk.LimitOrigin.HOST
        observed = {
            item.path: (item.effective, item.unit)
            for item in profile
            if item.origin in (dk.LimitOrigin.PARSER, dk.LimitOrigin.FORMAT)
        }
        assert observed == common | specific
        for path, (value, unit) in observed.items():
            facts = profile[path].explanation
            assert all(word in facts for word in (path, unit, str(value), "format or parser"))


@dataclass(frozen=True, kw_only=True)
class _Coverage:
    parser_id: str = "fixture-coverage"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.CoverageUnit]:
        assert isinstance(descriptor, dk.PDF)
        assert content.byte_length <= limits.max_source_bytes
        one = dk.DocumentSpan(page=1, start=0, end=1)
        yield dk.ParsedText(text="a", locator=one)
        for page, status in enumerate(
            (
                dk.CoverageStatus.EMPTY,
                dk.CoverageStatus.UNSUPPORTED,
                dk.CoverageStatus.UNREADABLE,
                dk.CoverageStatus.DEFERRED,
                dk.CoverageStatus.OMITTED,
            ),
            start=2,
        ):
            yield dk.CoverageUnit(locator=dk.DocumentSpan(page=page, start=0, end=1), status=status)
        if content.stream.read().endswith(b"conflict"):
            yield dk.CoverageUnit(locator=one, status=dk.CoverageStatus.UNREADABLE)


async def test_partial_coverage_survives_reopen_and_contradictions_cannot_replace_it(
    tmp_path: Path,
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    path = inputs / "report.pdf"
    _ = path.write_bytes(b"%PDF-1.7\n% recorded\n%%EOF")
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        readers=[dk.FilesystemReader(name="inputs", root="inputs")],
        retention=dk.DataRetentionPolicy.confidential().with_changes(extracted_text=True),
    )
    adapters = dk.ClientIntegrations(format_parsers={"pdf": _Coverage()})
    project = await dk.Client(config=config, integrations=adapters).create_project(name="orders")
    chosen = dk.PDF(path=path.name, pages=dk.PageRange(start=1, end=5))
    result = await project.ingest_document(document=chosen, idempotency_key="partial")
    assert result.intake is not None
    assert result.intake.selected_pages == (1, 2, 3, 4, 5)
    assert result.intake.omitted == (dk.DocumentSpan(page=6, start=0, end=1),)
    assert {
        item.locator.page: item.status.value
        for item in result.intake.coverage
        if isinstance(item.locator, dk.DocumentSpan)
    } == {1: "processed", 2: "empty", 3: "unsupported", 4: "unreadable", 5: "deferred"}
    (citation,) = result.evidence
    prior = await project.get_source(source_id=result.source_id)
    _ = path.write_bytes(b"%PDF-1.7\n% recorded\n%%EOF\n%conflict")
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document_revision(source=prior, document=chosen)
    reopened = await dk.Client(config=config, integrations=adapters).get_project(name="orders")
    assert await reopened.get_source(source_id=prior.id) == prior
    assert await reopened.ingest_document(document=chosen, idempotency_key="partial") == result
    assert (await reopened.get_evidence(evidence=citation)).excerpt == "a"


class _InconsistentCoverage:
    parser_id: str = "independent-coverage"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.CoverageUnit]:
        assert isinstance(descriptor, dk.PDF)
        assert content.byte_length <= limits.max_source_bytes
        raw = content.stream.read()
        middle, last = 2, 3
        for page in range(1, last + 1):
            position = dk.DocumentSpan(page=page, start=0, end=1)
            if page == last and b"(tail)" in raw:
                yield dk.CoverageUnit(locator=position, status=dk.CoverageStatus.OMITTED)
                continue
            if page == middle:
                if b"(missing)" in raw:
                    continue
                if b"(absent)" in raw:
                    yield dk.CoverageUnit(locator=position, status=dk.CoverageStatus.PROCESSED)
                    continue
                if b"(ambiguous)" in raw:
                    yield dk.CoverageUnit(locator=position, status=dk.CoverageStatus.UNREADABLE)
                    yield dk.CoverageUnit(locator=position, status=dk.CoverageStatus.OMITTED)
                    continue
            yield dk.ParsedText(text="A", locator=position)


@pytest.mark.parametrize("middle", ["missing", "absent", "ambiguous", "tail"])
async def test_bad_coverage_cannot_erase_a_sibling_or_issue_an_empty_success(
    tmp_path: Path, middle: str
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "invalid.pdf").write_bytes(ledger.report_pdf(pages=("A", middle, "A")))
    _ = (inputs / "valid.pdf").write_bytes(ledger.report_pdf(pages=("A", "A", "A")))
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
        ),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": _InconsistentCoverage()}),
    )
    project = await client.create_project(name="orders")
    bad = dk.PDF(path="invalid.pdf")
    outcome = await project.ingest_documents(
        documents=[bad, dk.PDF(path="valid.pdf")], max_concurrent_sources=1
    )
    (failure,) = outcome.failures
    (success,) = outcome.successes
    assert outcome.items == (failure, success)
    assert success.ingested_source.intake is not None
    assert success.ingested_source.intake.selected_pages == (1, 2, 3)
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document(document=bad)
    prior = await project.get_source(name="valid")
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document_revision(source=prior, document=bad)
    reopened = await client.get_project(name="orders")
    assert tuple((await reopened.list_sources()).items) == (prior,)
    assert (
        await reopened.get_evidence(evidence=success.ingested_source.evidence[-1])
    ).excerpt == "A"
    folder = dk.SourceFolder(location=dk.ReaderLocation(reader="inputs", path="."))
    other = await client.create_project(name="folder")
    scanned = await other.ingest_documents(folder=folder)
    assert len(scanned.failures) == len(scanned.successes) == 1
    assert scanned.failures[0].code == failure.code
    assert scanned.successes[0].input.name == "valid"


class _Spans:
    parser_id: str = "scan"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedChunk]:
        assert isinstance(descriptor, dk.PDF)
        assert content.byte_length <= limits.max_source_bytes
        for num, text in ((1, "A"), (2, "gap"), (3, "B"), (3, "B")):
            yield dk.ParsedChunk(text=text, page=num)


async def test_chunks_have_page_relative_offsets_with_gap(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "orders.pdf").write_bytes(ledger.report_pdf(pages=("A", "gap", "B B")))
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path, readers=[dk.FilesystemReader(name="inputs", root="inputs")]
        ),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": _Spans()}),
    )
    project = await client.create_project(name="orders")
    receipt = await project.ingest_document(document=dk.PDF(path="orders.pdf", pages=[1, 3]))
    assert [e.locator for e in receipt.evidence] == [
        dk.DocumentSpan(page=1, start=0, end=1),
        dk.DocumentSpan(page=3, start=0, end=1),
        dk.DocumentSpan(page=3, start=2, end=3),
    ]
    assert receipt.intake is not None
    assert receipt.intake.omitted == (dk.DocumentSpan(page=2, start=0, end=3),)


@dataclass(frozen=True, kw_only=True)
class _RefusingExtension:
    limit: dk.LimitRecord
    observed: float
    parse_timeout_seconds: int | None = None
    parser_id: str = "public-limit"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        assert isinstance(descriptor, dk.Document)
        raw = content.stream.read(size=limits.max_source_bytes)
        if raw == b"prior":
            yield dk.ParsedText(text="prior", locator=dk.DocumentSpan(start=0, end=5))
            return
        assert raw == b"Order"
        raise dk.ResourceLimitError(
            message="Private text and failed filename",
            limit=self.limit,
            observed=self.observed,
        )


@pytest.mark.parametrize(
    ("path", "observed", "ceiling"),
    [
        ("processing.max_table_cells", 4, None),
        ("processing.parse_timeout_seconds", 30.001, None),
        ("processing.parse_timeout_seconds", 10.001, 10),
    ],
)
async def test_extension_preserves_public_limit_without_its_own_message(
    tmp_path: Path, path: str, observed: float, ceiling: int | None
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "order.md").write_text("Order")
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        readers=[FilesystemReader(name="inputs", root="inputs")],
        processing=dk.InMemoryProcessing(max_table_cells=_CAP, parse_timeout_seconds=30),
    )
    reported = dk.Client(config=config).inspect_configuration().limits[path]
    parser = _RefusingExtension(
        limit=replace(
            reported,
            operation="Private method",
            path=path if ceiling is None else "parser.parse_timeout_seconds",
        ),
        observed=observed,
        parse_timeout_seconds=ceiling,
    )
    project = await dk.Client(
        config=config, integrations=dk.ClientIntegrations(format_parsers={"document": parser})
    ).create_project(name="orders")
    file = dk.Document(kind=dk.DocumentFormat.MD, path="order.md")
    with pytest.raises(dk.ResourceLimitError) as single:
        _ = await project.ingest_document(document=file)
    batch = await project.ingest_documents(documents=[file])
    (failure,) = batch.failures
    assert failure.code == "resource_limit"
    assert not (await project.list_sources()).items
    _ = (inputs / "prior.md").write_text("prior")
    previous = await project.ingest_document(
        document=dk.Document(kind=dk.DocumentFormat.MD, path="prior.md")
    )
    source = await project.get_source(source_id=previous.source_id)
    with pytest.raises(dk.ResourceLimitError) as revision:
        _ = await project.ingest_document_revision(source=source, document=file)
    assert await project.get_source(source_id=previous.source_id) == source
    applicable = project.inspect_document_limits(document=file)[path]
    assert applicable.effective == (ceiling if ceiling is not None else reported.configured)
    for error, operation, message in (
        (single.value, "ingest_document", str(single.value)),
        (revision.value, "ingest_document_revision", str(revision.value)),
        (failure, "ingest_documents", failure.message),
    ):
        expected = replace(applicable, operation=operation)
        assert error.limit == expected
        assert error.observed == observed
        assert expected.explanation in message
        assert "Private" not in message
        assert "order.md" not in message


@pytest.mark.parametrize(
    ("path", "observed", "expected"),
    [
        ("Private extension", _CAP, _CAP),
        ("format.max_rows", _CAP, _CAP),
        ("Private extension", float("inf"), None),
        ("Private extension", -1, None),
    ],
)
async def test_extension_cannot_supply_an_inapplicable_or_unknown_limit(
    tmp_path: Path, path: str, observed: float, expected: int | None
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "order.md").write_text("Order")
    config = dk.ClientConfiguration(
        base_dir=tmp_path, readers=[FilesystemReader(name="inputs", root="inputs")]
    )
    reported = dk.Client(config=config).inspect_configuration().limits["processing.max_tables"]
    parser = _RefusingExtension(
        limit=replace(reported, path=path, operation="Private method"), observed=observed
    )
    project = await dk.Client(
        config=config, integrations=dk.ClientIntegrations(format_parsers={"document": parser})
    ).create_project(name="orders")
    file = dk.Document(kind=dk.DocumentFormat.MD, path="order.md")
    with pytest.raises(dk.ResourceLimitError) as caught:
        _ = await project.ingest_document(document=file)
    assert caught.value.limit is None
    assert "Private" not in str(caught.value)
    assert path not in str(caught.value)
    assert caught.value.observed == expected
    assert not (await project.list_sources()).items


class _SelectedPages:
    parser_id: str = "marked-orders"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        assert isinstance(descriptor, dk.PDF)
        assert descriptor.selected_pages(max_pages=limits.max_pages) == (4, 8)
        assert content.stream.read() == ledger.report_pdf()
        for page in (4, 8):
            yield dk.ParsedText(
                text=ledger.DUPLICATE,
                locator=dk.DocumentSpan(page=page, start=0, end=len(ledger.DUPLICATE)),
            )


async def test_selected_only_extension_accounts_for_known_pdf_gaps(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "report.pdf").write_bytes(ledger.report_pdf())
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path, readers=[FilesystemReader(name="inputs", root="inputs")]
        ),
        integrations=dk.ClientIntegrations(format_parsers={"pdf": _SelectedPages()}),
    ).create_project(name="orders")
    chosen = dk.PDF(path="report.pdf", pages=[4, 8])
    receipt = await project.ingest_document(document=chosen)
    assert receipt.intake is not None
    assert receipt.intake.selected_pages == (4, 8)
    assert receipt.intake.omitted == tuple(
        dk.DocumentSpan(page=page, start=0, end=1) for page in (1, 2, 3, 5, 6, 7)
    )
    assert tuple(item.locator for item in receipt.evidence) == tuple(
        dk.DocumentSpan(page=page, start=0, end=len(ledger.DUPLICATE)) for page in (4, 8)
    )


@dataclass(frozen=True, kw_only=True)
class _IntersectingCoverage:
    parser_id: str = "intersecting-units"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.ParsedTable | dk.CoverageUnit]:
        assert content.byte_length <= limits.max_source_bytes
        if isinstance(descriptor, dk.PDF):
            assert content.stream.read() == ledger.report_pdf()
            yield dk.ParsedText(
                text=ledger.DUPLICATE,
                locator=dk.DocumentSpan(page=4, start=0, end=len(ledger.DUPLICATE)),
            )
            yield dk.CoverageUnit(
                locator=dk.DocumentSpan(page=4, start=12, end=16),
                status=dk.CoverageStatus.UNREADABLE,
            )
            return
        assert isinstance(descriptor, dk.CSV)
        assert content.stream.read() == ledger.CSV
        yield dk.ParsedTable(
            name="csv",
            columns=ledger.ROWS[0],
            rows=ledger.ROWS[1:],
            locator=dk.CellRange(sheet="csv", cells="A1:B4"),
            row_locators=tuple(
                dk.CellRange(sheet="csv", cells=f"A{number}:B{number}") for number in (2, 3, 4)
            ),
        )
        yield dk.CoverageUnit(
            locator=dk.CellRange(sheet="csv", cells="$B$3"), status=dk.CoverageStatus.OMITTED
        )


async def test_extension_cannot_cite_an_unavailable_span_or_omitted_cell(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "report.pdf").write_bytes(ledger.report_pdf())
    _ = (inputs / "orders.csv").write_bytes(ledger.CSV)
    _ = (inputs / "valid.md").write_text("Valid")
    extension = _IntersectingCoverage()
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            retention=dk.DataRetentionPolicy.confidential().with_changes(extracted_text=True),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"pdf": extension, "csv": extension, "document": TextParser()}
        ),
    )
    project = await client.create_project(name="orders")
    unreadable = dk.PDF(path="report.pdf", pages=4)
    omitted = dk.CSV(path="orders.csv")
    valid = dk.Document(kind=dk.DocumentFormat.MD, path="valid.md")
    result = await project.ingest_documents(documents=[unreadable, valid, omitted])
    unreadable_item, omitted_item = result.failures
    (saved,) = result.successes
    assert result.items == (unreadable_item, saved, omitted_item)
    prior = await project.get_source(name="valid")
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document_revision(source=prior, document=unreadable)
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document(document=omitted)
    reopened = await client.get_project(name="orders")
    assert tuple((await reopened.list_sources()).items) == (prior,)
    (citation,) = saved.ingested_source.evidence
    assert (await reopened.get_evidence(evidence=citation)).excerpt == "Valid"


@dataclass(frozen=True, kw_only=True)
class _BroadTable:
    """Return all records even when the descriptor selected a strict subset."""

    parser_id: str = "full-table"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedTable | dk.ParsedText | dk.CoverageUnit]:
        if isinstance(descriptor, dk.CSV) and descriptor.header_row == 1:
            assert content.stream.read() == ledger.CSV
            yield dk.ParsedTable(
                name="csv",
                columns=ledger.ROWS[0],
                rows=ledger.ROWS[1:],
                locator=dk.CellRange(sheet="csv", cells="A1:B4"),
                row_locators=tuple(
                    dk.CellRange(sheet="csv", cells=area)
                    for area in ("A2:B2", "A3:B3", "$A$2:$B$2")
                ),
            )
            return
        assert isinstance(descriptor, (dk.CSV, dk.Excel))
        location = descriptor.resolved_location()
        whole = (
            dk.CSV(location=location)
            if isinstance(descriptor, dk.CSV)
            else dk.Excel(location=location)
        )
        yield from dk.DoclingParser().parse(content=content, descriptor=whole, limits=limits)


async def test_extension_cannot_broaden_tabular_selection_or_alias_a_row(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "aliased.csv").write_bytes(ledger.CSV)
    _ = (inputs / "preface.csv").write_bytes(b"Title,Label\nIgnore,0\n" + ledger.CSV)
    _ = (inputs / "workbook.xlsx").write_bytes(ledger.order_xlsx())
    _ = (inputs / "valid.md").write_bytes(b"Passed")
    parser = _BroadTable()
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            retention=dk.DataRetentionPolicy.confidential().with_changes(extracted_text=True),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"csv": parser, "excel": parser, "document": TextParser()}
        ),
    )
    project = await client.create_project(name="orders")
    valid = dk.Document(kind=dk.DocumentFormat.MD, path="valid.md")
    result = await project.ingest_documents(
        documents=[
            dk.CSV(path="aliased.csv"),
            valid,
            dk.CSV(path="preface.csv", header_row=3),
            dk.Excel(path="workbook.xlsx", sheets=["Orders"]),
            dk.SourceInput(source=dk.Excel(path="workbook.xlsx", header_row=2), name="later"),
        ]
    )
    aliases, prefix, sheets, header = result.failures
    (saved,) = result.successes
    assert result.items == (aliases, saved, prefix, sheets, header)
    assert all(failure.code == "source_read" for failure in result.failures)
    prior = await project.get_source(name="valid")
    selected = dk.CSV(path="preface.csv", header_row=3)
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document(document=selected, idempotency_key="exact")
    with pytest.raises(dk.SourceReadError):
        _ = await project.ingest_document_revision(
            source=prior, document=dk.Excel(path="workbook.xlsx", sheets=["Orders"])
        )
    assert tuple((await project.list_sources()).items) == (prior,)
    corrected = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            retention=dk.DataRetentionPolicy.confidential().with_changes(extracted_text=True),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"csv": dk.DoclingParser()}),
    )
    updated = await corrected.get_project(name="orders")
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await updated.ingest_document(document=selected, idempotency_key="exact")
    retry = await updated.ingest_document(document=selected, idempotency_key="corrected")
    assert retry.intake is not None
    assert retry.intake.omitted == (dk.CellRange(sheet="csv", cells="A1:B2"),)
    _ = inputs.rename(tmp_path / "withdrawn")
    fresh = await corrected.get_project(name="orders")
    assert await fresh.ingest_document(document=selected, idempotency_key="corrected") == retry
    record = await fresh.get_evidence(evidence=retry.evidence[1])
    assert record.cell(locator=dk.CellRange(sheet="csv", cells="A5")) == "B"
    assert record.cell(locator=dk.CellRange(sheet="csv", cells="B5")) == "€420"
    (citation,) = saved.ingested_source.evidence
    assert (await fresh.get_evidence(evidence=citation)).excerpt == "Passed"
