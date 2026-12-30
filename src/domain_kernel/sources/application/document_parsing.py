"""Normalize one document inside the lifetime of a single, stoppable parser job."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from domain_kernel.configuration_error import ConfigurationError
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.application.contracts import PDF, document_kind
from domain_kernel.sources.application.document_inputs import check_payload
from domain_kernel.sources.application.evidence_integrity import evidence_digest
from domain_kernel.sources.application.file_parsing import FileParsing, parse_file
from domain_kernel.sources.application.parsed_sources import iter_excerpts
from domain_kernel.sources.application.ports import AcquiredSource, SourceBuffer
from domain_kernel.sources.domain.bounds import applied_limits
from domain_kernel.sources.domain.coverage_regions import require_consistent_coverage
from domain_kernel.sources.domain.document_formats import DocumentFormat
from domain_kernel.sources.domain.models import ProcessingRecord
from domain_kernel.sources.domain.page_omissions import page_omissions
from domain_kernel.sources.domain.parsed import DocumentSpan
from domain_kernel.sources.domain.table_coordinates import require_table_coordinates
from domain_kernel.sources.domain.table_selection import require_table_selection

if TYPE_CHECKING:
    from collections.abc import Generator

    from domain_kernel.limits import LimitReport
    from domain_kernel.shared.identifiers.content_hash import ContentHash
    from domain_kernel.sources.application.contracts import FileDescriptor
    from domain_kernel.sources.application.ports import FormatParser
    from domain_kernel.sources.domain.models import (
        Evidence,
        FileOrigin,
        ProcessingLimits,
        SourceProfile,
        SourceRevision,
    )
    from domain_kernel.sources.domain.parsed import EvidenceLocator, ParsedTable, ParsedText


DOCUMENT_FINGERPRINT = "document-v1/"
_RESTORE_PARSER = "Check the configured parser and restore its approved local assets."


@contextmanager
def parser_setup(*, remedy: str = _RESTORE_PARSER) -> Generator[None]:
    """Translate local configuration failures only while preparing a parser."""
    try:
        yield
    except (NotImplementedError, RecursionError):
        # Both derive from RuntimeError but indicate programming faults.
        raise
    except (ConfigurationError, OSError, EOFError, ImportError, ValueError, RuntimeError):
        raise MissingCapabilityError(message=remedy) from None


@runtime_checkable
class _ParserClock(Protocol):
    @property
    def parse_timeout_seconds(self) -> int | None: ...


def parser_identity(*, parser: FormatParser) -> tuple[str, str]:
    """Identify a registered implementation before acquisition and at use."""
    with parser_setup():
        name, version = parser.parser_id, parser.parser_version
    try:
        TextValidation.require_text(value=name, field="Parser ID")
        TextValidation.require_text(value=version, field="Parser version")
    except (TypeError, ValueError):
        raise MissingCapabilityError(
            message="Configure a nonblank text ID and version for the selected parser."
        ) from None
    return name, version


def profile_limits(
    *, parser: FormatParser | None, descriptor: FileDescriptor, limits: LimitReport
) -> LimitReport:
    """Preserve both independent clocks, including ties and explicit SDK disablement."""
    with parser_setup():
        ceiling = parser.parse_timeout_seconds if isinstance(parser, _ParserClock) else None
    if ceiling is not None and (type(ceiling) is not int or ceiling <= 0):
        raise MissingCapabilityError(
            message="Declare a positive parser.parse_timeout_seconds ceiling or None."
        )
    return applied_limits(
        limits=limits, kind=document_kind(descriptor=descriptor), parser_timeout=ceiling
    )


@dataclass(frozen=True, kw_only=True)
class DocumentJob:
    """Only trusted host parser configuration and verified file identity cross this boundary."""

    parser: FormatParser
    descriptor: FileDescriptor
    limits: ProcessingLimits
    revision: SourceRevision
    origin: FileOrigin
    digest: ContentHash
    implementation: tuple[str, str]
    reparse: bool = False


@dataclass(frozen=True, kw_only=True)
class NormalizedFile:
    """One typed, detached result, without the input buffer or parser state."""

    profile: SourceProfile
    evidence: tuple[Evidence, ...]
    normalized_digest: ContentHash
    texts: tuple[ParsedText, ...]
    tables: tuple[ParsedTable, ...]
    selected_pages: tuple[int, ...]
    omitted: tuple[EvidenceLocator, ...]

    def parsed(self) -> FileParsing:
        """Recover the normalized parts for permitted retention or exact resolution."""
        return FileParsing(
            pages=self.profile.page_count,
            sections=tuple(self.profile.sections),
            tables=self.tables,
            texts=self.texts,
            coverage=tuple(self.profile.coverage),
            omitted=self.omitted,
        )


class DocumentWorker(Protocol):
    """Stop, drain and reclaim temporary resources before a process slot is released."""

    def require(self, *, parser: FormatParser) -> None:
        """Refuse an extension that cannot run with a cancellable lifetime."""
        ...

    async def normalize(self, *, job: DocumentJob, content: bytes) -> NormalizedFile:
        """Run all parsing stages under the same deadline."""
        ...


def _selection(*, job: DocumentJob, parsed: FileParsing) -> tuple[FileDescriptor, tuple[int, ...]]:
    descriptor = job.descriptor
    if document_kind(descriptor=descriptor) is not DocumentFormat.PDF:
        return descriptor, ()
    pages = tuple(
        sorted(
            {
                unit.locator.page
                for unit in parsed.coverage
                if isinstance(unit.locator, DocumentSpan) and unit.locator.page is not None
            }
        )
    )
    if not pages:
        raise SourceReadError(message="Use a PDF parser that accounts for physical pages.")
    selected = (
        descriptor.selected_pages(max_pages=job.limits.max_pages)
        if isinstance(descriptor, PDF)
        else None
    )
    if selected is None and (
        len(pages) != pages[-1]
        or any(
            not isinstance(locator, DocumentSpan)
            or locator.page is None
            or locator.page > pages[-1]
            for locator in parsed.omitted
        )
    ):
        raise SourceReadError(message="Require coverage of every physical page in the PDF.")
    if selected is not None and selected != pages:
        raise SourceReadError(message="Select existing PDF pages with explicit coverage.")
    if isinstance(descriptor, PDF):
        descriptor = descriptor.model_copy(update={"pages": pages})
    return descriptor, pages


def normalize_document(*, job: DocumentJob, content: bytes) -> NormalizedFile:
    """Capture normalized content, selection and evidence digest in the owned process."""
    if parser_identity(parser=job.parser) != job.implementation:
        raise MissingCapabilityError(message="Restore the inspected parser version and assets.")
    selection = check_payload(descriptor=job.descriptor, content=content, limits=job.limits)
    with BytesIO(content) as stream:
        parsed = parse_file(
            parser=job.parser,
            acquired=AcquiredSource(
                stream=SourceBuffer(data=stream),
                origin=job.origin,
                byte_length=len(content),
                content_hash=job.digest,
            ),
            descriptor=job.descriptor,
            limits=job.limits,
            mode="reopen" if job.reparse else "document",
        )
    require_table_coordinates(parts=parsed.tables)
    if selection is not None:
        if parsed.texts:
            raise SourceReadError(message="Require exact row coordinates for table evidence.")
        require_table_selection(
            selection=selection,
            tables=parsed.tables,
            coverage=parsed.coverage,
            omitted=parsed.omitted,
        )
    descriptor, pages = _selection(job=job, parsed=parsed)
    inventory = page_omissions(selected=pages, reported=parsed.omitted) if pages else None
    omitted = parsed.omitted if inventory is None else inventory.locations
    options = descriptor.model_dump_json(exclude={"path", "location", "expected_hash"})
    fingerprint = Hashing.hash_bytes(
        content=RecordCodec.encode(
            value=(
                options,
                job.implementation,
                parsed.coverage,
                omitted if inventory is None else (inventory.last_known_page, inventory.details),
                parsed.texts,
                parsed.tables,
            )
        )
    )
    processing = ProcessingRecord(
        source=job.revision,
        parser_id=job.implementation[0],
        parser_version=job.implementation[1],
        parser_options=options,
        fingerprint=DOCUMENT_FINGERPRINT + fingerprint.value,
    )
    profile, evidence = parsed.capture(processing=processing, descriptor=descriptor)
    require_consistent_coverage(
        coverage=parsed.coverage, omitted=omitted, evidence=tuple(item.locator for item in evidence)
    )
    digest = evidence_digest(
        profile=profile,
        excerpts=iter_excerpts(evidence=evidence, parts=(*parsed.texts, *parsed.tables)),
    )
    return NormalizedFile(
        profile=profile,
        evidence=evidence,
        normalized_digest=digest,
        texts=parsed.texts,
        tables=parsed.tables,
        selected_pages=pages,
        omitted=omitted,
    )
