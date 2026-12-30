"""Bound parser output and keep exact source citations separate from derived metadata."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from time import perf_counter
from typing import TYPE_CHECKING, Literal

from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.application.contracts import PDF, document_kind
from domain_kernel.sources.application.deadlines import run_blocking
from domain_kernel.sources.application.parsed_sources import (
    part_at,
    resolve_excerpt,
    resolved_content,
)
from domain_kernel.sources.application.ports import ParsedChunk
from domain_kernel.sources.domain.bounds import SECTION_CHARACTERS, BoundExceededError, check_bound
from domain_kernel.sources.domain.coverage import CoverageStatus, CoverageUnit
from domain_kernel.sources.domain.document_formats import DocumentFormat
from domain_kernel.sources.domain.errors.source_revision_mismatch_error import (
    SourceRevisionMismatchError,
)
from domain_kernel.sources.domain.identifiers.evidence_id import EvidenceId
from domain_kernel.sources.domain.models import (
    Evidence,
    RetainedDocument,
    RetainedExcerpt,
    SourceProfile,
)
from domain_kernel.sources.domain.normalized_budget import NormalizedBudget
from domain_kernel.sources.domain.parsed import CellRange, DocumentSpan, ParsedTable, ParsedText
from domain_kernel.sources.domain.tables import profile_table

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from domain_kernel.sources.application.contracts import FileDescriptor
    from domain_kernel.sources.application.ports import AcquiredSource, FormatParser
    from domain_kernel.sources.domain.models import (
        EvidenceContent,
        ProcessingLimits,
        ProcessingRecord,
    )
    from domain_kernel.sources.domain.parsed import EvidenceLocator


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class FileParsing:
    """Bounded detached output of one parser invocation."""

    pages: int | None
    sections: tuple[str, ...]
    tables: tuple[ParsedTable, ...]
    texts: tuple[ParsedText, ...]
    coverage: tuple[CoverageUnit, ...]
    omitted: tuple[EvidenceLocator, ...] = ()

    def capture_fingerprint(self, *, configuration_fingerprint: str) -> str:
        """Give interrupted captures an identity distinct from a complete reprocessing."""
        deferred = tuple(unit for unit in self.coverage if unit.status is CoverageStatus.DEFERRED)
        if not deferred:
            return configuration_fingerprint
        return Hashing.hash_json(
            value=(
                "deferred-source-capture-v1",
                configuration_fingerprint,
                RecordCodec.to_value(value=deferred),
                tuple(
                    Hashing.hash_json(value=RecordCodec.to_value(value=part)).value
                    for part in (*self.texts, *self.tables)
                ),
            )
        ).value

    def capture(
        self, *, processing: ProcessingRecord, descriptor: FileDescriptor
    ) -> tuple[SourceProfile, tuple[Evidence, ...]]:
        """Store the coverage inventory and exact citations for the selected content."""
        if self.tables or self.texts:
            processing = replace(
                processing,
                parser_options=descriptor.model_dump_json(
                    exclude={"path", "location", "expected_hash"}
                ),
            )
        profile = SourceProfile(
            source=processing.source,
            processing=processing,
            page_count=self.pages,
            sections=self.sections,
            tables=tuple(
                profile_table(
                    table=table,
                    text_scalars=document_kind(descriptor=descriptor) is DocumentFormat.CSV,
                )
                for table in self.tables
            ),
            coverage=self.coverage,
        )
        locators = [part.locator for part in self.texts]
        for table in self.tables:
            if isinstance(table.locator, DocumentSpan):
                locators.append(table.locator)
            else:
                locators.extend(table.row_locators)
        evidence = tuple(_cite(processing=processing, locator=locator) for locator in locators)
        return profile, evidence

    def retained_document(self, *, processing: ProcessingRecord) -> RetainedDocument | None:
        """Retain document text and tables only when requested by source processing."""
        parts = (*self.texts, *self.tables)
        if not parts:
            return None
        return RetainedDocument(
            source=processing.source,
            fingerprint=processing.fingerprint,
            parts=parts,
        )

    def resolve(self, *, evidence: Evidence) -> EvidenceContent:
        """Find the exact normalized part returned by the recorded parser."""
        return resolve_parts(evidence=evidence, parts=(*self.texts, *self.tables))


def resolve_parts(
    *, evidence: Evidence, parts: Sequence[ParsedText | ParsedTable]
) -> EvidenceContent:
    """Resolve a file citation to its exact normalized part or table row."""
    return resolved_content(
        evidence=evidence,
        part=part_at(parts=parts, locator=evidence.locator),
    )


def resolve_document(
    *,
    evidence: Evidence,
    document: RetainedDocument,
    limits: ProcessingLimits,
) -> EvidenceContent:
    """Check the retained processing capture before resolving its cited part."""
    if (
        document.source != evidence.source
        or document.fingerprint != evidence.processing.fingerprint
    ):
        raise SourceRevisionMismatchError
    excerpt = RetainedExcerpt(
        evidence=evidence,
        part=part_at(parts=document.parts, locator=evidence.locator),
    )
    return resolve_excerpt(evidence=evidence, excerpt=excerpt, limits=limits)


def _cite(*, processing: ProcessingRecord, locator: EvidenceLocator) -> Evidence:
    source = processing.source
    return Evidence(
        id=EvidenceId(
            Hashing.hash_json(
                value=RecordCodec.to_value(
                    value=(
                        source.project_id,
                        source.source_id,
                        source.revision_id,
                        processing.fingerprint,
                        locator,
                    )
                )
            ).value
        ),
        source=source,
        locator=locator,
        processing=processing,
    )


def _validate_table(*, table: ParsedTable, seen: Sequence[ParsedTable]) -> None:
    if isinstance(table.locator, CellRange):
        if len(table.row_locators) != len(table.rows) or any(
            not isinstance(item, CellRange) or item.sheet != table.locator.sheet
            for item in table.row_locators
        ):
            raise ValueError("Supply exact spreadsheet row coordinates")
    elif not isinstance(table.locator, DocumentSpan):
        raise TypeError("Use an exact table locator")
    if any(item.name == table.name for item in seen):
        raise ValueError("Use distinct table names")


def _observe_location(
    *,
    page: int | None,
    section: str | None,
    limits: ProcessingLimits,
    pages: set[int],
    sections: dict[str, None],
) -> None:
    if page is not None:
        RuntimeTypeValidation.require_exact(value=page, expected=int, field="Parsed page")
        if page < 1 or page > limits.max_pages:
            raise BoundExceededError(
                path="processing.max_pages",
                observed=page,
                message="Keep parsed pages within the configured limit",
            )
        pages.add(page)
    if section is not None:
        sections[section] = None


def _observe_part(
    *,
    part: ParsedChunk | ParsedText | ParsedTable | CoverageUnit,
    limits: ProcessingLimits,
    pages: set[int],
    sections: dict[str, None],
) -> None:
    if isinstance(part, ParsedChunk):
        page, section = part.page, part.section
    elif isinstance(part.locator, DocumentSpan):
        page = part.locator.page
        section = None if isinstance(part, CoverageUnit) else part.locator.section
    else:
        return
    _observe_location(page=page, section=section, limits=limits, pages=pages, sections=sections)


def _complete_coverage(
    *,
    explicit: dict[EvidenceLocator, CoverageUnit],
    texts: Sequence[ParsedText],
    tables: Sequence[ParsedTable],
) -> tuple[CoverageUnit, ...]:
    locators = [
        part.locator
        for part in texts
        if not (
            isinstance(part.locator, DocumentSpan)
            and (part.locator.section or "").startswith("docling-chunk/")
        )
    ]
    for table in tables:
        locators.extend(table.row_locators or (table.locator,))
    for locator in locators:
        if locator not in explicit:
            explicit[locator] = CoverageUnit(locator=locator, status=CoverageStatus.PROCESSED)
    return tuple(explicit.values())


def _bounded_output(
    *,
    output: Iterable[ParsedChunk | ParsedText | ParsedTable | CoverageUnit],
    limits: ProcessingLimits,
) -> Iterator[ParsedChunk | ParsedText | ParsedTable | CoverageUnit]:
    """Charge all material produced by a parser, even when selection discards a gap."""
    budget = NormalizedBudget(limits=limits)
    for part in output:
        if isinstance(part, ParsedChunk):
            section = part.section
        else:
            section = part.locator.section if isinstance(part.locator, DocumentSpan) else None
        if section is not None:
            TextValidation.require_text(value=section, field="Parsed section")
            check_bound(
                path="format.max_section_characters",
                observed=len(section),
                maximum=SECTION_CHARACTERS,
                message="Use bounded labels for parsed sections.",
            )
        if isinstance(part, ParsedTable):
            budget.table(value=part)
        elif not isinstance(part, CoverageUnit):
            TextValidation.require_text(value=part.text, field="Parsed text")
            budget.text(value=part.text)
        yield part


def _selected_output(
    *,
    output: Iterable[ParsedChunk | ParsedText | ParsedTable | CoverageUnit],
    descriptor: FileDescriptor,
    limits: ProcessingLimits,
    omitted: list[EvidenceLocator],
) -> Iterator[ParsedText | ParsedTable | CoverageUnit]:
    """Filter provider spans independently of the parser's outer page interval."""
    requested = (
        descriptor.selected_pages(max_pages=limits.max_pages)
        if isinstance(descriptor, PDF)
        else None
    )
    selected = frozenset(requested or ())
    pdf = document_kind(descriptor=descriptor) is DocumentFormat.PDF
    offsets: dict[int | None, int] = {}
    for item in output:
        part = item
        if isinstance(part, ParsedChunk):
            scope = part.page if pdf else None
            offset = offsets.get(scope, 0)
            end = offset + len(part.text)
            part = ParsedText(
                text=part.text,
                locator=DocumentSpan(
                    page=part.page,
                    section=part.section,
                    start=offset,
                    end=end,
                ),
            )
            offsets[scope] = end + 1
        if isinstance(part, CoverageUnit) and part.status is CoverageStatus.OMITTED:
            omitted.append(part.locator)
            continue
        if pdf:
            locator = part.locator
            if not isinstance(locator, DocumentSpan) or locator.page is None:
                raise SourceReadError(
                    message="Require physical page attribution for selected PDF evidence."
                )
            if locator.page > limits.max_pages:
                raise BoundExceededError(
                    path="processing.max_pages",
                    observed=locator.page,
                    message="Keep parsed pages within the configured limit.",
                )
            if selected and locator.page not in selected:
                omitted.append(locator)
                continue
        yield part


def parse_file(
    *,
    parser: FormatParser,
    acquired: AcquiredSource,
    descriptor: FileDescriptor,
    limits: ProcessingLimits,
    mode: Literal["source", "reparse", "document", "reopen"] = "source",
) -> FileParsing:
    """Apply shared limits to all configured parser implementations."""
    started = perf_counter()
    pages: set[int] = set()
    sections: dict[str, None] = {}
    tables: list[ParsedTable] = []
    texts: list[ParsedText] = []
    explicit: dict[EvidenceLocator, CoverageUnit] = {}
    omitted: list[EvidenceLocator] = []
    output = _bounded_output(
        output=parser.parse(content=acquired, descriptor=descriptor, limits=limits),
        limits=limits,
    )
    if mode in ("document", "reopen"):
        output = _selected_output(
            output=output, descriptor=descriptor, limits=limits, omitted=omitted
        )
    for chunk in output:
        if isinstance(chunk, CoverageUnit):
            if chunk.status is CoverageStatus.OMITTED:
                continue
            if mode in ("document", "reopen") and explicit.get(chunk.locator, chunk) != chunk:
                raise SourceReadError(message="Require one coverage status per location.")
            explicit[chunk.locator] = chunk
        elif isinstance(chunk, ParsedTable):
            _validate_table(table=chunk, seen=tables)
            tables.append(chunk)
        elif isinstance(chunk, ParsedText):
            if not isinstance(chunk.locator, DocumentSpan):
                raise TypeError("Use an exact document span for parsed text")
            texts.append(chunk)
        _observe_part(part=chunk, limits=limits, pages=pages, sections=sections)
    coverage = _complete_coverage(explicit=explicit, texts=texts, tables=tables)
    _LOGGER.debug(
        "Parsed %s in %.3f seconds with %d/%d processed units (reparse=%s)",
        document_kind(descriptor=descriptor) or descriptor.format,
        perf_counter() - started,
        sum(unit.status is CoverageStatus.PROCESSED for unit in coverage),
        len(coverage),
        mode in ("reparse", "reopen"),
    )
    return FileParsing(
        pages=len(pages) or None,
        sections=tuple(sections),
        tables=tuple(tables),
        texts=tuple(texts),
        coverage=coverage,
        omitted=tuple(dict.fromkeys(omitted)),
    )


async def run_parser[T](*, parse: Callable[[], T]) -> T:
    """Wait for the bounded parser to release the acquired buffer during cancellation."""
    return await run_blocking(call=parse)
