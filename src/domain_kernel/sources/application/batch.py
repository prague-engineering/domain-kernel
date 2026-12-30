"""Capture complete folder selections before running bounded independent ingestions."""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal, final
from uuid import uuid4

from domain_kernel.projects.domain.identifiers.project_id import ProjectId  # noqa: TC001 - Manifest schema.
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.idempotency.operation_in_progress_error import (
    OperationInProgressError,
)
from domain_kernel.shared.application.idempotency.operation_outcome import OperationOutcome
from domain_kernel.shared.diagnostics.issue import Issue
from domain_kernel.shared.domain.entities.audit_record import AuditRecord
from domain_kernel.shared.domain.enums.audit_action import AuditAction
from domain_kernel.shared.domain.enums.audit_outcome import AuditOutcome
from domain_kernel.shared.domain.policies.limit_policy import scope_budget
from domain_kernel.shared.domain.policies.lookup_naming_policy import LookupNamingPolicy
from domain_kernel.shared.domain.value_objects.audit_resource import AuditResource
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.retention_denied_error import RetentionDeniedError
from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.audit_id import AuditId
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.application.contracts import (
    CSV,
    PDF,
    BatchIngestionResult,
    Document,
    Excel,
    IngestionFailure,
    IngestionStage,
    IngestionSuccess,
    Ontology,
    ParsedSource,
    ReaderLocation,
    SourceEntry,
    SourceEntryKind,
    SourceFolder,
    SourceInput,
    Statement,
    Word,
    document_input,
    document_names,
)
from domain_kernel.sources.application.deadlines import supervise
from domain_kernel.sources.application.manifests import (
    ManifestItem,
    ManifestPayload,
    SourceManifest,
    child_request_key,
)
from domain_kernel.sources.application.ports import WindowedSourceReader
from domain_kernel.sources.application.service import (
    CaptureRequest,
    reader_scope,
    source_transaction,
    with_source_lease,
)
from domain_kernel.sources.domain.bounds import BoundExceededError
from domain_kernel.sources.domain.document_formats import (
    DocumentFormat,
    document_extension,
    infer_document_format,
)
from domain_kernel.sources.domain.errors.source_already_exists_error import SourceAlreadyExistsError
from domain_kernel.sources.domain.errors.source_not_found_error import SourceNotFoundError
from domain_kernel.sources.domain.errors.source_revision_mismatch_error import (
    SourceRevisionMismatchError,
)
from domain_kernel.sources.domain.errors.source_unavailable_error import SourceUnavailableError
from domain_kernel.sources.domain.identifiers.source_manifest_id import SourceManifestId
from domain_kernel.sources.domain.parsed_codec import canonical_capture
from domain_kernel.sources.domain.paths import excluded_folder, matches_globs

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from domain_kernel.limits import LimitReport
    from domain_kernel.shared.application.protocols.transaction import Transaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.shared.errors.domain_kernel_error import DomainKernelError
    from domain_kernel.sources.application.contracts import FileDescriptor
    from domain_kernel.sources.application.ports import SourceReader
    from domain_kernel.sources.application.service import SourceRuntime, Sources
    from domain_kernel.sources.domain.models import ProcessingLimits

_FILE_ERRORS = (
    SourceNotFoundError,
    SourceReadError,
    SourceUnavailableError,
    SourceAlreadyExistsError,
    SourceRevisionMismatchError,
    StaleStateError,
    ResourceLimitError,
    MissingCapabilityError,
    OperationInProgressError,
    IdempotencyConflictError,
)

_LIST_ERRORS = (
    SourceNotFoundError,
    SourceReadError,
    ResourceLimitError,
    MissingCapabilityError,
    StaleStateError,
    OperationInProgressError,
)


_DEFAULT_PAGE_SIZE = 100


async def _await_operation[T](
    *,
    work: asyncio.Task[T],
    releasing: asyncio.Event,
    stop: Callable[[], None] | None = None,
) -> T:
    """Cancel live work once and let errors survive claim release and session close."""
    try:
        _ = await asyncio.wait((work,))
    except asyncio.CancelledError:
        if stop is not None:
            stop()
        if not releasing.is_set():
            _ = work.cancel()
        while not work.done():
            with suppress(asyncio.CancelledError):
                _ = await asyncio.wait((work,))
        if not work.cancelled():
            _ = work.result()
        raise
    return work.result()


@dataclass(slots=True)
class _ListingBudget:
    maximum: int
    files: int | None
    used: int = 0

    def account(self, *, size: int) -> None:
        self.used += size
        if self.used > self.maximum:
            raise BoundExceededError(
                path="source_selection.max_listing_entries",
                observed=self.used,
                message="Choose a folder selection with fewer entries",
            )

    def matched(self, *, count: int) -> None:
        if self.files is not None and count > self.files:
            raise BoundExceededError(
                path="source_selection.max_files",
                observed=count,
                message="Select fewer files in this batch.",
            )


@contextmanager
def _listing_errors(*, previous: int) -> Generator[None]:
    """Report one reader page in the context of the whole folder selection."""
    try:
        yield
    except TimeoutError:
        raise
    except OSError:
        raise SourceReadError(
            message="Check read access to the folder through its configured reader."
        ) from None
    except BoundExceededError as error:
        if error.path != "source_selection.max_listing_entries" or error.observed is None:
            raise
        raise BoundExceededError(
            path=error.path, observed=previous + int(error.observed), message=str(error)
        ) from None


_FILE_FORMATS: dict[DocumentFormat, type[PDF | CSV | Word | Excel]] = {
    DocumentFormat.PDF: PDF,
    DocumentFormat.CSV: CSV,
    DocumentFormat.XLSX: Excel,
    DocumentFormat.DOCX: Word,
}
_ONTOLOGY_FORMATS: dict[str, Literal["rdfxml", "turtle", "ntriples", "jsonld"]] = {
    ".rdf": "rdfxml",
    ".owl": "rdfxml",
    ".ttl": "turtle",
    ".nt": "ntriples",
    ".jsonld": "jsonld",
}


@dataclass(frozen=True, kw_only=True)
class _Selected:
    input: SourceInput
    entry: SourceEntry | None = None

    def capture(self, *, limits: LimitReport | None) -> CaptureRequest:
        return CaptureRequest(
            source=self.input.source,
            name=self.input.name,
            display_name=self.input.display_name,
            retain_original=self.input.retain_original,
            idempotency_key=self.input.idempotency_key,
            expected_entry=self.entry,
            document_limits=limits,
        )


@dataclass(slots=True)
class _Job:
    selected: _Selected
    aliases: list[_Selected] = field(default_factory=list)
    result: IngestionSuccess | IngestionFailure | None = None

    def outcome(self) -> IngestionSuccess | IngestionFailure:
        """Require one outcome for every admitted job on a normal return."""
        if self.result is None:
            raise RuntimeError("Source ingestion finished without an item result")
        return self.result


@final
class SourceBatch:
    """Materialize frozen manifest selections and process them with fixed worker counts."""

    def __init__(
        self,
        *,
        project_id: ProjectId,
        resources: UnitOfWorkFactory[Transaction],
        runtime: SourceRuntime,
        sources: Sources,
        document_limits: LimitReport | None = None,
    ) -> None:
        """Share the client's reader gates and the project ingestion service."""
        self._project_id = project_id
        self._resources = resources
        self._runtime = runtime
        self._sources = sources
        self._document_limits = document_limits

    async def _manifest(
        self,
        *,
        actor: str,
        folder: SourceFolder,
        budget: _ListingBudget,
        releasing: asyncio.Event,
    ) -> SourceManifest:
        reader = self._runtime.reader(name=folder.location.reader)
        request = Invocation.resolve(
            project_id=self._project_id,
            model_id=None,
            actor=actor,
            operation="capture_source_manifest",
            key=folder.idempotency_key,
            intent=(
                reader_scope(reader=reader),
                folder.model_dump_json(exclude={"idempotency_key"}),
                *(("documents",) if self._document_limits is not None else ()),
            ),
        )
        async with source_transaction(resources=self._resources) as transaction:
            async with transaction.begin():
                claim = await transaction.operations.claim(invocation=request, owner=uuid4().hex)
                if isinstance(claim, OperationOutcome):
                    data = await transaction.sources.manifest(
                        project_id=self._project_id,
                        identifier=SourceManifestId(value=claim.resource_id),
                    )
                    manifest = SourceManifest.model_validate_json(data)
                    if (
                        manifest.request_hash != request.request_hash
                        or manifest.id.value != claim.resource_id
                    ):
                        raise StaleStateError(
                            message="Reload the original complete folder manifest"
                        )
                    budget.matched(count=len(manifest.items))
                    return manifest
            active = claim

            async def renew() -> None:
                nonlocal active
                async with transaction.begin():
                    refreshed = await transaction.operations.renew(invocation=request, lease=active)
                active = refreshed

            try:
                manifest = await with_source_lease(
                    work=self._select_manifest(
                        request=request, folder=folder, reader=reader, budget=budget
                    ),
                    renew=renew,
                )
                async with transaction.begin():
                    renewed = await transaction.operations.renew(invocation=request, lease=active)
                    await transaction.sources.add_manifest(
                        project_id=self._project_id,
                        identifier=manifest.id,
                        content=manifest.model_dump_json().encode(),
                        entry_keys=tuple(
                            item.input.idempotency_key
                            for item in manifest.items
                            if item.input is not None and item.input.idempotency_key is not None
                        ),
                    )
                    await transaction.audit.append(
                        record=AuditRecord(
                            id=AuditId(value=uuid4().hex),
                            project_id=self._project_id,
                            model_id=None,
                            action=AuditAction.CAPTURE_SOURCE_MANIFEST,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            recorded_at=manifest.created_at,
                            before=(),
                            after=(
                                AuditResource(
                                    resource_id=manifest.id,
                                    revision=None,
                                    content_hash=manifest.content_hash,
                                ),
                            ),
                        ),
                    )
                    await transaction.operations.complete(
                        invocation=request,
                        lease=renewed,
                        outcome=OperationOutcome(
                            resource_kind="source_manifest", resource_id=manifest.id.value
                        ),
                    )
            except BaseException:
                releasing.set()
                with suppress(StaleStateError):
                    async with transaction.begin():
                        await transaction.operations.release(invocation=request, lease=active)
                raise
            else:
                return manifest

    async def _select_manifest(
        self,
        *,
        request: Invocation,
        folder: SourceFolder,
        reader: SourceReader,
        budget: _ListingBudget,
    ) -> SourceManifest:
        """Wait outside the traversal clock and build the selection outside a transaction."""
        limits = self._document_limits or self._runtime.source_limits
        async with self._runtime.gate:
            entries = await supervise(
                limit=limits["source_selection.listing_timeout_seconds"],
                work=SourceBatch._expand(
                    selection=folder, reader=reader, runtime=self._runtime, budget=budget
                ),
            )
        identity = SourceManifestId(
            value=("document-" if self._document_limits else "") + uuid4().hex
        )
        content = ManifestPayload(
            id=identity,
            project_id=self._project_id,
            provider_scope=reader_scope(reader=reader),
            selection=folder,
            actor=request.actor,
            request_hash=request.request_hash,
            created_at=datetime.now(tz=UTC),
            items=tuple(
                self._folder_item(entry=item, folder=folder, manifest_id=identity)
                for item in entries
            ),
        )
        return SourceManifest(
            id=identity,
            project_id=content.project_id,
            provider_scope=content.provider_scope,
            selection=content.selection,
            actor=content.actor,
            request_hash=content.request_hash,
            created_at=content.created_at,
            items=content.items,
            content_hash=content.fingerprint(),
        )

    async def _list_folder(
        self, *, actor: str, folder: SourceFolder, budget: _ListingBudget, releasing: asyncio.Event
    ) -> SourceManifest | IngestionFailure:
        """Resolve ordinary listing failures inside the cancellable operation."""
        try:
            return await self._manifest(
                actor=actor, folder=folder, budget=budget, releasing=releasing
            )
        except _LIST_ERRORS as error:
            return SourceBatch._failure(
                selection=folder,
                stage=IngestionStage.LISTING,
                error=error.reported(limits=self._document_limits or self._runtime.source_limits)
                if isinstance(error, BoundExceededError)
                else error,
                location=folder.location,
            )
        except TimeoutError:
            return IngestionFailure(
                input=folder,
                stage=IngestionStage.LISTING,
                location=folder.location,
                retryable=True,
                issue=Issue(
                    code="source_listing_timeout",
                    path=(),
                    message="Retry a smaller folder selection.",
                ),
            )

    async def _selection(
        self,
        *,
        actor: str,
        sources: Sequence[SourceInput | SourceFolder],
        limit: int,
    ) -> tuple[_Selected | IngestionFailure, ...]:
        budget = _ListingBudget(
            maximum=self._runtime.selection.max_listing_entries,
            files=limit if self._document_limits else None,
        )
        result: list[_Selected | IngestionFailure] = []
        for item in sources:
            if isinstance(item, SourceInput):
                selected = (
                    document_input(item=item)
                    if item.name is None and item.display_name is None
                    else item
                )
                result.append(_Selected(input=selected))
                continue
            releasing = asyncio.Event()
            work = asyncio.create_task(
                self._list_folder(actor=actor, folder=item, budget=budget, releasing=releasing)
            )
            manifest = await _await_operation(work=work, releasing=releasing)
            if isinstance(manifest, IngestionFailure):
                result.append(manifest)
                continue
            for entry in manifest.items:
                if entry.input is not None:
                    result.append(_Selected(input=entry.input, entry=entry.file))
                elif entry.issue is not None and entry.stage is not None:
                    result.append(
                        IngestionFailure(
                            input=item,
                            stage=entry.stage,
                            issue=entry.issue,
                            retryable=False,
                            location=entry.file.location,
                        )
                    )
        return tuple(result)

    async def ingest(
        self,
        *,
        actor: str,
        inputs: Sequence[SourceInput | SourceFolder],
        max_concurrent_sources: int | None,
        max_files: int | None,
    ) -> BatchIngestionResult:
        """Process exact selected paths with stable order and per-input failure outcomes."""
        TextValidation.require_text(value=actor, field="Actor")
        if not SequenceValidation.is_non_string_sequence(value=inputs) or any(
            type(item) not in (SourceFolder, SourceInput) for item in inputs
        ):
            raise TypeError("Supply a sequence of typed file and folder selections")
        inputs = tuple(inputs)
        # A folder requires authorization before listing. Explicit document copy
        # requests are checked by Sources.ingest before reading their own input.
        if any(
            item.retain_original is not None
            and (self._document_limits is None or isinstance(item, SourceFolder))
            for item in inputs
        ):
            self._runtime.require_copy()
        parallel = scope_budget(
            override=max_concurrent_sources,
            configured=self._runtime.limits.max_concurrent_sources,
            field="Concurrent sources",
        )
        limit = scope_budget(
            override=max_files,
            configured=self._runtime.selection.max_files,
            field="Files",
        )
        selected = await self._selection(actor=actor, sources=tuple(inputs), limit=limit)
        if self._document_limits is None:
            ordered, jobs = SourceBatch._plan(
                selected=selected, limit=limit, processing=self._runtime.limits, actor=actor
            )
        else:
            if len(selected) > limit:
                raise ResourceLimitError(
                    message="Select fewer files in this batch.",
                    limit=self._document_limits["source_selection.max_files"],
                    observed=len(selected),
                )
            ordered, jobs = SourceBatch._documents(selected=selected)
        # A TaskGroup can reissue cancellation when reporting concurrent errors.
        # Keep that cancellation inside the coordinator, away from caller cleanup.
        await asyncio.create_task(self._run_jobs(actor=actor, jobs=jobs, parallel=parallel))
        return BatchIngestionResult(
            items=tuple(item.outcome() if isinstance(item, _Job) else item for item in ordered),
        )

    async def _run_jobs(self, *, actor: str, jobs: Sequence[_Job], parallel: int) -> None:
        """Stop admitting work on cancellation and drain the fixed worker group."""
        queue = deque(jobs)

        async def worker() -> None:
            releasing = asyncio.Event()
            work = asyncio.create_task(self._consume(actor=actor, queue=queue, releasing=releasing))
            await _await_operation(work=work, releasing=releasing, stop=queue.clear)

        async with asyncio.TaskGroup() as tasks:
            workers = [tasks.create_task(worker()) for _ in range(min(parallel, len(jobs)))]
            # TaskGroup ignores child cancellation. Surface it inside the group so
            # even a blocked sibling is cancelled and drained before we return.
            async for finished in asyncio.as_completed(workers):
                if finished.cancelled():
                    finished.result()

    async def _consume(self, *, actor: str, queue: deque[_Job], releasing: asyncio.Event) -> None:
        """Process one item at a time until the shared queue closes."""
        item_errors = (
            (*_FILE_ERRORS, RetentionDeniedError)
            if self._document_limits is not None
            else _FILE_ERRORS
        )

        while queue:
            releasing.clear()
            job = queue.popleft()
            items = (job.selected, *job.aliases)
            acquired = next((item for item in items if item.entry is not None), job.selected)
            source_input = job.selected.input
            try:
                result = await self._sources.ingest(
                    actor=actor,
                    releasing=releasing,
                    request=acquired.capture(limits=self._document_limits),
                    aliases=tuple(
                        item.capture(limits=self._document_limits)
                        for item in items
                        if item is not acquired
                    ),
                )
            except asyncio.CancelledError:
                queue.clear()
                raise
            except item_errors as error:
                job.result = SourceBatch._failure(
                    selection=source_input,
                    stage=IngestionStage.INGESTION,
                    error=error,
                    location=None
                    if isinstance(source_input.source, (ParsedSource, Statement))
                    else source_input.source.resolved_location(),
                )
            else:
                job.result = IngestionSuccess(input=source_input, ingested_source=result)

    @staticmethod
    def _descriptor(*, location: ReaderLocation) -> FileDescriptor:
        """Select the typed source descriptor for a listed file by its extension."""
        extension = document_extension(name=location.path)
        ontology_format = _ONTOLOGY_FORMATS.get(f".{extension}")
        if ontology_format is not None:
            return Ontology(location=location, format=ontology_format)
        kind = infer_document_format(extension=extension)
        if kind is None:
            raise MissingCapabilityError(message="Select a supported file format explicitly")
        file_type = _FILE_FORMATS.get(kind)
        return (
            Document(location=location, kind=kind)
            if file_type is None
            else file_type(location=location)
        )

    def _folder_item(
        self,
        *,
        entry: SourceEntry,
        folder: SourceFolder,
        manifest_id: SourceManifestId,
    ) -> ManifestItem:
        """Plan the file's ingestion or record why the folder listing cannot select it."""
        if entry.kind is SourceEntryKind.LINK:
            return ManifestItem(
                file=entry,
                stage=IngestionStage.LISTING,
                issue=Issue(
                    code="source_link", path=(), message="Select an original without links."
                ),
            )
        try:
            descriptor = SourceBatch._descriptor(location=entry.location)
        except MissingCapabilityError as error:
            return ManifestItem(
                file=entry,
                stage=IngestionStage.NAMING,
                issue=Issue(code=error.code, path=(), message=str(error)),
            )
        stem = PurePosixPath(entry.location.path).stem
        try:
            if self._document_limits is not None:
                name, label = document_names(source=descriptor, name=None, display_name=None)
            else:
                name, label = LookupNamingPolicy.resolve_names(name=None, display_name=stem)
            resolved = name if folder.name_prefix is None else f"{folder.name_prefix}-{name}"
            return ManifestItem(
                file=entry,
                input=SourceInput(
                    source=descriptor,
                    name=resolved,
                    display_name=label,
                    retain_original=folder.retain_original,
                    idempotency_key=child_request_key(manifest_id=manifest_id, entry=entry),
                ),
            )
        except ValueError:
            return ManifestItem(
                file=entry,
                stage=IngestionStage.NAMING,
                issue=Issue(
                    code="source_name",
                    path=(),
                    message="Choose an explicit source name for this file.",
                ),
            )

    @staticmethod
    async def _children(
        *,
        reader: SourceReader,
        folder: ReaderLocation,
        runtime: SourceRuntime,
        budget: _ListingBudget,
    ) -> tuple[SourceEntry, ...]:
        """Collect distinct immediate children across all pages of the bound reader."""
        found: dict[str, SourceEntry] = {}
        cursors: set[str] = set()
        cursor = None
        # Keep directory and cursor identity stable. Recompute the work allowance on
        # every request, with one probe to distinguish an empty page at the boundary.
        previous = budget.used
        directory = max(1, budget.maximum - previous)
        limits = runtime.selection.model_copy(update={"max_listing_entries": directory})
        while True:
            remaining = max(1, budget.maximum - budget.used)
            with _listing_errors(previous=previous):
                if isinstance(reader, WindowedSourceReader):
                    page = await reader.list_window(
                        location=folder,
                        limits=limits,
                        limit=min(directory, _DEFAULT_PAGE_SIZE),
                        cursor=cursor,
                        remaining=remaining,
                    )
                elif remaining < _DEFAULT_PAGE_SIZE:
                    page = await reader.list_children(
                        location=folder, limits=limits, limit=remaining, cursor=cursor
                    )
                else:
                    page = await reader.list_children(location=folder, limits=limits, cursor=cursor)
            budget.account(size=len(page.items))
            for item in page.items:
                if (
                    item.provider_scope != reader_scope(reader=reader)
                    or item.location.reader != folder.reader
                    or PurePosixPath(item.location.path).parent != PurePosixPath(folder.path)
                    or item.location.path in found
                ):
                    raise SourceReadError(
                        message="List distinct immediate children in the bound reader."
                    )
                found[item.location.path] = item
            cursor = page.next_cursor
            if cursor is None:
                return tuple(found.values())
            if cursor.value in cursors:
                raise SourceReadError(message="Use a reader with a forward-moving listing cursor.")
            cursors.add(cursor.value)

    @staticmethod
    async def _expand(
        *,
        selection: SourceFolder,
        reader: SourceReader,
        runtime: SourceRuntime,
        budget: _ListingBudget,
    ) -> tuple[SourceEntry, ...]:
        """List matching files in deterministic path order within the folder's resource limits."""
        origin = PurePosixPath(selection.location.path)
        pending = deque([(selection.location, 0)])
        result: list[SourceEntry] = []
        exclude = tuple(selection.exclude)
        while pending:
            location, depth = pending.popleft()
            for item in await SourceBatch._children(
                reader=reader, folder=location, runtime=runtime, budget=budget
            ):
                relative = PurePosixPath(item.location.path).relative_to(origin).as_posix()
                if item.kind is SourceEntryKind.FOLDER:
                    if not selection.recursive or excluded_folder(path=relative, exclude=exclude):
                        continue
                    if depth >= runtime.selection.max_listing_depth:
                        raise BoundExceededError(
                            path="source_selection.max_listing_depth",
                            observed=depth + 1,
                            message="Select a shallower folder tree.",
                        )
                    pending.append((item.location, depth + 1))
                elif matches_globs(
                    path=relative, include=tuple(selection.include), exclude=exclude
                ):
                    budget.matched(count=len(result) + 1)
                    result.append(item)
        return tuple(sorted(result, key=lambda entry: entry.location.path))

    @staticmethod
    def _failure(
        *,
        selection: SourceInput | SourceFolder,
        stage: IngestionStage,
        error: DomainKernelError,
        location: ReaderLocation | None,
    ) -> IngestionFailure:
        """Convert a typed SDK error into a per-selection ingestion failure."""
        return IngestionFailure(
            input=selection,
            stage=stage,
            location=location,
            issue=Issue(code=error.code, path=(), message=str(error)),
            retryable=error.retryable,
            limit=error.limit if isinstance(error, ResourceLimitError) else None,
            observed=error.observed if isinstance(error, ResourceLimitError) else None,
        )

    @staticmethod
    def _selection_key(*, item: SourceInput) -> tuple[str, ...]:
        """Identify one input by its exact document, statement name or file location."""
        source = item.source
        if isinstance(source, ParsedSource):
            origin = source.origin
            return ("supplied", origin.provider, origin.document_id, origin.document_revision)
        if isinstance(source, Statement):
            name, _ = LookupNamingPolicy.resolve_names(
                name=item.name, display_name=item.display_name
            )
            return ("statement", name)
        location = source.resolved_location()
        return ("file", location.reader, location.path)

    @staticmethod
    def _same_options(
        *,
        left: SourceInput,
        right: SourceInput,
        processing: ProcessingLimits,
        actor: str,
    ) -> bool:
        """Check that overlapping inputs request the same names, retention and content options."""
        requested_names = LookupNamingPolicy.resolve_names(
            name=left.name, display_name=left.display_name
        )
        existing_names = LookupNamingPolicy.resolve_names(
            name=right.name, display_name=right.display_name
        )
        if requested_names != existing_names or left.retain_original != right.retain_original:
            return False
        current = left.source
        existing = right.source
        if isinstance(current, ParsedSource):
            return isinstance(existing, ParsedSource) and (
                Hashing.hash_bytes(
                    content=canonical_capture(payload=current.capture(), limits=processing)
                )
                == Hashing.hash_bytes(
                    content=canonical_capture(payload=existing.capture(), limits=processing)
                )
            )
        if isinstance(current, Statement):
            return isinstance(existing, Statement) and current.model_copy(
                update={
                    "recorded_by": actor if current.recorded_by is None else current.recorded_by
                },
            ) == existing.model_copy(
                update={
                    "recorded_by": actor if existing.recorded_by is None else existing.recorded_by
                },
            )
        if isinstance(current, PDF) and isinstance(existing, PDF):
            # Only the legacy planner aliases requests. Its parser options are ordered.
            return (
                current.expected_hash == existing.expected_hash and current.pages == existing.pages
            )
        return current.model_dump_json(exclude={"path", "location"}) == existing.model_dump_json(
            exclude={"path", "location"},
        )

    @staticmethod
    def _documents(
        *, selected: Sequence[_Selected | IngestionFailure]
    ) -> tuple[tuple[_Job | IngestionFailure, ...], tuple[_Job, ...]]:
        """Keep separately named captures of a path distinct and preserve input order."""
        names: set[str] = set()
        ordered: list[_Job | IngestionFailure] = []
        for item in selected:
            if isinstance(item, IngestionFailure):
                ordered.append(item)
                continue
            name = item.input.name
            if name is None or name in names:
                raise SourceAlreadyExistsError
            names.add(name)
            ordered.append(_Job(selected=item))
        return tuple(ordered), tuple(job for job in ordered if isinstance(job, _Job))

    @staticmethod
    def _plan(
        *,
        selected: Sequence[_Selected | IngestionFailure],
        limit: int,
        processing: ProcessingLimits,
        actor: str,
    ) -> tuple[tuple[_Job | IngestionFailure, ...], tuple[_Job, ...]]:
        """Build distinct ingestion jobs and keep the caller's original selection order."""
        ordered: list[_Job | IngestionFailure] = []
        paths: dict[tuple[str, ...], _Job] = {}
        names: set[str] = set()
        for item in selected:
            if isinstance(item, IngestionFailure):
                ordered.append(item)
                continue
            path = SourceBatch._selection_key(item=item.input)
            name, _ = LookupNamingPolicy.resolve_names(
                name=item.input.name, display_name=item.input.display_name
            )
            previous = paths.get(path)
            if previous is not None:
                if not SourceBatch._same_options(
                    left=item.input,
                    right=previous.selected.input,
                    processing=processing,
                    actor=actor,
                ):
                    raise ValueError("Overlapping selections must use equivalent names and options")
                if item.entry is not None and any(
                    other.entry is not None and other.entry != item.entry
                    for other in (previous.selected, *previous.aliases)
                ):
                    raise SourceRevisionMismatchError
                previous.aliases.append(item)
                continue
            if name in names:
                raise SourceAlreadyExistsError
            if len(paths) == limit:
                raise ResourceLimitError(message="Select fewer distinct files in this batch")
            names.add(name)
            job = _Job(selected=item)
            paths[path] = job
            ordered.append(job)
        return tuple(ordered), tuple(paths.values())
