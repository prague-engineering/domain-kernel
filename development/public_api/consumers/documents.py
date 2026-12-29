"""Verify bounded intake from the documents extra in an isolated installation."""

from __future__ import annotations

import asyncio
import sys
from hashlib import sha256
from pathlib import Path
from typing import assert_type

import domain_kernel as dk

_PAIR = (4, 8)
_MARK = "Order total €420"
_TIMER = "processing.parse_timeout_seconds"


def _client() -> dk.Client:
    parser = dk.DoclingParser.for_discovery(chunking="hierarchical")
    return dk.Client(
        actor="records",
        config=dk.ClientConfiguration(
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(parse_timeout_seconds=600),
            source_selection=dk.SourceSelectionLimits(max_files=5),
            retention=dk.DataRetentionPolicy.confidential().with_changes(extracted_text=True),
            inference=dk.InferencePolicy(offline=True),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers=dict.fromkeys(("document", "pdf", "word", "excel", "csv"), parser)
        ),
    )


def _rows() -> dk.SourceInput:
    return dk.SourceInput(source=dk.CSV(path="rows.csv"), idempotency_key="rows")


def _folder() -> dk.SourceFolder:
    return dk.SourceFolder(
        location=dk.ReaderLocation(reader="inputs", path="."),
        exclude=("*.pdf", "*.csv"),
        idempotency_key="catalog",
    )


async def ingest(*, project: dk.Project) -> None:
    """Capture selected pages, compare a wider range, then resolve repeated values."""
    raw = await asyncio.to_thread(Path("inputs/report.pdf").read_bytes)
    original = dk.ContentHash(value="sha256:" + sha256(raw).hexdigest())
    report = dk.PDF(path="report.pdf", pages=[8, 4], expected_hash=original)
    inspected = assert_type(project.inspect_document_limits(document=report), dk.LimitReport)
    first = assert_type(
        await project.ingest_document(document=report, idempotency_key="selected"),
        dk.IngestedSource,
    )
    info = assert_type(first.intake, dk.DocumentIntake | None)
    if info is None or info.selected_pages != _PAIR or info.limits != inspected:
        raise RuntimeError("The PDF capture lost its selection or effective limits.")
    expected_seconds = 600
    if (
        info.limits[_TIMER].effective != expected_seconds
        or first.revision_id.value != original.value
    ):
        raise RuntimeError("The parser did not use the inspected bytes and timeout.")
    source = await project.get_source(source_id=first.source_id)
    all_five = dk.PageRange(start=4, end=8)
    revised = assert_type(
        await project.ingest_document_revision(
            source=source, document=dk.PDF(path="report.pdf", pages=all_five)
        ),
        dk.IngestedSource,
    )
    if revised.intake is None or revised.intake.selected_pages != (4, 5, 6, 7, 8):
        raise RuntimeError("The interval lost a physical page.")
    if (
        revised.revision != first.revision
        or revised.processing_fingerprint == first.processing_fingerprint
    ):
        raise RuntimeError("Selection and acquisition identity were conflated.")
    ordered = assert_type(
        await project.ingest_documents(
            documents=[
                _rows(),
                dk.SourceInput(source=dk.PDF(path="report.pdf", pages=4), name="four"),
            ]
        ),
        dk.BatchIngestionResult,
    )
    rows, page = ordered.successes
    if page.ingested_source.intake is None or page.ingested_source.intake.selected_pages != (4,):
        raise RuntimeError("Scalar selection was lost.")
    directory = assert_type(
        await project.ingest_documents(folder=_folder()), dk.BatchIngestionResult
    )
    if directory.failures or [item.input.name for item in directory.successes] != [
        "notes",
        "word",
        "workbook",
    ]:
        raise RuntimeError("Unexpected folder inventory.")
    if rows.ingested_source.intake is None or rows.input.idempotency_key != "rows":
        raise RuntimeError("The explicit item lost its intake record or retry key.")


async def _reopen(*, digest: str) -> None:
    if await asyncio.to_thread(Path("inputs").exists):
        raise RuntimeError("Withdraw originals before checking retained citations.")
    reopened = await _client().get_project(name="orders")
    first = await reopened.ingest_document(
        document=dk.PDF(
            path="report.pdf", pages=[4, 8], expected_hash=dk.ContentHash(value=digest)
        ),
        idempotency_key="selected",
    )
    if (
        first.revision_id.value != digest
        or first.intake is None
        or first.intake.selected_pages != _PAIR
    ):
        raise RuntimeError("The first processing was replaced on restart.")
    (rows,) = (await reopened.ingest_documents(documents=[_rows()])).successes
    directory = await reopened.ingest_documents(folder=_folder())
    if directory.failures:
        raise RuntimeError("The folder replay lost a captured selection.")
    target = dk.DocumentSpan(page=8, start=0, end=len(_MARK))
    (citation,) = (item for item in first.evidence if item.locator == target)
    exact = assert_type(await reopened.get_evidence(evidence=citation), dk.EvidenceContent)
    if exact.excerpt != _MARK or exact.occurrences(text="€420") != (12,):
        raise RuntimeError("The second physical page citation was not preserved.")
    for evidence, sheet in (
        (rows.ingested_source.evidence, "csv"),
        (directory.successes[-1].ingested_source.evidence, "Orders"),
    ):
        resolved = await reopened.get_evidence(evidence=evidence[1])
        if resolved.cell(locator=dk.CellRange(sheet=sheet, cells="A3")) != "B" or (
            resolved.cell(locator=dk.CellRange(sheet=sheet, cells="B3")) != "€420"
        ):
            raise RuntimeError("The second order's exact cell was not preserved.")


async def main() -> None:
    """Use only the public SDK and the provisioned controlled files."""
    if len(sys.argv) > 1:
        await _reopen(digest=sys.argv[1])
    else:
        await ingest(project=await _client().create_project(name="orders"))


if __name__ == "__main__":
    asyncio.run(main())
