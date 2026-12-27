"""Plan and apply scoped payload removals without changing source or publication identity."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError

from domain_kernel.data_handling import DataAccess, DataAction, DataCategory, granted
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.retained_data import (
    PayloadReference,
    RemovalCapability,
    RemovalPlan,
    RemovalResult,
    RetainedData,
    RetainedItem,
)
from domain_kernel.shared.application.protocols.artifact_audit import ArtifactAudit
from domain_kernel.shared.domain.entities.audit_record import AuditRecord
from domain_kernel.shared.domain.enums.audit_action import AuditAction
from domain_kernel.shared.domain.enums.audit_outcome import AuditOutcome
from domain_kernel.shared.errors.retention_denied_error import RetentionDeniedError
from domain_kernel.shared.errors.scope_mismatch_error import ScopeMismatchError
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.audit_id import AuditId
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.application.service import original_key, source_transaction
from domain_kernel.sources.infrastructure.filesystem_store import FilesystemOriginalStore

if TYPE_CHECKING:
    from domain_kernel._journal_payloads import Journal
    from domain_kernel.discovery.application.results.model_response import ModelResponse
    from domain_kernel.projects.domain.identifiers.project_id import ProjectId
    from domain_kernel.shared.application.protocols.transaction import Transaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.sources.application.service import SourceRuntime
    from domain_kernel.sources.domain.models import SourceRevision

_WORKSPACE = (DataCategory.EXTRACTED_TEXT, DataCategory.EVIDENCE_EXCERPT)
_JOURNAL = (DataCategory.MODEL_REQUEST, DataCategory.MODEL_RESPONSE)
_LIMITATIONS = (
    "Scope includes workspace payloads, indexed journals and managed filesystem originals.",
    "Check unindexed journals, external stores, providers, backups and exports separately.",
    "Quotations and attribution can remain. Removal does not certify physical erasure.",
)
_PLAN = TypeAdapter(RemovalPlan)


@dataclass(frozen=True, kw_only=True)
class PayloadService:
    """Bind the host actor, current project and available storage adapters."""

    project: ProjectId
    actor: str
    resources: UnitOfWorkFactory[Transaction]
    runtime: SourceRuntime
    journals: tuple[Journal, ...]

    def _authorize(self, *, target: PayloadReference, action: DataAction) -> None:
        if type(target) is not PayloadReference or target.project_id != self.project:
            raise ScopeMismatchError
        authority = self.runtime.data_authority
        if not granted(
            authority=authority,
            access=DataAccess(
                actor=self.actor, action=action, category=target.category, reference=target.key
            ),
        ):
            raise RetentionDeniedError(
                message="Obtain current host permission for this payload operation."
            )

    async def _revision(self, *, target: PayloadReference) -> SourceRevision:
        async with source_transaction(resources=self.resources) as tx, tx.begin(read_only=True):
            current = await tx.sources.revision(
                project_id=self.project, source_id=target.source_id, revision_id=target.revision_id
            )
            if current is None:
                raise ScopeMismatchError
            return current

    def _journal(self, *, target: PayloadReference) -> Journal:
        for journal in self.journals:
            if journal.location == target.location:
                return journal
        raise ReplayUnavailableError(
            message="Restore the authorized journal binding. No provider was called."
        )

    async def replay(self, *, target: PayloadReference) -> ModelResponse:
        """Read only an exact response from this project, never a provider."""
        self._authorize(target=target, action=DataAction.READ)
        _ = await self._revision(target=target)
        return await asyncio.to_thread(self._journal(target=target).replay, target=target)

    async def inspect(self, *, revision: SourceRevision | None, run: str | None) -> RetainedData:
        """Read scoped inventory metadata without dereferencing any upstream source."""
        if (revision is None) == (run is None):
            raise ValueError("Select exactly one source revision or discovery run.")
        items: list[RetainedItem] = []
        if revision is not None:
            items.extend(await self._source_items(revision=revision))
        for journal in self.journals:
            items.extend(
                await asyncio.to_thread(
                    journal.inventory, project=self.project, revision=revision, run=run
                )
            )
        return RetainedData(items=tuple(dict.fromkeys(items)), limitations=_LIMITATIONS)

    async def _source_items(self, *, revision: SourceRevision) -> list[RetainedItem]:
        if revision.project_id != self.project:
            raise ScopeMismatchError
        async with source_transaction(resources=self.resources) as tx, tx.begin(read_only=True):
            if revision != await tx.sources.revision(
                project_id=self.project,
                source_id=revision.source_id,
                revision_id=revision.revision_id,
            ):
                raise ScopeMismatchError
            payloads = await tx.sources.retained_payloads(revision=revision)
        items: list[RetainedItem] = []

        def add(
            category: DataCategory,
            key: str,
            version: str,
            capability: RemovalCapability,
            reason: str,
        ) -> None:
            items.append(
                RetainedItem(
                    reference=PayloadReference(
                        project_id=self.project,
                        source_id=revision.source_id,
                        revision_id=revision.revision_id,
                        category=category,
                        location="filesystem" if category is DataCategory.ORIGINAL else "workspace",
                        key=key,
                        version=version,
                    ),
                    removal_capability=capability,
                    explanation=reason,
                )
            )

        identity = revision.revision_id.value
        add(
            DataCategory.EXECUTION_RECORD,
            identity,
            identity,
            RemovalCapability.STRUCTURAL,
            "Source identity and attribution remain.",
        )
        if payloads.statement is not None:
            add(
                DataCategory.STATEMENT,
                identity,
                payloads.statement,
                RemovalCapability.STRUCTURAL,
                "The authored statement and its attribution remain together.",
            )
        for category, digest in zip(_WORKSPACE, (payloads.text, payloads.excerpts), strict=True):
            if digest:
                add(
                    category,
                    identity,
                    digest,
                    RemovalCapability.REMOVABLE,
                    "Evidence may require its original or become unavailable.",
                )
        digest = ContentHash(value=identity)
        key = original_key(project_id=self.project, digest=digest)
        for store in self.runtime.stores.values():
            if (
                type(store) is FilesystemOriginalStore
                and await store.verify(
                    project_id=self.project,
                    key=key,
                    digest=digest,
                    byte_length=revision.byte_length,
                )
                is not None
            ):
                add(
                    DataCategory.ORIGINAL,
                    store.provider_scope,
                    identity,
                    RemovalCapability.SHARED
                    if payloads.shared_original
                    else RemovalCapability.REMOVABLE,
                    "The stored original supports multiple sources."
                    if payloads.shared_original
                    else "Evidence requiring the retained original may become unavailable.",
                )
        return items

    async def plan(self, *, targets: tuple[PayloadReference, ...]) -> RemovalPlan:
        """Resolve targets afresh. A caller never supplies a storage path."""
        if not targets or len(set(targets)) != len(targets):
            raise ValueError("Select distinct managed payloads.")
        effects: list[str] = []
        for target in targets:
            self._authorize(target=target, action=DataAction.REMOVE)
            revision = await self._revision(target=target)
            data = await self.inspect(revision=revision, run=None)
            match = next((item for item in data.items if item.reference == target), None)
            if match is None or match.removal_capability is not RemovalCapability.REMOVABLE:
                raise StaleStateError(
                    message="Reinspect the payload. Shared or structural copies must remain."
                )
            effects.append(match.explanation)
        return RemovalPlan(targets=targets, consequences=tuple(effects))

    async def _event(self, *, identity: str) -> RemovalPlan | None:
        async with self.resources() as tx, tx.begin(read_only=True):
            if not isinstance(tx.audit, ArtifactAudit):
                raise StaleStateError(message="Use a workspace with attributable removal receipts.")
            event = await tx.audit.get(audit_id=AuditId(value=identity))
        if event is None:
            return None
        if (
            event.project_id != self.project
            or event.actor != self.actor
            or event.action is not AuditAction.REMOVE_RETAINED_DATA
            or not event.reason
        ):
            raise ScopeMismatchError
        try:
            return _PLAN.validate_json(event.reason, strict=True)
        except ValidationError:
            raise StaleStateError(message="Restore the verified removal receipt.") from None

    async def _record(self, *, identity: str, plan: RemovalPlan, finished: bool) -> None:
        async with source_transaction(resources=self.resources) as tx, tx.begin():
            if not finished:
                for target in plan.targets:
                    if target.category not in _WORKSPACE:
                        continue
                    revision = await tx.sources.revision(
                        project_id=self.project,
                        source_id=target.source_id,
                        revision_id=target.revision_id,
                    )
                    if revision is None:
                        raise ScopeMismatchError
                    await tx.sources.remove_payloads(
                        revision=revision,
                        text=target.category is DataCategory.EXTRACTED_TEXT,
                        expected_version=target.version,
                    )
            await tx.audit.append(
                record=AuditRecord(
                    id=AuditId(value=identity + "-done" if finished else identity),
                    project_id=self.project,
                    model_id=None,
                    action=AuditAction.REMOVE_RETAINED_DATA,
                    outcome=AuditOutcome.SUCCEEDED if finished else AuditOutcome.STARTED,
                    actor=self.actor,
                    recorded_at=datetime.now(tz=UTC),
                    before=(),
                    after=(),
                    parent_id=AuditId(value=identity) if finished else None,
                    reason=_PLAN.dump_json(plan).decode(),
                )
            )

    async def _external(self, *, target: PayloadReference) -> None:
        self._authorize(target=target, action=DataAction.REMOVE)
        if target.category in _JOURNAL:
            await asyncio.to_thread(self._journal(target=target).remove, target=target)
        elif target.category is DataCategory.ORIGINAL:
            revision = await self._revision(target=target)
            current = await self._source_items(revision=revision)
            if any(
                item.reference == target and item.removal_capability is RemovalCapability.SHARED
                for item in current
            ):
                raise StaleStateError(
                    message="A new source shares the original. Reinspect the affected sources."
                )
            for store in self.runtime.stores.values():
                if type(store) is FilesystemOriginalStore and store.provider_scope == target.key:
                    digest = ContentHash(value=revision.revision_id.value)
                    await asyncio.to_thread(
                        store.remove_original,
                        key=original_key(project_id=self.project, digest=digest),
                        digest=digest,
                        byte_length=revision.byte_length,
                    )
                    return
            raise StaleStateError(
                message="Restore the original store binding before completing removal."
            )

    async def remove(self, *, plan: RemovalPlan, key: str) -> RemovalResult:
        """Persist the exact plan before external work. A repeated key resumes this plan only."""
        TextValidation.require_text(value=key, field="Removal idempotency key")
        identity = "remove-" + Hashing.hash_json(
            value=(self.project.value, key)
        ).value.removeprefix("sha256:")
        previous = await self._event(identity=identity)
        if previous is None:
            if await self.plan(targets=plan.targets) != plan:
                raise StaleStateError(message="Review an unchanged removal plan.")
            await self._record(identity=identity, plan=plan, finished=False)
        elif previous != plan:
            raise StaleStateError(message="Use the original plan for this removal key.")
        if await self._event(identity=identity + "-done") is None:
            for target in plan.targets:
                await self._external(target=target)
            await self._record(identity=identity, plan=plan, finished=True)
        return await self.verify(identity=identity)

    async def verify(self, *, identity: str) -> RemovalResult:
        """Check storage again rather than trusting a prior success flag."""
        plan = await self._event(identity=identity)
        if plan is None:
            raise StaleStateError(message="Select the recorded removal ID.")
        absent: list[PayloadReference] = []
        for target in plan.targets:
            self._authorize(target=target, action=DataAction.REMOVE)
            revision = await self._revision(target=target)
            if target.category in _JOURNAL:
                journal = self._journal(target=target)
                if not await asyncio.to_thread(journal.available, target=target):
                    absent.append(target)
                continue
            if target.category is DataCategory.ORIGINAL and not any(
                s.provider_scope == target.key for s in self.runtime.stores.values()
            ):
                raise StaleStateError(message="Restore the original store for verification.")
            current = await self.inspect(revision=revision, run=None)
            if not any(
                item.category == target.category
                and item.location == target.location
                and item.reference.key == target.key
                for item in current.items
            ):
                absent.append(target)
        return RemovalResult(
            id=identity,
            verified=len(absent) == len(plan.targets)
            and await self._event(identity=identity + "-done") == plan,
            unavailable=tuple(absent),
            limitations=_LIMITATIONS,
        )
