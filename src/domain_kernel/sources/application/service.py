"""Acquire verified source bytes outside transactions and commit detached results."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from io import BytesIO
from tarfile import TarError
from tarfile import open as open_tar
from types import MappingProxyType
from typing import TYPE_CHECKING, final
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from pydantic import TypeAdapter

from domain_kernel.data_handling import DataAccess, DataAction, DataCategory, granted
from domain_kernel.limits import document_limits
from domain_kernel.shared.application.commands.deliver_artifact_command import (
    DeliverArtifactCommand,
)
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.idempotency.lease_renewal import LeaseRenewal
from domain_kernel.shared.application.idempotency.operation_outcome import OperationOutcome
from domain_kernel.shared.application.services.deliver_artifact_service import (
    DeliverArtifactService,
)
from domain_kernel.shared.canonical_json import CanonicalJson
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.domain.entities.artifact import Artifact
from domain_kernel.shared.domain.entities.audit_record import AuditRecord
from domain_kernel.shared.domain.enums.audit_action import AuditAction
from domain_kernel.shared.domain.enums.audit_outcome import AuditOutcome
from domain_kernel.shared.domain.policies.lookup_naming_policy import LookupNamingPolicy
from domain_kernel.shared.domain.value_objects.audit_resource import AuditResource
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.retention_denied_error import RetentionDeniedError
from domain_kernel.shared.errors.scope_mismatch_error import ScopeMismatchError
from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.audit_id import AuditId
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.json_value import JsonValue
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.application.capture_access import (
    MAX_RETAINED_BYTES,
    CapturePin,
    CaptureRepository,
    host_excerpts,
    retained_excerpts,
    verify_file,
)
from domain_kernel.sources.application.capture_identity import (
    copy_event,
    copy_subject,
    recorded_version,
)
from domain_kernel.sources.application.citations import recorded_citation
from domain_kernel.sources.application.contracts import (
    CSV,
    PDF,
    CopyTo,
    Document,
    Excel,
    FileDescriptor,
    Ontology,
    ParsedSource,
    ReaderLocation,
    Statement,
    Word,
    document_kind,
)
from domain_kernel.sources.application.deadlines import run_blocking, supervise
from domain_kernel.sources.application.document_inputs import check_inventory, require_profile
from domain_kernel.sources.application.document_parsing import (
    DOCUMENT_FINGERPRINT,
    DocumentJob,
    parser_identity,
    profile_limits,
)
from domain_kernel.sources.application.evidence_integrity import evidence_digest
from domain_kernel.sources.application.file_parsing import (
    FileParsing,
    parse_file,
    resolve_document,
    run_parser,
)
from domain_kernel.sources.application.manifests import SourceManifest, is_document_child_key
from domain_kernel.sources.application.mappers.statement_mapper import StatementMapper
from domain_kernel.sources.application.parsed_sources import (
    capture_excerpts,
    capture_host_payload,
    iter_excerpts,
    resolve_excerpt,
    resolve_host_content,
)
from domain_kernel.sources.application.payload_intent import payload_intent
from domain_kernel.sources.application.ports import (
    AcquiredSource,
    CorpusRepository,
    DocumentRepository,
    ExcerptRepository,
    ParsedSourceRepository,
    ReadableOriginalStore,
    SourceBuffer,
    SourceTransaction,
    StatementRepository,
)
from domain_kernel.sources.application.statements import (
    canonical_statement,
    capture_statement,
    resolve_statement,
)
from domain_kernel.sources.domain.bounds import (
    TIMEOUT_PATH,
    BoundExceededError,
    read_size,
    supplied_limits,
)
from domain_kernel.sources.domain.coverage import CoverageStatus, CoverageUnit
from domain_kernel.sources.domain.document_formats import DocumentFormat
from domain_kernel.sources.domain.errors.evidence_unavailable_error import EvidenceUnavailableError
from domain_kernel.sources.domain.errors.source_already_exists_error import SourceAlreadyExistsError
from domain_kernel.sources.domain.errors.source_not_found_error import SourceNotFoundError
from domain_kernel.sources.domain.errors.source_revision_mismatch_error import (
    SourceRevisionMismatchError,
)
from domain_kernel.sources.domain.errors.source_unavailable_error import SourceUnavailableError
from domain_kernel.sources.domain.identifiers.source_id import SourceId
from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId
from domain_kernel.sources.domain.models import (
    DocumentIntake,
    Evidence,
    EvidenceContent,
    FileOrigin,
    IngestedSource,
    OriginalCopy,
    OriginalWriteIntent,
    ProcessingRecord,
    RetainedDocument,
    RetainedExcerpt,
    Source,
    SourceProfile,
    SourceRevision,
)
from domain_kernel.sources.domain.parsed import ParsedPayload, ParsedSourceOrigin
from domain_kernel.sources.domain.parsed_codec import canonical_capture
from domain_kernel.sources.domain.statements import StatementOrigin, StatementPayload
from domain_kernel.sources.domain.table_coordinates import require_table_coordinates

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        Awaitable,
        Callable,
        Coroutine,
        Generator,
        Mapping,
        Sequence,
    )

    from domain_kernel.configuration import SourceSelectionLimits
    from domain_kernel.data_handling import DataAuthority
    from domain_kernel.limits import LimitRecord, LimitReport
    from domain_kernel.projects.domain.identifiers.project_id import ProjectId
    from domain_kernel.shared.application.idempotency.lease import Lease
    from domain_kernel.shared.application.protocols.deliver_artifact import DeliverArtifact
    from domain_kernel.shared.application.protocols.transaction import Transaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.shared.application.results.page import Page
    from domain_kernel.shared.application.results.page_cursor import PageCursor
    from domain_kernel.sources.application.contracts import (
        SourceDescriptor,
        SourceEntry,
    )
    from domain_kernel.sources.application.document_parsing import DocumentWorker, NormalizedFile
    from domain_kernel.sources.application.ports import (
        FormatParser,
        OriginalStore,
        ParsedSourceResolver,
        SourceReader,
        SourceRepository,
    )
    from domain_kernel.sources.domain.models import ProcessingLimits


@dataclass(frozen=True, kw_only=True)
class CaptureRequest:
    """One exact source command before acquisition."""

    source: SourceDescriptor
    name: str | None = None
    display_name: str | None = None
    source_id: SourceId | None = None
    retain_original: CopyTo | None = None
    idempotency_key: str | None = None
    expected_entry: SourceEntry | None = None
    inspected: Source | None = None
    document_limits: LimitReport | None = None
    implementation: tuple[str, str] | None = None

    def guard(self, *, current: Source) -> None:
        """A renamed file must still be written against the inspected identity."""
        if self.inspected is not None and current != self.inspected:
            raise StaleStateError(
                message="Reload and inspect the current source before revising it."
            )

    def file(self) -> FileDescriptor:
        """Select the explicitly typed file descriptor for file-only operations."""
        if isinstance(self.source, (ParsedSource, Statement)):
            raise TypeError("Use a captured file descriptor for this operation")
        return self.source


@dataclass(frozen=True, kw_only=True)
class AcquiredRevision:
    """The detached outcome of an exact file acquisition."""

    ingestion: IngestedSource
    profile: SourceProfile | None
    content: bytes | None = field(repr=False)
    document: RetainedDocument | None = None
    excerpts: tuple[RetainedExcerpt, ...] = ()


@final
class SourceRuntime:
    """Explicit host capabilities and one shared acquisition concurrency ceiling."""

    def __init__(  # noqa: PLR0913 - Independent configurable source boundaries.
        self,
        *,
        document_worker: DocumentWorker,
        source_limits: LimitReport,
        reader_limits: Mapping[str, LimitRecord],
        readers: Mapping[str, SourceReader],
        parsers: Mapping[str, FormatParser],
        stores: Mapping[str, OriginalStore],
        limits: ProcessingLimits,
        selection: SourceSelectionLimits,
        default_original_store: str | None,
        parsed_providers: Mapping[str, ParsedSourceResolver],
        retain_parsed: bool,
        retain_excerpts: bool = False,
        allow_original_copies: bool = True,
        data_authority: DataAuthority | None = None,
        actor: str = "local",
    ) -> None:
        """Capture named capabilities for this client's project handles."""
        self.document_worker = document_worker
        self._reader_limits = MappingProxyType(dict(reader_limits))
        self.source_limits = replace(
            source_limits, records=(*source_limits, *dict.fromkeys(reader_limits.values()))
        )
        self.evidence_limits = document_limits(limits=self.source_limits, operation="get_evidence")
        self.readers = MappingProxyType(dict(readers))
        self.parsers = MappingProxyType(dict(parsers))
        self.stores = MappingProxyType(dict(stores))
        self.limits = limits
        self.selection = selection
        self.actor = actor
        self.data_authority = data_authority
        self.allow_original_copies = allow_original_copies
        self.default_original_store = default_original_store
        self.parsed_providers = MappingProxyType(dict(parsed_providers))
        self.retain_parsed = retain_parsed
        self.retain_excerpts = retain_excerpts
        self.gate = asyncio.Semaphore(value=limits.max_concurrent_sources)

    def require(
        self, *, action: DataAction, category: DataCategory, reference: str | None = None
    ) -> None:
        """A grant to store a payload never grants access to a historical copy."""
        if not granted(
            authority=self.data_authority,
            access=DataAccess(
                actor=self.actor, action=action, category=category, reference=reference
            ),
        ):
            raise RetentionDeniedError(
                message="Obtain current permission for the selected source data and operation."
            )

    async def inspect_parser(
        self,
        *,
        parser: FormatParser,
        descriptor: FileDescriptor,
        limits: LimitReport,
        document: bool,
    ) -> tuple[LimitReport, tuple[str, str]]:
        """Check active assets before replay or acquisition, outside the parse clock."""

        def inspect() -> tuple[LimitReport, tuple[str, str]]:
            if document:
                self.document_worker.require(parser=parser)
            report = profile_limits(
                parser=parser if document else None, descriptor=descriptor, limits=limits
            )
            return report, parser_identity(parser=parser)

        # A version lookup can read and hash an entire local asset directory.
        # Release this slot before the reader independently acquires its own.
        async with self.gate:
            return await run_blocking(call=inspect)

    async def normalize(
        self, *, job: DocumentJob, content: bytes, report: LimitReport
    ) -> NormalizedFile:
        """Charge all parser stages to one clock, with no background work after return."""
        try:
            return await supervise(
                limit=report[TIMEOUT_PATH],
                work=self.document_worker.normalize(job=job, content=content),
            )
        except BoundExceededError as error:
            raise error.reported(limits=report) from None

    def applicable_limits(self, *, source: SourceDescriptor, limits: LimitReport) -> LimitReport:
        """Bind file-specific limits only to work that uses the corresponding route."""
        if isinstance(source, (Statement, ParsedSource)):
            return supplied_limits(limits=limits)
        if not self._reader_limits:
            return limits
        bound = self._reader_limits.get(source.resolved_location().reader)
        return replace(
            limits,
            records=tuple(
                item
                for item in limits
                if not item.path.startswith("reader.")
                or (bound is not None and item.path == bound.path)
            ),
        )

    def policy(self, *, request: CaptureRequest) -> ContentHash | None:
        """Pin processing and retention independently of the calling batch's dispatch size."""
        limits = request.document_limits
        if limits is None:
            return None
        return Hashing.hash_json(
            value=(
                "document-intake-v1",
                request.implementation,
                tuple(
                    (
                        record.path,
                        record.configured,
                        record.origin.value,
                        RecordCodec.to_value(value=record.constraints),
                    )
                    for record in limits
                    if record.path.startswith(("processing.", "format.", "parser.", "reader."))
                    and record.path != "processing.max_concurrent_sources"
                ),
                self.retain_parsed,
                self.retain_excerpts,
                self.allow_original_copies,
                self.default_original_store,
            )
        )

    def require_capture(
        self, *, request: CaptureRequest, aliases: Sequence[CaptureRequest]
    ) -> None:
        """Decide the requested copy classes before any reader or parser is called."""
        if isinstance(request.source, Statement):
            self.require(action=DataAction.PROCESS, category=DataCategory.STATEMENT)
            self.require(action=DataAction.RETAIN, category=DataCategory.STATEMENT)
            return
        self.require(action=DataAction.PROCESS, category=DataCategory.ORIGINAL)
        if self.default_original_store is not None or any(
            item.retain_original is not None for item in (request, *aliases)
        ):
            self.require_copy()
        if self.retain_parsed:
            self.require(action=DataAction.RETAIN, category=DataCategory.EXTRACTED_TEXT)
        if self.retain_excerpts:
            self.require(action=DataAction.RETAIN, category=DataCategory.EVIDENCE_EXCERPT)

    def require_read(self, *, cached: object, revision: SourceRevision) -> None:
        """Check the selected representation before releasing content from storage."""
        if isinstance(cached, (RetainedExcerpt, tuple)):
            category = DataCategory.EVIDENCE_EXCERPT
        elif isinstance(cached, StatementPayload):
            category = DataCategory.STATEMENT
        else:
            category = DataCategory.EXTRACTED_TEXT
        self.require(
            action=DataAction.READ, category=category, reference=revision.revision_id.value
        )

    def require_copy(self) -> None:
        """Guard automatic copies, explicit destinations and interrupted work alike."""
        if not self.allow_original_copies:
            raise RetentionDeniedError(
                message=(
                    "Remove the copy request or choose a policy permitting managed document copies."
                )
            )

        self.require(action=DataAction.RETAIN, category=DataCategory.ORIGINAL)

    def parsed_resolver(self, *, provider: str) -> ParsedSourceResolver:
        """Locate the original caller-owned binding without opening the payload."""
        resolver = self.parsed_providers.get(provider)
        if resolver is None:
            raise MissingCapabilityError(message="Register the named host capture provider")
        return resolver

    def reader(self, *, name: str) -> SourceReader:
        """Select an explicitly configured reader."""
        reader = self.readers.get(name)
        if reader is None:
            raise MissingCapabilityError(message="Configure a source reader for the selected name")
        return reader


@contextmanager
def _report_bounds(*, limits: LimitReport) -> Generator[None]:
    """Describe the active read allowance without consulting a historical capture's settings."""
    try:
        yield
    except BoundExceededError as error:
        raise error.reported(limits=limits) from None


@asynccontextmanager
async def source_transaction(
    *,
    resources: UnitOfWorkFactory[Transaction],
) -> AsyncGenerator[SourceTransaction]:
    """Acquire source metadata capabilities from one operation-local session."""
    async with resources() as transaction:
        if not isinstance(transaction, SourceTransaction):
            raise MissingCapabilityError(message="Configure durable source metadata persistence")
        yield transaction


def reader_scope(*, reader: SourceReader) -> str:
    """Require the configured provider identity before listing, acquisition and replay."""
    try:
        scope = reader.provider_scope
    except OSError:
        raise SourceReadError(message="Restore access to the configured reader binding.") from None
    try:
        TextValidation.require_text(value=scope, field="Provider scope")
    except (TypeError, ValueError):
        raise SourceReadError(
            message="Configure a stable, nonblank provider scope on the reader."
        ) from None
    return scope


@asynccontextmanager
async def _open_selected(
    *,
    reader: SourceReader,
    location: ReaderLocation,
    limits: ProcessingLimits,
    expected: SourceRevision | None,
    expected_entry: SourceEntry | None,
) -> AsyncGenerator[AcquiredSource]:
    """Keep local reader failures within this acquisition, before any durable write."""
    try:
        async with reader.open(
            location=location, limits=limits, expected=expected, expected_entry=expected_entry
        ) as acquired:
            yield acquired
    except OSError:
        raise SourceReadError(
            message="Check read access to the selected source through its configured reader."
        ) from None


def _matches_listing(*, entry: SourceEntry | None, origin: FileOrigin) -> bool:
    """Compare like guards for readers that acquire a more precise version than they list."""
    if entry is None or entry.provider_version is None:
        return True
    return entry.provider_version == (origin.listing_version or origin.provider_version)


def _source_intent(*, request: CaptureRequest) -> tuple[str | None, str | None]:
    if type(request.source) not in (
        PDF,
        CSV,
        Excel,
        Word,
        Document,
        Ontology,
        ParsedSource,
        Statement,
    ):
        raise TypeError("Select a supported typed source descriptor")
    if request.source_id is not None:
        RuntimeTypeValidation.require_exact(
            value=request.source_id, expected=SourceId, field="Source ID"
        )
        return None, None
    return LookupNamingPolicy.resolve_names(name=request.name, display_name=request.display_name)


def original_key(*, project_id: ProjectId, digest: ContentHash) -> str:
    """Derive the shared immutable key for a project's original."""
    return f"sources/{project_id.value}/{digest.value.removeprefix('sha256:')}"


def _raw_bytes(*, acquired: AcquiredSource, max_bytes: int) -> bytes:
    _ = acquired.stream.seek(offset=0)
    content = acquired.stream.read(size=read_size(extent=acquired.byte_length, maximum=max_bytes))
    if len(content) > max_bytes:
        raise BoundExceededError(
            path="processing.max_source_bytes",
            observed=len(content),
            message="Select a smaller original file.",
        )
    if (
        len(content) != acquired.byte_length
        or Hashing.hash_bytes(content=content) != acquired.content_hash
    ):
        raise SourceRevisionMismatchError
    _ = acquired.stream.seek(offset=0)
    return content


async def _checked_content(
    *,
    acquired: AcquiredSource,
    descriptor: FileDescriptor,
    limits: ProcessingLimits,
    document: bool,
) -> bytes:
    """Keep the reader's buffer open and its slot occupied until verification finishes."""

    def read() -> bytes:
        content = _raw_bytes(acquired=acquired, max_bytes=limits.max_source_bytes)
        _verify_format(source=descriptor, content=content, limits=limits, document=document)
        return content

    return await run_blocking(call=read)


def _verify_format(
    *, source: FileDescriptor, content: bytes, limits: ProcessingLimits, document: bool
) -> None:
    kind = document_kind(descriptor=source)
    if kind is DocumentFormat.PDF:
        if not content.startswith(b"%PDF-"):
            raise SourceReadError(message="Supply the original bytes of a PDF file.")
        if isinstance(source, PDF):
            _ = source.selected_pages(max_pages=limits.max_pages)

    if document and (kind is DocumentFormat.DOCX or kind is DocumentFormat.XLSX):
        check_inventory(kind=kind, content=content, limits=limits)
        return
    if kind is DocumentFormat.METS_GBS:
        _verify_tar(content=content, limits=limits)
    if kind in {
        DocumentFormat.DOCX,
        DocumentFormat.XLSX,
        DocumentFormat.PPTX,
        DocumentFormat.ODT,
        DocumentFormat.ODS,
        DocumentFormat.ODP,
        DocumentFormat.EPUB,
        DocumentFormat.DCLX,
        DocumentFormat.IWORK_PAGES,
        DocumentFormat.IWORK_NUMBERS,
        DocumentFormat.IWORK_KEYNOTE,
    }:
        try:
            with ZipFile(BytesIO(content)) as archive:
                members = archive.infolist()
                expanded = sum(item.file_size for item in members)
        except BadZipFile:
            raise SourceReadError(message="Supply a valid document container.") from None
        if expanded > limits.max_expanded_bytes or len(members) > _ARCHIVE_MEMBER_LIMIT:
            raise ResourceLimitError(message="Use a document container within the archive limits.")


_ARCHIVE_MEMBER_LIMIT = 10_000


def _verify_tar(*, content: bytes, limits: ProcessingLimits) -> None:
    expanded = 0
    try:
        with open_tar(fileobj=BytesIO(content), mode="r|gz") as archive:
            for position, member in enumerate(archive, start=1):
                if not (member.isfile() or member.isdir()):
                    raise SourceReadError(message="Use a document archive without links.")
                expanded += member.size
                if expanded > limits.max_expanded_bytes or position > _ARCHIVE_MEMBER_LIMIT:
                    raise ResourceLimitError(
                        message="Use a document container within the archive limits."
                    )
    except (TarError, OSError, EOFError):
        raise SourceReadError(message="Supply a valid METS/GBS archive.") from None


_FILE_DESCRIPTOR = TypeAdapter[FileDescriptor](FileDescriptor)
_PARSER_OPTIONS = TypeAdapter[dict[str, JsonValue]](dict[str, JsonValue])


def _format_fingerprint(*, descriptor: FileDescriptor, implementation: tuple[str, str]) -> str:
    return Hashing.hash_json(
        value=(
            "source-processing-v1",
            descriptor.model_dump_json(exclude={"path", "location", "expected_hash"}),
            implementation,
        )
    ).value


def _check_processing(
    *, descriptor: FileDescriptor, result: IngestedSource, profile: SourceProfile | None
) -> None:
    """Check the saved selection without opening a file or invoking the current parser."""
    digest = descriptor.expected_hash
    if digest is not None and digest.value != result.revision_id.value:
        raise IdempotencyConflictError
    if profile is None:
        expected = _format_fingerprint(descriptor=descriptor, implementation=("original-only", "1"))
    else:
        processing = profile.processing
        if result.intake is not None and isinstance(descriptor, PDF) and descriptor.pages is None:
            descriptor = descriptor.model_copy(update={"pages": result.intake.selected_pages})
        if processing.parser_options is not None and processing.parser_options != (
            descriptor.model_dump_json(exclude={"path", "location", "expected_hash"})
        ):
            raise IdempotencyConflictError
        if result.intake is not None:
            if result.intake.processing != processing or not processing.fingerprint.startswith(
                DOCUMENT_FINGERPRINT
            ):
                raise IdempotencyConflictError
            # The outcome version authenticates the complete normalized result as well as
            # the saved options. Rechecking its contents would acquire a new document.
            return
        expected = _format_fingerprint(
            descriptor=descriptor, implementation=(processing.parser_id, processing.parser_version)
        )
        if any(unit.status is CoverageStatus.DEFERRED for unit in profile.coverage):
            # Deferred fingerprints also commit to parser output. A nonempty
            # capture records its exact descriptor independently of that output.
            if processing.parser_options is not None:
                return
            empty = FileParsing(
                pages=profile.page_count,
                sections=(),
                tables=(),
                texts=(),
                coverage=tuple(profile.coverage),
            )
            expected = empty.capture_fingerprint(configuration_fingerprint=expected)
    if result.processing_fingerprint != expected:
        raise IdempotencyConflictError


def _authored_receipt(
    *, captured: IngestedSource, request: CaptureRequest, policy: ContentHash | None
) -> IngestedSource:
    """Every supplied normalized or attributed part is already addressable."""
    if request.document_limits is not None and policy is not None:
        captured = replace(
            captured,
            intake=DocumentIntake(
                processing=captured.evidence[0].processing,
                limits=request.document_limits,
                policy_fingerprint=policy,
                coverage=tuple(
                    CoverageUnit(locator=entry.locator, status=CoverageStatus.PROCESSED)
                    for entry in captured.evidence
                ),
            ),
        )
    return captured


def _issued_receipt(
    *, captured: IngestedSource, revision: SourceRevision, copy: OriginalCopy | None
) -> IngestedSource:
    """Bind all processing references to the original immutable acquisition."""
    return IngestedSource(
        revision=revision,
        processing_fingerprint=captured.processing_fingerprint,
        normalized_evidence_digest=captured.normalized_evidence_digest,
        retained_original=copy,
        intake=None
        if captured.intake is None
        else replace(
            captured.intake, processing=replace(captured.intake.processing, source=revision)
        ),
        evidence=tuple(
            replace(item, source=revision, processing=replace(item.processing, source=revision))
            for item in captured.evidence
        ),
    )


def _audit_capture(
    *,
    invocation: Invocation,
    source: Source,
    previous: Source | None,
    result: IngestedSource,
) -> AuditRecord:
    return AuditRecord(
        id=AuditId(value=uuid4().hex),
        project_id=invocation.project_id,
        model_id=None,
        action=AuditAction(invocation.operation),
        outcome=AuditOutcome.SUCCEEDED,
        actor=invocation.actor,
        recorded_at=datetime.now(tz=UTC),
        before=() if previous is None else (_source_resource(source=previous),),
        after=(
            _source_resource(source=source),
            AuditResource(
                resource_id=result.revision_id,
                revision=None,
                content_hash=Hashing.hash_json(value=RecordCodec.to_value(value=result.revision)),
            ),
            *(() if result.retained_original is None else (result.retained_original.artifact,)),
        ),
    )


def _source_resource(*, source: Source) -> AuditResource:
    return AuditResource(
        resource_id=source.id,
        revision=source.version,
        content_hash=Hashing.hash_json(value=RecordCodec.to_value(value=source)),
    )


_SOURCE_HEARTBEAT_SECONDS = 20


async def with_source_lease[T](
    *, work: Coroutine[object, object, T], renew: Callable[[], Awaitable[None]]
) -> T:
    """Renew source claims while waiting for admission and performing external work."""
    return await LeaseRenewal.run(work=work, renew=renew, interval=_SOURCE_HEARTBEAT_SECONDS)


async def _release_claims(
    *,
    transaction: SourceTransaction,
    claims: Sequence[tuple[Invocation, Lease]],
    releasing: asyncio.Event | None,
) -> None:
    """Mark failure before the first cleanup await, including the session close that follows."""
    if releasing is not None:
        releasing.set()
    async with transaction.begin():
        for invocation, lease in claims:
            with suppress(StaleStateError):
                await transaction.operations.release(invocation=invocation, lease=lease)


@dataclass(kw_only=True)
class _FileClaims:
    """Current fenced leases and the local lock used during journal setup."""

    items: tuple[tuple[Invocation, Lease], ...]
    releasing: asyncio.Event | None
    mutation: asyncio.Lock = field(default_factory=asyncio.Lock)

    @asynccontextmanager
    async def track_acquisition(self) -> AsyncGenerator[None]:
        """Signal a failed acquisition before its lease owner resumes to collect the error."""
        try:
            yield
        except BaseException:
            if self.releasing is not None:
                self.releasing.set()
            raise


@final
class Sources:
    """Project-scoped source operations over explicit provider and transaction capabilities."""

    def __init__(
        self,
        *,
        project_id: ProjectId,
        resources: UnitOfWorkFactory[Transaction],
        runtime: SourceRuntime,
    ) -> None:
        """Bind the same runtime limits and readers to this project."""
        self._project_id = project_id
        self._resources = resources
        self._runtime = runtime

    def _invocation(
        self,
        *,
        actor: str,
        request: CaptureRequest,
        reader: SourceReader,
        store_name: str | None,
        store_binding: str | None,
    ) -> Invocation:
        name, display_name = _source_intent(request=request)
        location = request.file().resolved_location()
        entry = request.expected_entry
        policy = self._runtime.policy(request=request)
        return Invocation.resolve(
            project_id=self._project_id,
            model_id=None,
            operation="ingest_source" if request.source_id is None else "ingest_source_revision",
            actor=actor,
            key=request.idempotency_key,
            intent=(
                name,
                display_name,
                None if request.source_id is None else request.source_id.value,
                location.reader,
                location.path,
                request.source.model_dump_json(exclude={"path", "location"}),
                reader_scope(reader=reader),
                store_name,
                store_binding,
                None if entry is None else (entry.provider_item_id, entry.provider_version),
                *(
                    (policy.value, None if request.inspected is None else request.inspected.version)
                    if policy is not None
                    else ()
                ),
            ),
        )

    async def _claim(
        self,
        *,
        request: CaptureRequest,
        invocations: Sequence[Invocation],
        transaction: SourceTransaction,
    ) -> tuple[tuple[Invocation, Lease], ...] | AcquiredRevision:
        pending: list[tuple[Invocation, Lease]] = []
        recorded: OperationOutcome | None = None
        owner = uuid4().hex
        for invocation in dict.fromkeys(invocations):
            result = await transaction.operations.claim(invocation=invocation, owner=owner)
            if isinstance(result, OperationOutcome):
                if result.resource_kind != "source_ingestion" or (
                    recorded is not None and result != recorded
                ):
                    raise IdempotencyConflictError
                recorded = result
            else:
                pending.append((invocation, result))
        if recorded is None:
            return tuple(pending)
        for invocation, lease in pending:
            await transaction.operations.complete(
                invocation=invocation,
                lease=lease,
                outcome=recorded,
            )
        return await self._replay(request=request, transaction=transaction, recorded=recorded)

    async def _replay(
        self, *, request: CaptureRequest, transaction: SourceTransaction, recorded: OperationOutcome
    ) -> AcquiredRevision:
        result, profile = await transaction.sources.result(
            project_id=self._project_id, key=recorded.resource_id
        )
        if recorded.resource_version is not None and recorded.resource_version != recorded_version(
            result=result, profile=profile
        ):
            raise IdempotencyConflictError
        if request.source_id is None:
            subject = await transaction.sources.get(
                project_id=self._project_id, source_id=result.source_id
            )
            if (subject.name, subject.display_name) != _source_intent(request=request):
                raise IdempotencyConflictError
        elif result.source_id != request.source_id:
            raise IdempotencyConflictError
        saved = None if result.intake is None else result.intake.policy_fingerprint
        if saved != self._runtime.policy(request=request):
            raise IdempotencyConflictError
        return AcquiredRevision(ingestion=result, profile=profile, content=None)

    async def _capture_source(
        self,
        *,
        request: CaptureRequest,
        transaction: SourceTransaction,
    ) -> Source:
        if request.source_id is not None:
            current = await transaction.sources.get(
                project_id=self._project_id,
                source_id=request.source_id,
            )
            request.guard(current=current)
            return current
        name, label = LookupNamingPolicy.resolve_names(
            name=request.name, display_name=request.display_name
        )
        if await transaction.sources.find_by_name(project_id=self._project_id, name=name):
            raise SourceAlreadyExistsError
        return Source(
            id=SourceId(value=uuid4().hex),
            project_id=self._project_id,
            name=name,
            display_name=label,
            version=1,
        )

    async def _guard_manifest_item(
        self,
        *,
        request: CaptureRequest,
        actor: str,
        transaction: SourceTransaction,
    ) -> CaptureRequest:
        key = request.idempotency_key
        if key is None or request.expected_entry is not None:
            return request
        content = await transaction.sources.manifest_for_item(project_id=self._project_id, key=key)
        if content is None:
            if request.document_limits is not None and is_document_child_key(key=key):
                raise IdempotencyConflictError
            return request
        manifest = SourceManifest.model_validate_json(content)
        if manifest.id.value.startswith("document-") != (request.document_limits is not None):
            raise IdempotencyConflictError
        for item in manifest.items:
            expected = item.input
            if expected is None or expected.idempotency_key != key:
                continue
            if (
                manifest.actor != actor
                or manifest.project_id != self._project_id
                or manifest.provider_scope
                != reader_scope(reader=self._runtime.reader(name=item.file.location.reader))
                or request.source_id is not None
                or expected.retain_original != request.retain_original
                or LookupNamingPolicy.resolve_names(
                    name=expected.name, display_name=expected.display_name
                )
                != _source_intent(request=request)
                or isinstance(expected.source, (ParsedSource, Statement))
                or expected.source.resolved_location() != request.file().resolved_location()
                or expected.source.model_dump_json(exclude={"path", "location"})
                != request.source.model_dump_json(exclude={"path", "location"})
            ):
                raise IdempotencyConflictError
            return replace(request, expected_entry=item.file)
        raise StaleStateError(message="Reload the frozen selection containing this file key.")

    def _require_recovery(self, *, intent: OriginalWriteIntent) -> None:
        self._runtime.require_copy()
        if (intent.document and not self._runtime.retain_parsed) or (
            intent.excerpts and not self._runtime.retain_excerpts
        ):
            raise RetentionDeniedError(
                message="Restore the authorized capture policy to recover this write."
            )

    async def ingest(
        self,
        *,
        actor: str,
        request: CaptureRequest,
        aliases: Sequence[CaptureRequest] = (),
        releasing: asyncio.Event | None = None,
    ) -> IngestedSource:
        """Replay before opening a file and commit the outcome under every equivalent key."""
        self._runtime.require_capture(request=request, aliases=aliases)
        if request.document_limits is None:
            if isinstance(request.source, PDF) and isinstance(request.source.pages, range):
                _ = request.source.selected_pages(max_pages=self._runtime.limits.max_pages)
            return await self._ingest(
                actor=actor, request=request, aliases=aliases, releasing=releasing
            )
        try:
            if request.inspected is not None and request.inspected.project_id != self._project_id:
                raise ScopeMismatchError
            limits = self._runtime.applicable_limits(
                source=request.source, limits=request.document_limits
            )
            request = replace(request, document_limits=limits)
            if not isinstance(request.source, (ParsedSource, Statement)):
                descriptor = request.file()
                require_profile(descriptor=descriptor)
                if isinstance(descriptor, PDF):
                    pages = descriptor.selected_pages(max_pages=self._runtime.limits.max_pages)
                    descriptor = descriptor.model_copy(update={"pages": pages})
                parser = self._runtime.parsers.get(descriptor.format)
                if parser is None:
                    raise MissingCapabilityError(
                        message="Configure a local parser for this document format."
                    )
                report, implementation = await self._runtime.inspect_parser(
                    parser=parser, descriptor=descriptor, limits=limits, document=True
                )
                request = replace(
                    request,
                    source=descriptor,
                    document_limits=report,
                    implementation=implementation,
                )
            return await self._ingest(
                actor=actor, request=request, aliases=aliases, releasing=releasing
            )
        except BoundExceededError as error:
            raise error.reported(
                limits=request.document_limits or self._runtime.source_limits
            ) from None
        except IdempotencyConflictError:
            raise IdempotencyConflictError(
                message=(
                    "Restore the original actor, source, selection, parser and policy "
                    "or explicitly reacquire with a new key."
                )
            ) from None

    async def _ingest(
        self,
        *,
        actor: str,
        request: CaptureRequest,
        aliases: Sequence[CaptureRequest],
        releasing: asyncio.Event | None,
    ) -> IngestedSource:
        if isinstance(request.source, (ParsedSource, Statement)):
            async with self._runtime.gate:
                return await self._ingest_payload(
                    actor=actor, request=request, aliases=aliases, releasing=releasing
                )
        reader = self._runtime.reader(name=request.file().resolved_location().reader)
        store_name = (
            self._runtime.default_original_store
            if request.retain_original is None
            else request.retain_original.store
        )
        destination = None if store_name is None else self._runtime.stores.get(store_name)
        async with source_transaction(resources=self._resources) as transaction:
            async with transaction.begin(read_only=True):
                guarded = [
                    await self._guard_manifest_item(
                        request=item, actor=actor, transaction=transaction
                    )
                    for item in (request, *aliases)
                ]
                request = guarded[0]
                invocations = tuple(
                    self._invocation(
                        actor=actor,
                        request=item,
                        reader=reader,
                        store_name=store_name,
                        store_binding=None if destination is None else destination.provider_scope,
                    )
                    for item in guarded
                )
            # Finish immutable manifest reads before acquiring the writer reservation.
            async with transaction.begin():
                claims = await self._claim(
                    request=request, invocations=invocations, transaction=transaction
                )
                if isinstance(claims, AcquiredRevision):
                    result = claims.ingestion
                    # A repeated digest on a revision retains its first origin,
                    # which can differ from the path used for reprocessing.
                    if request.source_id is None:
                        self._check_origin(request=request, reader=reader, result=result)
                    copy = result.retained_original
                    if (None if copy is None else copy.artifact.store) != store_name:
                        raise IdempotencyConflictError
                    _check_processing(
                        descriptor=request.file(), result=result, profile=claims.profile
                    )
                    return result
                intent = await self._copy_intent(claims=claims, transaction=transaction)
                if intent is not None:
                    self._require_recovery(intent=intent)
                    self._check_copy_request(
                        request=request, intent=intent, store_name=store_name, reader=reader
                    )
                source = (
                    await self._capture_source(request=request, transaction=transaction)
                    if intent is None
                    else intent.source
                )
                if store_name is not None and destination is None:
                    raise MissingCapabilityError(
                        message="Configure the selected immutable original store",
                    )
            active = _FileClaims(items=claims, releasing=releasing)

            async def renew() -> None:
                async with active.mutation:
                    async with transaction.begin():
                        renewed = tuple(
                            [
                                (
                                    item,
                                    await transaction.operations.renew(
                                        invocation=item, lease=lease
                                    ),
                                )
                                for item, lease in active.items
                            ]
                        )
                    active.items = renewed

            try:
                acquired, artifact, intent = await with_source_lease(
                    work=self._acquire_original(
                        request=request,
                        source=source,
                        reader=reader,
                        destination=destination,
                        intent=intent,
                        active=active,
                        transaction=transaction,
                        store_name=store_name,
                    ),
                    renew=renew,
                )
                return await self._commit(
                    captured=acquired.ingestion,
                    profile=acquired.profile,
                    artifact=artifact,
                    source=source,
                    claims=active.items,
                    transaction=transaction,
                    intent=intent,
                    document=acquired.document,
                    excerpts=acquired.excerpts,
                )
            except BaseException:
                await _release_claims(
                    transaction=transaction, claims=active.items, releasing=releasing
                )
                raise

    async def _acquire_original(  # noqa: PLR0913 - Preserve the exact capture and journal bindings.
        self,
        *,
        request: CaptureRequest,
        source: Source,
        reader: SourceReader,
        destination: OriginalStore | None,
        intent: OriginalWriteIntent | None,
        active: _FileClaims,
        transaction: SourceTransaction,
        store_name: str | None,
    ) -> tuple[AcquiredRevision, Artifact | None, OriginalWriteIntent | None]:
        async with self._runtime.gate, active.track_acquisition():
            if intent is None or destination is None:
                acquired = await self._acquire(request=request, source=source, reader=reader)
            else:
                acquired = AcquiredRevision(
                    ingestion=intent.ingestion,
                    profile=intent.profile,
                    content=None,
                    document=intent.document,
                    excerpts=intent.excerpts,
                )
            if destination is None or store_name is None:
                return acquired, None, intent
            if intent is None:
                intent = self._requested_copy(
                    store_name=store_name, source=source, acquired=acquired, claims=active.items
                )
                async with active.mutation:
                    active.items = await self._reserve_copy(
                        claims=active.items, transaction=transaction, intent=intent
                    )
            artifact = await self._retain(
                destination=destination,
                intent=intent,
                provided=acquired.content,
                capture=request,
                reader=reader,
            )
        return acquired, artifact, intent

    def _capture_payload(
        self,
        *,
        request: CaptureRequest,
        actor: str,
    ) -> tuple[ParsedPayload | StatementPayload, bytes]:
        source = request.source
        limits = self._runtime.limits
        if isinstance(source, Statement):
            statement = StatementMapper.from_statement(
                statement=source, actor=actor, recorded_at=datetime.now(tz=UTC)
            )
            return statement, canonical_statement(payload=statement, limits=limits)
        if isinstance(source, ParsedSource):
            payload = source.capture()
            _ = self._runtime.parsed_resolver(provider=payload.origin.provider)
            canonical = canonical_capture(payload=payload, limits=limits)
            if request.document_limits is not None:
                require_table_coordinates(parts=payload.parts)
            return payload, canonical
        raise TypeError("Supply a typed statement or host capture")

    async def _ingest_payload(
        self,
        *,
        actor: str,
        request: CaptureRequest,
        aliases: Sequence[CaptureRequest],
        releasing: asyncio.Event | None,
    ) -> IngestedSource:
        if any(item.retain_original is not None for item in (request, *aliases)):
            raise SourceUnavailableError
        payload, canonical = self._capture_payload(request=request, actor=actor)
        digest = Hashing.hash_bytes(content=canonical)
        policy = self._runtime.policy(request=request)
        invocations = tuple(
            Invocation.resolve(
                project_id=self._project_id,
                model_id=None,
                operation="ingest_source" if item.source_id is None else "ingest_source_revision",
                actor=actor,
                key=item.idempotency_key,
                intent=payload_intent(
                    kind=request.source.format,
                    names=_source_intent(request=item),
                    digest=digest.value,
                    source_id=None if item.source_id is None else item.source_id.value,
                    guard=None
                    if policy is None
                    else (policy.value, None if item.inspected is None else item.inspected.version),
                ),
            )
            for item in (request, *aliases)
        )
        async with source_transaction(resources=self._resources) as transaction:
            async with transaction.begin(read_only=True):
                if not isinstance(transaction.sources, ParsedSourceRepository):
                    raise MissingCapabilityError(message="Configure supplied capture persistence")
                if isinstance(payload, StatementPayload) and not isinstance(
                    transaction.sources, StatementRepository
                ):
                    raise MissingCapabilityError(message="Configure statement capture persistence")
                for invocation in invocations:
                    if (
                        request.document_limits is not None
                        and is_document_child_key(key=invocation.idempotency_key)
                    ) or (
                        await transaction.sources.manifest_for_item(
                            project_id=self._project_id,
                            key=invocation.idempotency_key,
                        )
                        is not None
                    ):
                        raise IdempotencyConflictError
            async with transaction.begin():
                claims = await self._claim(
                    request=request, invocations=invocations, transaction=transaction
                )
                if isinstance(claims, AcquiredRevision):
                    if claims.ingestion.revision_id.value != digest.value:
                        raise IdempotencyConflictError
                    return claims.ingestion
                source = await self._capture_source(request=request, transaction=transaction)
            try:
                captured = (
                    capture_statement(source=source, payload=payload, canonical=canonical)
                    if isinstance(payload, StatementPayload)
                    else capture_host_payload(source=source, payload=payload, canonical=canonical)
                )
                captured = _authored_receipt(captured=captured, request=request, policy=policy)
                excerpts = (
                    capture_excerpts(evidence=captured.evidence, parts=payload.parts)
                    if isinstance(payload, ParsedPayload) and self._runtime.retain_excerpts
                    else ()
                )
                return await self._commit(
                    captured=captured,
                    profile=None,
                    artifact=None,
                    source=source,
                    transaction=transaction,
                    claims=claims,
                    intent=None,
                    payload=payload
                    if isinstance(payload, StatementPayload) or self._runtime.retain_parsed
                    else None,
                    excerpts=excerpts,
                )
            except BaseException:
                await _release_claims(transaction=transaction, claims=claims, releasing=releasing)
                raise

    @asynccontextmanager
    async def _capture_repository(
        self, *, revision: SourceRevision
    ) -> AsyncGenerator[CaptureRepository]:
        if revision.project_id != self._project_id:
            raise ScopeMismatchError
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            repository = transaction.sources
            if not isinstance(repository, CaptureRepository):
                raise MissingCapabilityError(message="Configure exact capture reads.")
            if (
                await repository.revision(
                    project_id=self._project_id,
                    source_id=revision.source_id,
                    revision_id=revision.revision_id,
                )
                != revision
            ):
                raise SourceRevisionMismatchError
            yield repository

    async def registered_capture(
        self, *, revision: SourceRevision, fingerprint: str, identity: ContentHash | None
    ) -> IngestedSource:
        """Resolve within the owning project without consulting the latest processing."""
        async with self._capture_repository(revision=revision) as repository:
            return await repository.registered_capture(
                revision=revision, fingerprint=fingerprint, identity=identity
            )

    async def pin_capture(self, *, inspected: IngestedSource) -> CapturePin:
        """Verify an inspected outcome without selecting a newer processing."""
        async with self._capture_repository(revision=inspected.revision) as repository:
            return await repository.pin_capture(inspected=inspected)

    async def load_capture(self, *, pin: CapturePin) -> tuple[RetainedExcerpt, ...]:
        """Resolve a bounded capture outside the transaction that verified its receipt."""
        limits = self._runtime.limits
        async with self._capture_repository(revision=pin.revision) as repository:
            records = await repository.capture_records(pin=pin, limit=MAX_RETAINED_BYTES)
        if not records.result.evidence:
            return ()
        with _report_bounds(limits=self._runtime.evidence_limits):
            if records.cached is not None:
                self._runtime.require_read(cached=records.cached, revision=pin.revision)
                return await run_parser(
                    parse=lambda: retained_excerpts(records=records, limits=limits)
                )
            origin = pin.revision.origin
            if isinstance(origin, FileOrigin):
                parsed = await self._parse_file_evidence(evidence=records.result.evidence[0])
                if parsed.coverage != pin.coverage:
                    raise SourceRevisionMismatchError
                return await run_parser(
                    parse=lambda: verify_file(
                        records=records,
                        excerpts=capture_excerpts(
                            evidence=records.result.evidence, parts=(*parsed.texts, *parsed.tables)
                        ),
                    )
                )
            if not isinstance(origin, ParsedSourceOrigin):
                raise EvidenceUnavailableError
            resolver = self._runtime.parsed_resolver(provider=origin.provider)
            async with self._runtime.gate, resolver.open(origin=origin, limits=limits) as payload:
                return await run_parser(
                    parse=lambda: host_excerpts(
                        result=records.result, payload=payload, limits=limits
                    )
                )

    async def _discovery_citations(self, *, revision: SourceRevision) -> tuple[Evidence, ...]:
        """Load a source capture that has no deferred units."""
        RuntimeTypeValidation.require_exact(
            value=revision, expected=SourceRevision, field="Source revision"
        )
        if revision.project_id != self._project_id:
            raise ScopeMismatchError
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            repository = transaction.sources
            inspected = await repository.revision(
                project_id=self._project_id,
                source_id=revision.source_id,
                revision_id=revision.revision_id,
            )
            if inspected != revision:
                raise SourceRevisionMismatchError
            if not isinstance(repository, CorpusRepository):
                raise MissingCapabilityError(message="Configure source citation inventory access")
            citations = await repository.citations(revision=revision)
            profile = await repository.profile(
                revision=revision,
                processing_fingerprint=citations[0].processing.fingerprint if citations else None,
            )
            if profile is not None and any(
                unit.status is CoverageStatus.DEFERRED for unit in profile.coverage
            ):
                raise ResourceLimitError(
                    message=(
                        "Source coverage has deferred units. "
                        "Reprocess the pinned original and resume discovery."
                    )
                )
            return citations

    async def get_evidence(self, *, evidence: Evidence) -> EvidenceContent:
        """Resolve the recorded citation against its exact retained or upstream content."""
        RuntimeTypeValidation.require_exact(value=evidence, expected=Evidence, field="Evidence")
        if evidence.source.project_id != self._project_id:
            raise ScopeMismatchError
        recorded, cached = await self._read_citation(evidence=evidence)
        limits = self._runtime.limits
        with _report_bounds(limits=self._runtime.evidence_limits):
            if isinstance(cached, RetainedExcerpt):
                return resolve_excerpt(evidence=recorded, excerpt=cached, limits=limits)
            if isinstance(cached, StatementPayload):
                return resolve_statement(evidence=recorded, payload=cached, limits=limits)
            if isinstance(cached, ParsedPayload):
                return resolve_host_content(evidence=recorded, payload=cached, limits=limits)
            if isinstance(cached, RetainedDocument):
                return resolve_document(evidence=recorded, document=cached, limits=limits)
            origin = recorded.source.origin
            if isinstance(origin, FileOrigin):
                parsed = await self._parse_file_evidence(evidence=recorded)
                return parsed.resolve(evidence=recorded)
            if not isinstance(origin, ParsedSourceOrigin):
                raise EvidenceUnavailableError
            resolver = self._runtime.parsed_resolver(provider=origin.provider)
            try:
                async with (
                    self._runtime.gate,
                    resolver.open(origin=origin, limits=limits) as resolved,
                ):
                    return resolve_host_content(evidence=recorded, payload=resolved, limits=limits)
            except (OSError, SourceUnavailableError):
                raise EvidenceUnavailableError from None

    async def iter_evidence(
        self, *, revision: SourceRevision, pinned: Sequence[Evidence] | None = None
    ) -> AsyncGenerator[EvidenceContent]:
        """Resolve the selected capture once across all citations in a discovery operation."""
        citations = await self._discovery_citations(revision=revision) if pinned is None else pinned
        if not citations:
            return
        if any(citation.source != revision for citation in citations):
            raise SourceRevisionMismatchError
        first = citations[0]
        if isinstance(revision.origin, FileOrigin) and all(
            item.source == revision and item.processing == first.processing for item in citations
        ):
            _, cached = await self._read_citation(evidence=first)
            if isinstance(cached, RetainedDocument):
                if cached.source != revision or cached.fingerprint != first.processing.fingerprint:
                    raise SourceRevisionMismatchError
                parts = cached.parts
            elif cached is None:
                parsed = await self._parse_file_evidence(evidence=first)
                parts = (*parsed.texts, *parsed.tables)
            else:
                parts = ()
            if parts:
                for excerpt in iter_excerpts(evidence=citations, parts=parts):
                    with _report_bounds(limits=self._runtime.evidence_limits):
                        content = resolve_excerpt(
                            evidence=excerpt.evidence,
                            excerpt=excerpt,
                            limits=self._runtime.limits,
                        )
                    yield content
                return
        for citation in citations:
            yield await self.get_evidence(evidence=citation)

    async def _read_citation(
        self, *, evidence: Evidence
    ) -> tuple[
        Evidence, ParsedPayload | StatementPayload | RetainedDocument | RetainedExcerpt | None
    ]:
        recorded, cached = await self._lookup_citation(evidence=evidence)
        if cached is not None:
            self._runtime.require_read(cached=cached, revision=recorded.source)
        return recorded, cached

    async def _lookup_citation(
        self,
        *,
        evidence: Evidence,
    ) -> tuple[
        Evidence, ParsedPayload | StatementPayload | RetainedDocument | RetainedExcerpt | None
    ]:
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            recorded = await recorded_citation(
                repository=transaction.sources,
                project_id=self._project_id,
                expected=evidence,
            )
            if isinstance(transaction.sources, ExcerptRepository):
                excerpt = await transaction.sources.excerpt(evidence=recorded)
                if excerpt is not None:
                    return recorded, excerpt
            origin = recorded.source.origin
            if isinstance(origin, FileOrigin):
                document = (
                    await transaction.sources.document(processing=recorded.processing)
                    if isinstance(transaction.sources, DocumentRepository)
                    else None
                )
                return recorded, document
            if isinstance(origin, StatementOrigin):
                if not isinstance(transaction.sources, StatementRepository):
                    raise MissingCapabilityError(message="Configure statement capture persistence")
                return recorded, await transaction.sources.statement(revision=recorded.source)
            if not isinstance(transaction.sources, ParsedSourceRepository):
                raise MissingCapabilityError(message="Configure parsed source persistence")
            return recorded, await transaction.sources.payload(revision=recorded.source)

    async def _parse_file_evidence(self, *, evidence: Evidence) -> FileParsing:
        try:
            return await self._read_file_capture(evidence=evidence)
        except SourceNotFoundError:
            raise EvidenceUnavailableError from None

    async def _read_file_capture(self, *, evidence: Evidence) -> FileParsing:
        self._runtime.require(
            action=DataAction.PROCESS,
            category=DataCategory.ORIGINAL,
            reference=evidence.source.revision_id.value,
        )
        processing = evidence.processing
        origin = evidence.source.origin
        if processing.parser_options is None or not isinstance(origin, FileOrigin):
            raise EvidenceUnavailableError
        payload = _PARSER_OPTIONS.validate_json(processing.parser_options)
        payload["location"] = {"reader": origin.reader, "path": origin.location}
        descriptor = _FILE_DESCRIPTOR.validate_json(CanonicalJson.encode(value=payload))
        parser = self._runtime.parsers.get(descriptor.format)
        missing = "Configure the parser version recorded by this citation."
        if parser is None:
            raise MissingCapabilityError(message=missing)
        document = processing.fingerprint.startswith(DOCUMENT_FINGERPRINT)
        report, implementation = await self._runtime.inspect_parser(
            parser=parser,
            descriptor=descriptor,
            limits=self._runtime.evidence_limits,
            document=document,
        )
        if implementation != (processing.parser_id, processing.parser_version):
            raise MissingCapabilityError(message=missing)
        revision = evidence.source
        digest = ContentHash(value=revision.revision_id.value)
        async with AsyncExitStack() as stack:
            _ = stack.enter_context(_report_bounds(limits=report))
            try:
                acquired = await stack.enter_async_context(
                    self._open_original(revision=revision, digest=digest),
                )
            except (SourceNotFoundError, SourceRevisionMismatchError, MissingCapabilityError):
                acquired = await stack.enter_async_context(
                    self._open_retained_original(revision=revision, origin=origin, digest=digest),
                )
                if acquired is None:
                    raise
            limits = self._runtime.limits
            content = await _checked_content(
                acquired=acquired, descriptor=descriptor, limits=limits, document=document
            )
            if document:
                normalized = await self._runtime.normalize(
                    job=DocumentJob(
                        parser=parser,
                        descriptor=descriptor,
                        limits=limits,
                        revision=revision,
                        origin=acquired.origin,
                        digest=digest,
                        implementation=implementation,
                        reparse=True,
                    ),
                    content=content,
                    report=report,
                )
                if normalized.profile.processing != processing:
                    raise SourceRevisionMismatchError
                return normalized.parsed()
            parsed = await run_parser(
                parse=lambda: parse_file(
                    parser=parser,
                    acquired=acquired,
                    descriptor=descriptor,
                    limits=limits,
                    mode="reparse",
                ),
            )
            fingerprint = _format_fingerprint(descriptor=descriptor, implementation=implementation)
            if parsed.capture_fingerprint(configuration_fingerprint=fingerprint) != (
                processing.fingerprint
            ):
                raise EvidenceUnavailableError
            return parsed

    @asynccontextmanager
    async def _open_retained_original(
        self,
        *,
        revision: SourceRevision,
        origin: FileOrigin,
        digest: ContentHash,
    ) -> AsyncGenerator[AcquiredSource | None]:
        self._runtime.require(
            action=DataAction.READ,
            category=DataCategory.ORIGINAL,
            reference=revision.revision_id.value,
        )
        key = original_key(project_id=revision.project_id, digest=digest)
        async with self._runtime.gate:
            for store in self._runtime.stores.values():
                if not isinstance(store, ReadableOriginalStore):
                    continue
                content = await store.read_original(
                    key=key,
                    revision=revision,
                    max_bytes=self._runtime.limits.max_source_bytes,
                )
                if content is not None:
                    with BytesIO(content) as stream:
                        yield AcquiredSource(
                            stream=SourceBuffer(data=stream),
                            origin=origin,
                            byte_length=revision.byte_length,
                            content_hash=digest,
                        )
                    return
            yield None

    @staticmethod
    def _copy_key(*, invocation: Invocation) -> str:
        return Hashing.hash_json(value=(invocation.operation, invocation.idempotency_key)).value

    async def _copy_intent(
        self,
        *,
        claims: Sequence[tuple[Invocation, Lease]],
        transaction: SourceTransaction,
    ) -> OriginalWriteIntent | None:
        found: OriginalWriteIntent | None = None
        for invocation, _ in claims:
            observed = await transaction.sources.copy_intent(
                project_id=self._project_id,
                key=self._copy_key(invocation=invocation),
                actor=invocation.actor,
            )
            if observed is not None:
                if found is not None and found != observed:
                    raise IdempotencyConflictError
                found = observed
        return found

    @staticmethod
    def _check_origin(
        *, request: CaptureRequest, reader: SourceReader, result: IngestedSource
    ) -> None:
        location = request.file().resolved_location()
        origin = result.revision.origin
        entry = request.expected_entry
        if (
            not isinstance(origin, FileOrigin)
            or (location.reader, location.path, reader_scope(reader=reader))
            != (origin.reader, origin.location, origin.provider_scope)
            or not _matches_listing(entry=entry, origin=origin)
        ):
            raise IdempotencyConflictError

    @staticmethod
    def _check_copy_request(
        *,
        request: CaptureRequest,
        intent: OriginalWriteIntent,
        store_name: str | None,
        reader: SourceReader,
    ) -> None:
        """Check the original caller coordinates before resuming a retained write."""
        Sources._check_origin(request=request, reader=reader, result=intent.ingestion)
        _check_processing(
            descriptor=request.file(), result=intent.ingestion, profile=intent.profile
        )
        source = intent.source
        artifact = intent.artifact
        if artifact.store != store_name or artifact.key != original_key(
            project_id=source.project_id, digest=artifact.content_hash
        ):
            raise IdempotencyConflictError
        if request.source_id is not None:
            if source.id != request.source_id:
                raise IdempotencyConflictError
        elif (source.name, source.display_name) != _source_intent(request=request):
            raise IdempotencyConflictError

    def _requested_copy(
        self,
        *,
        store_name: str,
        source: Source,
        acquired: AcquiredRevision,
        claims: Sequence[tuple[Invocation, Lease]],
    ) -> OriginalWriteIntent:
        digest = ContentHash(value=acquired.ingestion.revision_id.value)
        key = original_key(project_id=source.project_id, digest=digest)
        artifact = Artifact(
            project_id=source.project_id, store=store_name, key=key, content_hash=digest
        )
        subject = copy_subject(
            source=source, result=acquired.ingestion, profile=acquired.profile, artifact=artifact
        )
        return OriginalWriteIntent(
            source=source,
            ingestion=acquired.ingestion,
            profile=acquired.profile,
            document=acquired.document,
            excerpts=acquired.excerpts,
            audit_id=copy_event(
                subject=subject, keys=(self._copy_key(invocation=item) for item, _ in claims)
            ),
            artifact=artifact,
        )

    async def _reserve_copy(
        self,
        *,
        claims: Sequence[tuple[Invocation, Lease]],
        transaction: SourceTransaction,
        intent: OriginalWriteIntent,
    ) -> tuple[tuple[Invocation, Lease], ...]:
        reserved: list[tuple[Invocation, Lease]] = []
        async with transaction.begin():
            for invocation, lease in claims:
                current = await transaction.operations.renew(invocation=invocation, lease=lease)
                reserved.append((invocation, current))
                await transaction.sources.reserve_copy(
                    project_id=self._project_id,
                    key=self._copy_key(invocation=invocation),
                    intent=intent,
                )
            invocation = claims[0][0]
            await transaction.audit.append(
                record=AuditRecord(
                    id=intent.audit_id,
                    project_id=self._project_id,
                    model_id=None,
                    action=AuditAction.COPY_SOURCE_ORIGINAL,
                    outcome=AuditOutcome.STARTED,
                    actor=invocation.actor,
                    recorded_at=datetime.now(tz=UTC),
                    before=(),
                    after=(),
                    requested_artifact=intent.artifact,
                ),
            )
        return tuple(reserved)

    async def _retain(
        self,
        *,
        destination: OriginalStore,
        intent: OriginalWriteIntent,
        provided: bytes | None,
        capture: CaptureRequest,
        reader: SourceReader,
    ) -> Artifact:
        expected = intent.artifact
        artifact = await destination.verify(
            project_id=self._project_id,
            key=expected.key,
            digest=expected.content_hash,
            byte_length=intent.ingestion.revision.byte_length,
        )
        if artifact is None:
            if provided is None:
                observed = await self._acquire(
                    request=capture,
                    source=intent.source,
                    reader=reader,
                    expected=intent.ingestion.revision,
                )
                if (
                    observed.ingestion.revision_id != intent.ingestion.revision_id
                    or observed.content is None
                ):
                    raise SourceRevisionMismatchError
                provided = observed.content
            artifact = await destination.put(
                project_id=self._project_id,
                key=expected.key,
                digest=expected.content_hash,
                content=provided,
            )
        if (
            artifact.project_id != expected.project_id
            or artifact.store != expected.store
            or artifact.key != expected.key
            or artifact.content_hash != expected.content_hash
        ):
            raise SourceRevisionMismatchError
        return artifact

    async def _acquire(
        self,
        *,
        request: CaptureRequest,
        source: Source,
        reader: SourceReader,
        expected: SourceRevision | None = None,
    ) -> AcquiredRevision:
        limits = self._runtime.limits
        descriptor = request.file()
        location = descriptor.resolved_location()
        parser = self._runtime.parsers.get(descriptor.format)
        async with _open_selected(
            reader=reader,
            location=location,
            limits=limits,
            expected=expected,
            expected_entry=request.expected_entry,
        ) as acquired:
            if (
                acquired.origin.reader != location.reader
                or acquired.origin.location != location.path
                or acquired.origin.provider_scope != reader_scope(reader=reader)
                or not _matches_listing(entry=request.expected_entry, origin=acquired.origin)
                or (
                    descriptor.expected_hash is not None
                    and descriptor.expected_hash != acquired.content_hash
                )
                or (
                    expected is not None
                    and expected.revision_id.value != acquired.content_hash.value
                )
            ):
                raise SourceRevisionMismatchError
            content = await _checked_content(
                acquired=acquired,
                descriptor=descriptor,
                limits=limits,
                document=request.document_limits is not None,
            )
            if parser is None and (
                (isinstance(descriptor, PDF) and descriptor.pages is not None)
                or (isinstance(descriptor, Excel) and descriptor.sheets is not None)
            ):
                raise MissingCapabilityError(
                    message="Configure a parser for the selected pages or sheets",
                )
            revision = SourceRevision(
                project_id=source.project_id,
                source_id=source.id,
                revision_id=SourceRevisionId(value=acquired.content_hash.value),
                byte_length=acquired.byte_length,
                origin=acquired.origin,
            )
            implementation = (
                ("original-only", "1")
                if parser is None
                else await run_blocking(call=lambda: parser_identity(parser=parser))
            )
            if request.implementation is not None and request.implementation != implementation:
                raise IdempotencyConflictError
            fingerprint = _format_fingerprint(descriptor=descriptor, implementation=implementation)
            profile, evidence, document, excerpts = None, (), None, ()
            normalized_digest = None
            if parser is not None and request.document_limits is not None:
                job = DocumentJob(
                    parser=parser,
                    descriptor=descriptor,
                    limits=limits,
                    revision=revision,
                    origin=acquired.origin,
                    digest=acquired.content_hash,
                    implementation=implementation,
                )
                return await self._normalize_document(request=request, job=job, content=content)
            if parser is not None:
                parsed = await run_parser(
                    parse=lambda: parse_file(
                        parser=parser,
                        acquired=acquired,
                        descriptor=descriptor,
                        limits=limits,
                    ),
                )
                fingerprint = parsed.capture_fingerprint(configuration_fingerprint=fingerprint)
                processing = ProcessingRecord(
                    source=revision,
                    fingerprint=fingerprint,
                    parser_id=implementation[0],
                    parser_version=implementation[1],
                )
                profile, evidence = await run_parser(
                    parse=lambda: parsed.capture(processing=processing, descriptor=descriptor),
                )
                normalized_digest = await run_parser(
                    parse=lambda: evidence_digest(
                        profile=profile,
                        excerpts=iter_excerpts(
                            evidence=evidence, parts=(*parsed.texts, *parsed.tables)
                        ),
                    ),
                )
                if self._runtime.retain_parsed:
                    document = parsed.retained_document(processing=processing)
                if self._runtime.retain_excerpts:
                    excerpts = capture_excerpts(
                        evidence=evidence, parts=(*parsed.texts, *parsed.tables)
                    )
        return AcquiredRevision(
            ingestion=IngestedSource(
                revision=revision,
                processing_fingerprint=fingerprint,
                normalized_evidence_digest=normalized_digest,
                evidence=evidence,
            ),
            profile=profile,
            content=content,
            document=document,
            excerpts=excerpts,
        )

    async def _normalize_document(
        self, *, request: CaptureRequest, job: DocumentJob, content: bytes
    ) -> AcquiredRevision:
        report = request.document_limits
        policy = self._runtime.policy(request=request)
        if report is None or policy is None:
            raise MissingCapabilityError(message="Configure document processing limits.")
        normalized = await self._runtime.normalize(job=job, content=content, report=report)
        profile = normalized.profile
        processing = profile.processing
        if (
            profile.source != job.revision
            or (processing.parser_id, processing.parser_version) != job.implementation
        ):
            raise SourceRevisionMismatchError
        captured = IngestedSource(
            revision=job.revision,
            processing_fingerprint=processing.fingerprint,
            normalized_evidence_digest=normalized.normalized_digest,
            evidence=normalized.evidence,
            intake=DocumentIntake(
                processing=processing,
                limits=report,
                policy_fingerprint=policy,
                coverage=tuple(profile.coverage),
                selected_pages=normalized.selected_pages,
                omitted=normalized.omitted,
            ),
        )
        return AcquiredRevision(
            ingestion=captured,
            profile=profile,
            content=content,
            document=normalized.parsed().retained_document(processing=processing)
            if self._runtime.retain_parsed
            else None,
            excerpts=capture_excerpts(
                evidence=normalized.evidence, parts=(*normalized.texts, *normalized.tables)
            )
            if self._runtime.retain_excerpts
            else (),
        )

    async def _renew_capture(
        self,
        *,
        claims: Sequence[tuple[Invocation, Lease]],
        transaction: SourceTransaction,
        intent: OriginalWriteIntent | None,
    ) -> list[tuple[Invocation, Lease]]:
        """Recheck the original reservation after external I/O and before recording effects."""
        renewed = [
            (item, await transaction.operations.renew(invocation=item, lease=lease))
            for item, lease in claims
        ]
        if intent is not None and intent != await self._copy_intent(
            claims=renewed, transaction=transaction
        ):
            raise IdempotencyConflictError
        return renewed

    async def _commit_identity(
        self,
        *,
        transaction: SourceTransaction,
        source: Source,
        captured: IngestedSource,
        invocation: Invocation,
    ) -> tuple[Source | None, Source, SourceRevision]:
        """Recheck the inspected source under the same writer as the versioned save."""
        prior = None
        revision = captured.revision
        if invocation.operation == "ingest_source_revision":
            prior = await transaction.sources.get(project_id=self._project_id, source_id=source.id)
            if captured.intake is not None and source != prior:
                raise StaleStateError(
                    message="Reload and inspect the current source before revising it."
                )
            existing = await transaction.sources.revision(
                project_id=self._project_id,
                source_id=source.id,
                revision_id=captured.revision_id,
            )
            if existing is None:
                source = prior.register_revision(revision=revision)
                await transaction.sources.save(source=source, expected_version=prior.version)
                await transaction.sources.add_revision(revision=revision)
            else:
                source, revision = prior, existing
        else:
            await transaction.sources.save(source=source, expected_version=None)
            await transaction.sources.add_revision(revision=revision)
        return prior, source, revision

    async def _commit(  # noqa: PLR0913 - Bind the exact capture and its transactional effects.
        self,
        *,
        captured: IngestedSource,
        profile: SourceProfile | None,
        artifact: Artifact | None,
        source: Source,
        claims: Sequence[tuple[Invocation, Lease]],
        transaction: SourceTransaction,
        intent: OriginalWriteIntent | None,
        payload: ParsedPayload | StatementPayload | None = None,
        document: RetainedDocument | None = None,
        excerpts: tuple[RetainedExcerpt, ...] = (),
    ) -> IngestedSource:
        async with transaction.begin():
            renewed = await self._renew_capture(
                claims=claims, transaction=transaction, intent=intent
            )
            invocation = renewed[0][0]
            prior, source, revision = await self._commit_identity(
                transaction=transaction,
                source=source,
                captured=captured,
                invocation=invocation,
            )
            copy = (
                None
                if artifact is None
                else OriginalCopy(
                    source=revision,
                    artifact=artifact,
                    verified_hash=artifact.content_hash,
                    copied_at=datetime.now(tz=UTC),
                )
            )
            result = _issued_receipt(captured=captured, revision=revision, copy=copy)
            if profile is not None and profile.source != revision:
                profile = replace(
                    profile,
                    source=revision,
                    processing=replace(profile.processing, source=revision),
                )
            if result.evidence:
                await self._record_evidence(
                    transaction=transaction,
                    result=result,
                    payload=payload,
                )
            if document is not None:
                if not isinstance(transaction.sources, DocumentRepository):
                    raise MissingCapabilityError(message="Configure retained document persistence")
                await transaction.sources.retain_document(
                    document=replace(document, source=revision),
                )
            if excerpts:
                await self._retain_excerpts(
                    repository=transaction.sources,
                    evidence=result.evidence,
                    excerpts=excerpts,
                )
            key = uuid4().hex
            await transaction.sources.add_result(
                project_id=self._project_id,
                key=key,
                result=result,
                profile=profile,
            )
            await transaction.audit.append(
                record=_audit_capture(
                    invocation=invocation, source=source, previous=prior, result=result
                ),
            )
            if intent is not None and artifact is not None:
                await transaction.audit.append(
                    record=AuditRecord(
                        id=AuditId(value=uuid4().hex),
                        project_id=self._project_id,
                        model_id=None,
                        action=AuditAction.COPY_SOURCE_ORIGINAL,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=invocation.actor,
                        recorded_at=datetime.now(tz=UTC),
                        before=(),
                        after=(artifact,),
                        parent_id=intent.audit_id,
                    )
                )
            outcome = OperationOutcome(
                resource_kind="source_ingestion",
                resource_id=key,
                resource_version=recorded_version(result=result, profile=profile),
            )
            for item, lease in renewed:
                await transaction.operations.complete(invocation=item, lease=lease, outcome=outcome)
            return result

    @staticmethod
    async def _retain_excerpts(
        *,
        repository: SourceRepository,
        evidence: Sequence[Evidence],
        excerpts: Sequence[RetainedExcerpt],
    ) -> None:
        if not isinstance(repository, ExcerptRepository):
            raise MissingCapabilityError(message="Configure evidence excerpt persistence")
        citations = {item.id: item for item in evidence}
        for excerpt in excerpts:
            await repository.retain_excerpt(
                excerpt=replace(excerpt, evidence=citations[excerpt.evidence.id]),
            )

    @staticmethod
    async def _record_evidence(
        *,
        transaction: SourceTransaction,
        result: IngestedSource,
        payload: ParsedPayload | StatementPayload | None,
    ) -> None:
        if not isinstance(transaction.sources, ParsedSourceRepository):
            raise MissingCapabilityError(message="Configure source citation persistence")
        for evidence in result.evidence:
            await transaction.sources.add_evidence(evidence=evidence)
        if payload is None:
            return
        origin = result.revision.origin
        if isinstance(payload, StatementPayload):
            if not isinstance(origin, StatementOrigin):
                raise SourceRevisionMismatchError
            if not isinstance(transaction.sources, StatementRepository):
                raise MissingCapabilityError(message="Configure statement capture persistence")
            await transaction.sources.retain_statement(
                revision=result.revision,
                payload=replace(payload, origin=origin),
            )
        else:
            if not isinstance(origin, ParsedSourceOrigin):
                raise SourceRevisionMismatchError
            await transaction.sources.retain_payload(
                revision=result.revision,
                payload=replace(payload, origin=origin),
            )

    async def get(self, *, name: str | None, source_id: SourceId | None) -> Source:
        """Resolve exactly one scoped source selector."""
        if (name is None) == (source_id is None):
            raise ValueError("Supply exactly one source name or ID")
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            if source_id is not None:
                RuntimeTypeValidation.require_exact(
                    value=source_id, expected=SourceId, field="Source ID"
                )
                return await transaction.sources.get(
                    project_id=self._project_id, source_id=source_id
                )
            if name is None:
                raise ValueError("Supply a source name or ID")
            LookupNamingPolicy.require_lookup_name(name=name)
            source = await transaction.sources.find_by_name(project_id=self._project_id, name=name)
            if source is None:
                raise SourceNotFoundError
            return source

    async def list(self, *, limit: int, cursor: PageCursor | None) -> Page[Source]:
        """Read a page of detached source identities."""
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            return await transaction.sources.list(
                project_id=self._project_id, limit=limit, cursor=cursor
            )

    @asynccontextmanager
    async def _open_original(
        self, *, revision: SourceRevision, digest: ContentHash
    ) -> AsyncGenerator[AcquiredSource]:
        origin = revision.origin
        if not isinstance(origin, FileOrigin):
            raise TypeError("Select a file-based source revision to copy original bytes")
        reader = self._runtime.reader(name=origin.reader)
        if origin.provider_scope != reader_scope(reader=reader):
            raise SourceRevisionMismatchError
        location = ReaderLocation(reader=origin.reader, path=origin.location)
        limits = self._runtime.limits
        try:
            async with (
                self._runtime.gate,
                reader.open(
                    location=location,
                    limits=limits,
                    expected=revision,
                ) as acquired,
            ):
                if (
                    acquired.origin.reader != origin.reader
                    or acquired.origin.provider_scope != origin.provider_scope
                    or acquired.origin.location != origin.location
                    or acquired.origin.provider_version != origin.provider_version
                    or acquired.origin.listing_version != origin.listing_version
                    or acquired.byte_length != revision.byte_length
                    or acquired.content_hash != digest
                ):
                    raise SourceRevisionMismatchError
                yield acquired
        except OSError:
            raise SourceReadError(
                message="Open the exact original using its configured reader."
            ) from None

    async def _original_bytes(self, *, revision: SourceRevision, digest: ContentHash) -> bytes:
        async with self._open_original(revision=revision, digest=digest) as acquired:
            return await run_blocking(
                call=lambda: _raw_bytes(
                    acquired=acquired, max_bytes=self._runtime.limits.max_source_bytes
                )
            )

    async def copy_original(
        self,
        *,
        actor: str,
        revision: SourceRevision,
        destination: CopyTo,
        idempotency_key: str | None,
    ) -> OriginalCopy:
        """Verify the registered original and journal a separate immutable copy."""
        self._runtime.require_copy()
        RuntimeTypeValidation.require_exact(
            value=revision, expected=SourceRevision, field="Source revision"
        )
        RuntimeTypeValidation.require_exact(
            value=destination, expected=CopyTo, field="Original copy destination"
        )
        TextValidation.require_text(value=actor, field="Actor")
        if revision.project_id != self._project_id:
            raise ScopeMismatchError
        if not isinstance(revision.origin, FileOrigin):
            raise TypeError("Select a file-based source revision to copy original bytes")
        async with source_transaction(resources=self._resources) as transaction:
            async with transaction.begin():
                registered = await transaction.sources.revision(
                    project_id=self._project_id,
                    source_id=revision.source_id,
                    revision_id=revision.revision_id,
                )
                if registered != revision:
                    raise SourceRevisionMismatchError
            return await self._copy_original(
                delivery=DeliverArtifactService(
                    audit=transaction.audit,
                    operations=transaction.operations,
                    transaction=transaction,
                ),
                revision=revision,
                destination=destination,
                actor=actor,
                idempotency_key=idempotency_key,
            )

    async def _copy_original(
        self,
        *,
        delivery: DeliverArtifact,
        revision: SourceRevision,
        destination: CopyTo,
        actor: str,
        idempotency_key: str | None,
    ) -> OriginalCopy:
        store = self._runtime.stores.get(destination.store)
        if store is None:
            raise MissingCapabilityError(message="Configure the selected original store")
        digest = ContentHash(value=revision.revision_id.value)
        key = original_key(project_id=self._project_id, digest=digest)
        expected = Artifact(
            project_id=self._project_id, store=destination.store, key=key, content_hash=digest
        )

        async def lookup() -> Artifact | None:
            return await store.verify(
                project_id=self._project_id,
                key=key,
                digest=digest,
                byte_length=revision.byte_length,
            )

        async def verified(artifact: Artifact) -> bool:
            return await lookup() == artifact

        async def write(*, retry: bool) -> Artifact:
            if retry and (existing := await lookup()) is not None:
                return existing
            content = await self._original_bytes(revision=revision, digest=digest)
            return await store.put(
                project_id=self._project_id,
                key=key,
                digest=digest,
                content=content,
            )

        result = await delivery.deliver(
            request=DeliverArtifactCommand(
                action=AuditAction.COPY_SOURCE_ORIGINAL,
                actor=actor,
                idempotency_key=idempotency_key,
                intent=(
                    store.provider_scope,
                    RecordCodec.to_value(value=revision),
                    RecordCodec.to_value(value=expected),
                ),
                requested=expected,
                resource=AuditResource(
                    resource_id=revision.revision_id,
                    revision=None,
                    content_hash=digest,
                ),
            ),
            write=write,
            verify=verified,
        )
        return OriginalCopy(
            source=revision,
            artifact=result.artifact,
            verified_hash=digest,
            copied_at=result.recorded_at,
        )

    async def get_revision(
        self, *, source_id: SourceId, revision_id: SourceRevisionId
    ) -> SourceRevision:
        """Read an exact revision without touching its original bytes."""
        RuntimeTypeValidation.require_exact(value=source_id, expected=SourceId, field="Source ID")
        RuntimeTypeValidation.require_exact(
            value=revision_id, expected=SourceRevisionId, field="Revision ID"
        )
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            _ = await transaction.sources.get(project_id=self._project_id, source_id=source_id)
            result = await transaction.sources.revision(
                project_id=self._project_id,
                source_id=source_id,
                revision_id=revision_id,
            )
            if result is None:
                raise SourceNotFoundError
            return result

    async def list_revisions(
        self,
        *,
        source_id: SourceId,
        limit: int,
        cursor: PageCursor | None,
    ) -> Page[SourceRevision]:
        """Read exact revisions ordered by acceptance."""
        RuntimeTypeValidation.require_exact(value=source_id, expected=SourceId, field="Source ID")
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(read_only=True),
        ):
            _ = await transaction.sources.get(project_id=self._project_id, source_id=source_id)
            return await transaction.sources.list_revisions(
                project_id=self._project_id,
                source_id=source_id,
                limit=limit,
                cursor=cursor,
            )

    async def profile(
        self, *, actor: str, revision: SourceRevision, processing_fingerprint: str | None
    ) -> SourceProfile:
        """Return the recorded profile of this exact revision and audit the inspection."""
        TextValidation.require_text(value=actor, field="Actor")
        RuntimeTypeValidation.require_exact(
            value=revision, expected=SourceRevision, field="Source revision"
        )
        if processing_fingerprint is not None:
            TextValidation.require_text(
                value=processing_fingerprint, field="Processing fingerprint"
            )
        if revision.project_id != self._project_id:
            raise ScopeMismatchError
        async with (
            source_transaction(resources=self._resources) as transaction,
            transaction.begin(),
        ):
            current = await transaction.sources.revision(
                project_id=self._project_id,
                source_id=revision.source_id,
                revision_id=revision.revision_id,
            )
            if current != revision:
                raise SourceRevisionMismatchError
            profile = await transaction.sources.profile(
                revision=revision, processing_fingerprint=processing_fingerprint
            )
            if profile is None:
                raise MissingCapabilityError(
                    message="Capture this exact revision with a configured format parser",
                )
            await transaction.audit.append(
                record=AuditRecord(
                    id=AuditId(value=uuid4().hex),
                    project_id=self._project_id,
                    model_id=None,
                    action=AuditAction.PROFILE_SOURCE,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=actor,
                    recorded_at=datetime.now(tz=UTC),
                    before=(),
                    after=(
                        AuditResource(
                            resource_id=revision.revision_id,
                            revision=None,
                            content_hash=Hashing.hash_json(
                                value=RecordCodec.to_value(value=profile)
                            ),
                        ),
                    ),
                )
            )
            return profile
