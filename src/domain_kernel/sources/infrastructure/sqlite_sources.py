"""Project-scoped source metadata, immutable revisions and completed outcomes."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, final, override

from sqlalchemy import (
    LargeBinary,
    Nullable,
    case,
    func,
    select,
    type_coerce,
    update,
)

from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.application.results.page import Page
from domain_kernel.shared.application.results.page_cursor import PageCursor
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.domain.enums.audit_action import AuditAction
from domain_kernel.shared.domain.enums.audit_outcome import AuditOutcome
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.scope_mismatch_error import ScopeMismatchError
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.infrastructure.persistence.record_key import RecordKey
from domain_kernel.shared.infrastructure.persistence.rows.audit_row import AuditRow
from domain_kernel.shared.infrastructure.persistence.sql_insert import SqlInsert
from domain_kernel.shared.infrastructure.persistence.stored_records import StoredRecords
from domain_kernel.sources.application.capture_access import (
    MAX_RECEIPT_BYTES,
    CapturePin,
    CaptureRecords,
    CaptureRepository,
    capture_pin,
)
from domain_kernel.sources.application.capture_identity import copy_event, copy_subject
from domain_kernel.sources.application.ports import (
    CorpusRepository,
    DocumentRepository,
    ExcerptRepository,
    ParsedSourceRepository,
    RetainedPayloads,
    SourceRepository,
    StatementRepository,
)
from domain_kernel.sources.domain.errors.evidence_unavailable_error import EvidenceUnavailableError
from domain_kernel.sources.domain.errors.source_already_exists_error import SourceAlreadyExistsError
from domain_kernel.sources.domain.errors.source_not_found_error import SourceNotFoundError
from domain_kernel.sources.domain.models import (
    Evidence,
    FileOrigin,
    IngestedSource,
    OriginalWriteIntent,
    ProcessingRecord,
    RetainedDocument,
    RetainedExcerpt,
    Source,
    SourceProfile,
    SourceRevision,
)
from domain_kernel.sources.domain.statements import StatementOrigin, StatementPayload
from domain_kernel.sources.infrastructure.capture_queries import (
    read_capture,
    restore_capture,
    select_capture,
)
from domain_kernel.sources.infrastructure.mappers.ingestion_result_mapper import (
    IngestionResultMapper,
)
from domain_kernel.sources.infrastructure.mappers.source_copy_intent_mapper import (
    SourceCopyIntentMapper,
)
from domain_kernel.sources.infrastructure.mappers.source_evidence_mapper import SourceEvidenceMapper
from domain_kernel.sources.infrastructure.mappers.source_manifest_mapper import SourceManifestMapper
from domain_kernel.sources.infrastructure.mappers.source_mapper import SourceMapper
from domain_kernel.sources.infrastructure.mappers.source_payload_mapper import SourcePayloadMapper
from domain_kernel.sources.infrastructure.rows.copy_intent_row import _CopyIntentRow
from domain_kernel.sources.infrastructure.rows.evidence_row import _EvidenceRow
from domain_kernel.sources.infrastructure.rows.excerpt_row import _ExcerptRow
from domain_kernel.sources.infrastructure.rows.ingestion_row import _IngestionRow
from domain_kernel.sources.infrastructure.rows.manifest_entry_row import _ManifestEntryRow
from domain_kernel.sources.infrastructure.rows.manifest_row import _ManifestRow
from domain_kernel.sources.infrastructure.rows.parsed_payload_row import _ParsedPayloadRow
from domain_kernel.sources.infrastructure.rows.retained_document_row import _RetainedDocumentRow
from domain_kernel.sources.infrastructure.rows.revision_row import _RevisionRow
from domain_kernel.sources.infrastructure.rows.source_row import _SourceRow

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from domain_kernel.projects.domain.identifiers.project_id import ProjectId
    from domain_kernel.shared.identifiers.content_hash import ContentHash
    from domain_kernel.sources.domain.identifiers.evidence_id import EvidenceId
    from domain_kernel.sources.domain.identifiers.source_id import SourceId
    from domain_kernel.sources.domain.identifiers.source_manifest_id import SourceManifestId
    from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId
    from domain_kernel.sources.infrastructure.rows.owned_payload import _OwnedPayload

from domain_kernel.sources.domain.parsed import ParsedPayload


@dataclass(frozen=True, slots=True, kw_only=True)
class _PayloadRows:
    """Keep the exact selected rows for the version check and the guarded write."""

    documents: tuple[_RetainedDocumentRow, ...]
    normalized: _ParsedPayloadRow | None
    excerpts: tuple[_ExcerptRow, ...]
    copies: tuple[tuple[_CopyIntentRow, OriginalWriteIntent], ...]

    def versions(self, *, shared: bool, statement: bool) -> RetainedPayloads:
        text = [Hashing.hash_bytes(content=row.data).value for row in self.documents]
        excerpts = [Hashing.hash_bytes(content=row.data).value for row in self.excerpts]
        authored = None
        if self.normalized is not None:
            digest = Hashing.hash_bytes(content=self.normalized.data).value
            if statement:
                authored = digest
            else:
                text.append(digest)
        # Bind each copy independently so removing excerpts does not stale the text plan.
        for row, intent in self.copies:
            if intent.document is not None:
                text.append(
                    Hashing.hash_bytes(
                        content=RecordCodec.encode(value=(row.identity, intent.document))
                    ).value
                )
            if intent.excerpts:
                excerpts.append(
                    Hashing.hash_bytes(
                        content=RecordCodec.encode(value=(row.identity, intent.excerpts))
                    ).value
                )
        return RetainedPayloads(
            shared_original=shared,
            text=Hashing.hash_json(value=tuple(sorted(text))).value if text else None,
            excerpts=Hashing.hash_json(value=tuple(sorted(excerpts))).value if excerpts else None,
            statement=authored,
        )


def _offset(*, cursor: PageCursor | None, binding: str, limit: int) -> str:
    if type(limit) is not int or limit < 1:
        raise ValueError("Use a positive page limit")
    if cursor is None:
        return ""
    key, delimiter, offset = cursor.value.rpartition(":")
    if not delimiter or key != binding or not offset:
        raise ValueError("Use a continuation from this source query")
    return offset


def _source(row: _SourceRow, /) -> Source:
    return StoredRecords.decode(
        content=row.data,
        expected=Source,
        key=RecordKey(
            project_id=row.project_id,
            identifier=row.identity,
            related_id=row.name,
            version=row.version,
        ),
    )


def _revision(row: _RevisionRow, /) -> SourceRevision:
    return StoredRecords.decode(
        content=row.data,
        expected=SourceRevision,
        key=RecordKey(
            project_id=row.project_id, identifier=row.revision_id, related_id=row.source_id
        ),
    )


def _page[T, R](
    *,
    rows: Sequence[tuple[str | int, R]],
    binding: str,
    limit: int,
    restore: Callable[[R], T],
) -> Page[T]:
    selected = rows[:limit]
    continuation = PageCursor(value=f"{binding}:{selected[-1][0]}") if len(rows) > limit else None
    return Page(
        items=tuple(restore(row) for _, row in selected),
        next_cursor=continuation,
    )


@final
class SQLiteSources(
    SourceRepository,
    ParsedSourceRepository,
    DocumentRepository,
    StatementRepository,
    ExcerptRepository,
    CorpusRepository,
    CaptureRepository,
):
    """Store scoped immutable acquisition state in the caller's transaction."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the existing operation session."""
        self._session = session

    @override
    async def get(self, *, project_id: ProjectId, source_id: SourceId) -> Source:
        row = await self._session.scalar(
            select(_SourceRow).where(_SourceRow.identity == source_id.value)
        )
        if row is None:
            raise SourceNotFoundError
        if row.project_id != project_id.value:
            raise ScopeMismatchError
        return _source(row)

    @override
    async def find_by_name(self, *, project_id: ProjectId, name: str) -> Source | None:
        data = await self._session.scalar(
            select(_SourceRow).where(
                _SourceRow.project_id == project_id.value, _SourceRow.name == name
            ),
        )
        return _source(data) if data is not None else None

    @override
    async def save(self, *, source: Source, expected_version: int | None) -> None:
        data = RecordCodec.encode(value=source)
        if expected_version is None:
            created = await self._session.scalar(
                SqlInsert.for_session(session=self._session, row=_SourceRow)
                .values(**SourceMapper.to_values(source=source, data=data))
                .on_conflict_do_nothing(index_elements=(_SourceRow.project_id, _SourceRow.name))
                .returning(_SourceRow.identity),
            )
            if created is None:
                raise SourceAlreadyExistsError
        else:
            updated = await self._session.scalar(
                update(_SourceRow)
                .where(
                    _SourceRow.project_id == source.project_id.value,
                    _SourceRow.identity == source.id.value,
                    _SourceRow.version == expected_version,
                )
                .values(version=source.version, data=data)
                .returning(_SourceRow.identity),
            )
            if updated is None:
                raise StaleStateError(message="Reload and inspect the current source revision")

    @override
    async def list(
        self,
        *,
        project_id: ProjectId,
        limit: int,
        cursor: PageCursor | None,
    ) -> Page[Source]:
        binding = Hashing.hash_json(value=("sources", project_id.value)).value
        offset = _offset(cursor=cursor, binding=binding, limit=limit)
        result = await self._session.execute(
            select(_SourceRow.name, _SourceRow)
            .where(_SourceRow.project_id == project_id.value, _SourceRow.name > offset)
            .order_by(_SourceRow.name)
            .limit(limit + 1),
        )
        return _page(
            rows=tuple((offset, data) for offset, data in result),
            binding=binding,
            limit=limit,
            restore=_source,
        )

    @override
    async def revision(
        self,
        *,
        project_id: ProjectId,
        source_id: SourceId,
        revision_id: SourceRevisionId,
    ) -> SourceRevision | None:
        data = await self._session.scalar(
            select(_RevisionRow).where(
                _RevisionRow.project_id == project_id.value,
                _RevisionRow.source_id == source_id.value,
                _RevisionRow.revision_id == revision_id.value,
            ),
        )
        return _revision(data) if data is not None else None

    @override
    async def add_revision(self, *, revision: SourceRevision) -> None:
        self._session.add(
            SourceMapper.revision_row(revision=revision),
        )
        await self._session.flush()

    @override
    async def list_revisions(
        self,
        *,
        project_id: ProjectId,
        source_id: SourceId,
        limit: int,
        cursor: PageCursor | None,
    ) -> Page[SourceRevision]:
        binding = Hashing.hash_json(
            value=("source-revisions", project_id.value, source_id.value)
        ).value
        offset = int(_offset(cursor=cursor, binding=binding, limit=limit) or "0")
        result = await self._session.execute(
            select(_RevisionRow.position, _RevisionRow)
            .where(
                _RevisionRow.project_id == project_id.value,
                _RevisionRow.source_id == source_id.value,
                _RevisionRow.position > offset,
            )
            .order_by(_RevisionRow.position)
            .limit(limit + 1),
        )
        return _page(
            rows=tuple((offset, data) for offset, data in result),
            binding=binding,
            limit=limit,
            restore=_revision,
        )

    @override
    async def add_result(
        self,
        *,
        project_id: ProjectId,
        key: str,
        result: IngestedSource,
        profile: SourceProfile | None,
    ) -> None:
        data = RecordCodec.encode(value=result)
        self._session.add(
            IngestionResultMapper.to_row(
                project_id=project_id,
                key=key,
                result=result,
                profile=profile,
                data=data,
                recorded_at=datetime.now(tz=UTC),
            ),
        )
        await self._session.flush()

    @override
    async def profile(
        self, *, revision: SourceRevision, processing_fingerprint: str | None = None
    ) -> SourceProfile | None:
        query = (
            select(_IngestionRow.profile_data, _IngestionRow.data)
            .where(
                _IngestionRow.project_id == revision.project_id.value,
                _IngestionRow.source_id == revision.source_id.value,
                _IngestionRow.revision_id == revision.revision_id.value,
            )
            .order_by(_IngestionRow.recorded_at.desc(), _IngestionRow.identity)
        )
        profiles = await self._session.stream(query.execution_options(yield_per=1))
        try:
            async for content, receipt in profiles:
                _, profile = restore_capture(
                    receipt=receipt, metadata=content, key=RecordKey.source(revision=revision)
                )
                if profile is not None and (
                    processing_fingerprint is None
                    or profile.processing.fingerprint == processing_fingerprint
                ):
                    return profile
            return None
        finally:
            await profiles.close()

    @override
    async def result(
        self, *, project_id: ProjectId, key: str
    ) -> tuple[IngestedSource, SourceProfile | None]:
        row = (
            await self._session.execute(
                select(
                    _IngestionRow.data,
                    _IngestionRow.source_id,
                    _IngestionRow.revision_id,
                    _IngestionRow.profile_data,
                    _IngestionRow.registered_revision(),
                ).where(_IngestionRow.project_id == project_id.value, _IngestionRow.identity == key)
            )
        ).one_or_none()
        if row is None:
            raise StaleStateError(message="Reload the exact completed source operation")
        data, source_id, revision_id, metadata, registered = row
        return restore_capture(
            receipt=data,
            metadata=metadata,
            key=RecordKey(
                project_id=project_id.value,
                identifier=revision_id,
                related_id=source_id,
                revision_data=registered,
            ),
        )

    @override
    async def reserve_copy(
        self,
        *,
        project_id: ProjectId,
        key: str,
        intent: OriginalWriteIntent,
    ) -> None:
        self._session.add(
            SourceCopyIntentMapper.to_row(project_id=project_id, key=key, intent=intent),
        )
        await self._session.flush()

    @override
    async def copy_intent(
        self, *, project_id: ProjectId, key: str, actor: str
    ) -> OriginalWriteIntent | None:
        content = await self._session.scalar(
            select(_CopyIntentRow.data).where(
                _CopyIntentRow.project_id == project_id.value,
                _CopyIntentRow.identity == key,
            ),
        )
        if content is None:
            return None
        intent = StoredRecords.decode(
            content=content,
            expected=OriginalWriteIntent,
            key=RecordKey(project_id=project_id.value, identifier=key),
        )
        author = await self._session.scalar(
            select(AuditRow.actor).where(
                AuditRow.project_id == project_id.value,
                AuditRow.model_id.is_(None),
                AuditRow.id == intent.audit_id.value,
                AuditRow.action == AuditAction.COPY_SOURCE_ORIGINAL.value,
                AuditRow.outcome == AuditOutcome.STARTED.value,
            )
        )
        if author != actor:
            raise IdempotencyConflictError
        if intent.audit_id.value.startswith("copy-1-"):
            keys = await self._session.scalars(
                select(_CopyIntentRow.identity).where(
                    _CopyIntentRow.project_id == project_id.value, _CopyIntentRow.data == content
                )
            )
            subject = copy_subject(
                source=intent.source,
                result=intent.ingestion,
                profile=intent.profile,
                artifact=intent.artifact,
            )
            if intent.audit_id != copy_event(subject=subject, keys=keys):
                raise IdempotencyConflictError
        return intent

    @override
    async def add_manifest(
        self,
        *,
        project_id: ProjectId,
        identifier: SourceManifestId,
        content: bytes,
        entry_keys: Sequence[str],
    ) -> None:
        self._session.add(
            SourceManifestMapper.to_row(
                project_id=project_id, identifier=identifier, content=content
            ),
        )
        await self._session.flush()

        self._session.add_all(
            SourceManifestMapper.entry_row(project_id=project_id, key=key, identifier=identifier)
            for key in entry_keys
        )
        await self._session.flush()

    @override
    async def manifest(self, *, project_id: ProjectId, identifier: SourceManifestId) -> bytes:
        data = await self._payload(row=_ManifestRow, project_id=project_id, key=identifier.value)
        return StoredRecords.manifest(
            content=data, key=RecordKey(project_id=project_id.value, identifier=identifier.value)
        )

    @override
    async def manifest_for_item(self, *, project_id: ProjectId, key: str) -> bytes | None:
        row = (
            await self._session.execute(
                select(_ManifestRow.data, _ManifestRow.identity)
                .join(
                    _ManifestEntryRow,
                    (_ManifestEntryRow.project_id == _ManifestRow.project_id)
                    & (_ManifestEntryRow.manifest_id == _ManifestRow.identity),
                )
                .where(
                    _ManifestEntryRow.project_id == project_id.value, _ManifestEntryRow.key == key
                )
            )
        ).first()
        if row is None:
            return None
        content, identity = row
        return StoredRecords.manifest(
            content=content, key=RecordKey(project_id=project_id.value, identifier=identity)
        )

    @override
    async def registered_capture(
        self, *, revision: SourceRevision, fingerprint: str, identity: ContentHash | None
    ) -> IngestedSource:
        row = _IngestionRow
        bounded_data = case((func.length(row.data) <= MAX_RECEIPT_BYTES, row.data))
        bounded_profile = case(
            (func.length(row.profile_data) <= MAX_RECEIPT_BYTES, row.profile_data)
        )
        query = select(
            row.identity,
            Nullable(type_coerce(bounded_data, LargeBinary)),
            Nullable(type_coerce(bounded_profile, LargeBinary)),
            row.profile_data.is_not(None),
        ).where(
            row.project_id == revision.project_id.value,
            row.source_id == revision.source_id.value,
            row.revision_id == revision.revision_id.value,
        )
        rows = await self._session.stream(query.execution_options(yield_per=1))
        match = None
        try:
            async for key, data, metadata, has_profile in rows:
                if data is None or (has_profile and metadata is None):
                    raise ResourceLimitError(message="Select a smaller source receipt.")
                result, profile = restore_capture(
                    receipt=data, metadata=metadata, key=RecordKey.source(revision=revision)
                )
                if result.revision != revision or result.processing_fingerprint != fingerprint:
                    continue
                pin = capture_pin(key=key, result=result, profile=profile)
                if identity is not None and pin.identity != identity:
                    continue
                if match is not None and match != result:
                    raise EvidenceUnavailableError
                match = result
        finally:
            await rows.close()
        if match is None:
            raise EvidenceUnavailableError
        return match

    @override
    async def pin_capture(self, *, inspected: IngestedSource) -> CapturePin:
        return await select_capture(session=self._session, inspected=inspected)

    @override
    async def capture_records(self, *, pin: CapturePin, limit: int) -> CaptureRecords:
        return await read_capture(session=self._session, pin=pin, limit=limit)

    @override
    async def citations(self, *, revision: SourceRevision) -> tuple[Evidence, ...]:
        result = await self._session.execute(
            select(_IngestionRow.data, _IngestionRow.profile_data)
            .where(
                _IngestionRow.project_id == revision.project_id.value,
                _IngestionRow.source_id == revision.source_id.value,
                _IngestionRow.revision_id == revision.revision_id.value,
            )
            .order_by(_IngestionRow.recorded_at.desc(), _IngestionRow.identity)
            .limit(1)
        )
        row = result.one_or_none()
        if row is None:
            return ()
        capture, _ = restore_capture(
            receipt=row[0], metadata=row[1], key=RecordKey.source(revision=revision)
        )
        return tuple(capture.evidence)

    @override
    async def add_evidence(self, *, evidence: Evidence) -> None:
        stored = await self.evidence(project_id=evidence.source.project_id, identity=evidence.id)
        if stored is not None:
            if stored != evidence:
                raise StaleStateError(message="Use the existing exact source citation.")
            return
        self._session.add(SourceEvidenceMapper.evidence_row(evidence=evidence))
        await self._session.flush()

    @override
    async def evidence(self, *, project_id: ProjectId, identity: EvidenceId) -> Evidence | None:
        data = await self._session.scalar(
            select(_EvidenceRow.data).where(
                _EvidenceRow.project_id == project_id.value,
                _EvidenceRow.identity == identity.value,
            )
        )
        return (
            StoredRecords.decode(
                content=data,
                expected=Evidence,
                key=RecordKey(project_id=project_id.value, identifier=identity.value),
            )
            if data is not None
            else None
        )

    async def _excerpt_rows(self, *, revision: SourceRevision) -> tuple[_ExcerptRow, ...]:
        """Include every processing receipt, including historical selections and aliases."""
        receipts = await self._session.execute(
            select(_IngestionRow.data, _IngestionRow.profile_data).where(
                _IngestionRow.project_id == revision.project_id.value,
                _IngestionRow.source_id == revision.source_id.value,
                _IngestionRow.revision_id == revision.revision_id.value,
            )
        )
        identities: set[str] = set()
        for data, profile in receipts:
            capture, _ = restore_capture(
                receipt=data, metadata=profile, key=RecordKey.source(revision=revision)
            )
            identities.update(item.id.value for item in capture.evidence)
        result: list[_ExcerptRow] = []
        for identity in sorted(identities):
            item = await self._session.get(_ExcerptRow, (revision.project_id.value, identity))
            if item is not None:
                result.append(item)
        return tuple(result)

    async def _copy_rows(
        self, *, revision: SourceRevision
    ) -> tuple[tuple[_CopyIntentRow, OriginalWriteIntent], ...]:
        if not isinstance(revision.origin, FileOrigin):
            return ()
        rows = await self._session.stream_scalars(
            select(_CopyIntentRow).where(_CopyIntentRow.project_id == revision.project_id.value)
        )
        matches: list[tuple[_CopyIntentRow, OriginalWriteIntent]] = []
        async for row in rows.yield_per(16):
            intent = StoredRecords.decode(
                content=row.data,
                expected=OriginalWriteIntent,
                key=RecordKey(project_id=row.project_id, identifier=row.identity),
            )
            # A later acquisition keeps its own origin, including its acquisition time.
            captured = intent.ingestion.revision
            if (
                captured.project_id == revision.project_id
                and captured.source_id == revision.source_id
                and captured.revision_id == revision.revision_id
                and (intent.document is not None or intent.excerpts)
            ):
                matches.append((row, intent))
        return tuple(matches)

    async def _payload_rows(self, *, revision: SourceRevision) -> _PayloadRows:
        documents = await self._session.scalars(
            select(_RetainedDocumentRow).where(
                _RetainedDocumentRow.project_id == revision.project_id.value,
                _RetainedDocumentRow.source_id == revision.source_id.value,
                _RetainedDocumentRow.revision_id == revision.revision_id.value,
            )
        )
        return _PayloadRows(
            documents=tuple(documents),
            normalized=await self._session.get(
                _ParsedPayloadRow,
                (revision.project_id.value, revision.source_id.value, revision.revision_id.value),
            ),
            excerpts=await self._excerpt_rows(revision=revision),
            copies=await self._copy_rows(revision=revision),
        )

    @override
    async def retained_payloads(self, *, revision: SourceRevision) -> RetainedPayloads:
        other = await self._session.scalar(
            select(_RevisionRow.source_id)
            .where(
                _RevisionRow.project_id == revision.project_id.value,
                _RevisionRow.revision_id == revision.revision_id.value,
                _RevisionRow.source_id != revision.source_id.value,
            )
            .limit(1)
        )
        rows = await self._payload_rows(revision=revision)
        return rows.versions(
            shared=other is not None, statement=isinstance(revision.origin, StatementOrigin)
        )

    @override
    async def remove_payloads(
        self, *, revision: SourceRevision, text: bool, expected_version: str
    ) -> None:
        rows = await self._payload_rows(revision=revision)
        statement = isinstance(revision.origin, StatementOrigin)
        versions = rows.versions(shared=False, statement=statement)
        if (versions.text if text else versions.excerpts) != expected_version:
            raise StaleStateError(message="Reinspect the changed workspace payload.")
        if text:
            for doc in rows.documents:
                await self._session.delete(doc)
            if rows.normalized is not None and not statement:
                await self._session.delete(rows.normalized)
        else:
            for item in rows.excerpts:
                await self._session.delete(item)
        for row, intent in rows.copies:
            # Both categories share one row. Never overwrite another removal's update.
            edited = replace(intent, document=None) if text else replace(intent, excerpts=())
            changed = await self._session.scalar(
                update(_CopyIntentRow)
                .where(
                    _CopyIntentRow.project_id == row.project_id,
                    _CopyIntentRow.identity == row.identity,
                    _CopyIntentRow.data == row.data,
                )
                .values(data=RecordCodec.encode(value=edited))
                .returning(_CopyIntentRow.identity)
            )
            if changed is None:
                raise StaleStateError(message="Reinspect the changed original copy.")
        await self._session.flush()

    @override
    async def retain_excerpt(self, *, excerpt: RetainedExcerpt) -> None:
        evidence = excerpt.evidence
        if (existing := await self.excerpt(evidence=evidence)) is not None:
            if existing != excerpt:
                raise StaleStateError(message="Use the existing exact retained excerpt")
            return
        self._session.add(
            SourceEvidenceMapper.excerpt_row(excerpt=excerpt),
        )
        await self._session.flush()

    @override
    async def excerpt(self, *, evidence: Evidence) -> RetainedExcerpt | None:
        row = await self._session.get(
            _ExcerptRow,
            (evidence.source.project_id.value, evidence.id.value),
        )
        return (
            None
            if row is None
            else StoredRecords.decode(
                content=row.data,
                expected=RetainedExcerpt,
                key=RecordKey(project_id=row.project_id, identifier=row.identity),
            )
        )

    async def _normalized_payload(self, *, revision: SourceRevision) -> bytes | None:
        return await self._session.scalar(
            select(_ParsedPayloadRow.data).where(
                _ParsedPayloadRow.project_id == revision.project_id.value,
                _ParsedPayloadRow.source_id == revision.source_id.value,
                _ParsedPayloadRow.revision_id == revision.revision_id.value,
            )
        )

    async def _retain_normalized(
        self,
        *,
        revision: SourceRevision,
        payload: ParsedPayload | StatementPayload,
    ) -> None:
        if await self._normalized_payload(revision=revision) is None:
            self._session.add(SourcePayloadMapper.payload_row(revision=revision, payload=payload))
            await self._session.flush()

    @override
    async def retain_payload(self, *, revision: SourceRevision, payload: ParsedPayload) -> None:
        await self._retain_normalized(revision=revision, payload=payload)

    @override
    async def payload(self, *, revision: SourceRevision) -> ParsedPayload | None:
        data = await self._normalized_payload(revision=revision)
        return (
            None
            if data is None
            else StoredRecords.decode(
                content=data, expected=ParsedPayload, key=RecordKey.source(revision=revision)
            )
        )

    @override
    async def retain_statement(
        self, *, revision: SourceRevision, payload: StatementPayload
    ) -> None:
        await self._retain_normalized(revision=revision, payload=payload)

    @override
    async def statement(self, *, revision: SourceRevision) -> StatementPayload | None:
        data = await self._normalized_payload(revision=revision)
        return (
            None
            if data is None
            else StoredRecords.decode(
                content=data, expected=StatementPayload, key=RecordKey.source(revision=revision)
            )
        )

    @override
    async def retain_document(self, *, document: RetainedDocument) -> None:
        source = document.source
        identity = (
            source.project_id.value,
            source.source_id.value,
            source.revision_id.value,
            document.fingerprint,
        )
        encoded = RecordCodec.encode(value=document)
        existing = await self._session.get(_RetainedDocumentRow, identity)
        if existing is None:
            self._session.add(SourcePayloadMapper.document_row(identity=identity, encoded=encoded))
            await self._session.flush()
        elif existing.data != encoded:
            raise StaleStateError(message="Use the existing exact document processing capture")

    @override
    async def document(self, *, processing: ProcessingRecord) -> RetainedDocument | None:
        source = processing.source
        row = await self._session.get(
            _RetainedDocumentRow,
            (
                source.project_id.value,
                source.source_id.value,
                source.revision_id.value,
                processing.fingerprint,
            ),
        )
        return (
            None
            if row is None
            else StoredRecords.decode(
                content=row.data,
                expected=RetainedDocument,
                key=RecordKey.source(revision=source, fingerprint=processing.fingerprint),
            )
        )

    async def _payload(
        self,
        *,
        row: type[_OwnedPayload],
        project_id: ProjectId,
        key: str,
    ) -> bytes:
        data = await self._session.scalar(
            select(row.data).where(row.project_id == project_id.value, row.identity == key),
        )
        if data is None:
            raise StaleStateError(message="Reload the exact completed source operation")
        return data
