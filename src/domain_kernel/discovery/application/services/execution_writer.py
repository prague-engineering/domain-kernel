"""Commit execution facts through the existing guarded discovery checkpoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.protocols.discovery_transaction import DiscoveryTransaction
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.shared.application.idempotency.dispatch_identity import dispatch_identity
from domain_kernel.shared.application.protocols.lease_inspection import LeaseInspection
from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from domain_kernel.discovery.application.protocols.extraction_transaction import (
        ExtractionTransaction,
    )
    from domain_kernel.discovery.application.state.leased_extraction import _LeasedExtraction
    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.execution_ledger import ExecutionLedger
    from domain_kernel.discovery.domain.value_objects.execution_profile import ExecutionProfile
    from domain_kernel.discovery.domain.value_objects.invocation_record import InvocationRecord
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionWriter:
    """Hold references to renewable leases, never an open unit of work."""

    owner: _Worker
    extraction: _LeasedExtraction
    resources: UnitOfWorkFactory[ExtractionTransaction]
    key: ExecutionKey
    profile: ExecutionProfile

    @property
    def ledger(self) -> ExecutionLedger:
        """Refuse execution based on historical or unverified intent."""
        ledger = self.owner.run.ledger
        if ledger is None or ledger.key_version != self.key.version:
            raise AdmissionService.refusal()
        return ledger

    @property
    def current(self) -> InvocationRecord:
        """Select the original reader independently of the current worker token."""
        if self.ledger.invocations:
            item = self.ledger.invocations[-1]
            if item.key == self.extraction.invocation.idempotency_key:
                return item
        raise AdmissionService.refusal()

    @property
    def generation(self) -> str:
        """Identify this grant without exporting either live lease."""
        return self.key.fingerprint("lease", (self.owner.lease.token, self.extraction.lease.token))

    async def save(
        self,
        *,
        record: InvocationRecord,
        pending: Invocation | None = None,
        resolving: Invocation | None = None,
    ) -> None:
        """Commit a checkpoint and its dispatch transition under both operation fences."""
        run = self.owner.run
        ledger = self.ledger
        rows = ledger.invocations
        if record.key != self.extraction.invocation.idempotency_key or (
            pending is not None and resolving is not None
        ):
            raise AdmissionService.refusal()
        if rows and rows[-1].key == record.key:
            if rows[-1].header.id != record.header.id:
                raise AdmissionService.refusal()
            rows = rows[:-1]
        updated = run
        try:
            async with self._fenced(pending=pending, resolving=resolving) as tx:
                if pending is not None:
                    record = self._bind_grant(record=record, pending=pending)
                updated = replace(
                    run,
                    snapshot=replace(run.snapshot, version=run.snapshot.version + 1),
                    ledger=ledger.checkpoint(invocations=(*rows, record)),
                )
                await tx.discovery_runs.save(run=updated, expected_version=run.snapshot.version)
        except BaseException as error:
            if pending is None and resolving is None:
                raise
            # A lost COMMIT reply can leave either transition durable. Read under a new
            # transaction before any failure checkpoint and stop this call in either case.
            await self._reconcile(proposed=updated)
            # A rejected duplicate has an existing unresolved marker, not a lost COMMIT.
            if not isinstance(error, Exception) or isinstance(error, DispatchUncertainError):
                raise
            transition = "resolution" if resolving is not None else "reservation"
            raise DispatchUncertainError(
                message=f"The attempt {transition} was not confirmed. Inspect discovery history."
            ) from None
        self.owner.run = updated

    def _bind_grant(self, *, record: InvocationRecord, pending: Invocation) -> InvocationRecord:
        """Bind only the new attempt to the leases held after both rows are locked."""
        for request in record.header.requests:
            if request.id != pending.idempotency_key or not request.attempts:
                continue
            attempt = request.attempts[-1]
            if attempt.id != dispatch_identity(
                request_key=request.id, marker=pending.request_hash.value
            ):
                break
            generation = self.generation
            if generation == attempt.lease_generation:
                return record
            # A heartbeat completed between assembly and acquisition of the writer locks.
            bound = replace(attempt, lease_generation=generation)
            return record.with_request(
                request=replace(request, attempts=(*request.attempts[:-1], bound))
            )
        raise AdmissionService.refusal()

    @asynccontextmanager
    async def _fenced(
        self, *, pending: Invocation | None, resolving: Invocation | None
    ) -> AsyncGenerator[DiscoveryTransaction]:
        """Reserve or resolve inside both fences. Keep adapter calls outside the transaction."""
        async with self.resources() as transaction, transaction.begin():
            tx = await AdmissionService.current(transaction=transaction, owner=self.owner)
            if not isinstance(tx.operations, LeaseInspection) or not await tx.operations.is_current(
                invocation=self.extraction.invocation, lease=self.extraction.lease, lock=True
            ):
                raise AdmissionService.refusal()
            if pending is not None and (
                not isinstance(tx.operations, PendingDispatches)
                or not await tx.operations.reserve_dispatch(attempt=pending)
            ):
                raise DispatchUncertainError(
                    message="A provider attempt is unresolved. Reconcile it before retrying."
                )
            yield tx
            if resolving is not None:
                if not isinstance(tx.operations, PendingDispatches):
                    raise AdmissionService.refusal()
                # The exact scoped token must be deleted or the checkpoint rolls back.
                await tx.operations.resolve_dispatch(attempt=resolving)
            if not await tx.operations.is_current(
                invocation=self.extraction.invocation, lease=self.extraction.lease, lock=True
            ):
                raise AdmissionService.refusal()
            await AdmissionService.fence(transaction=tx, owner=self.owner)

    async def _reconcile(self, *, proposed: DiscoveryRun) -> None:
        """Recover exactly our durable checkpoint without adopting a successor's state."""
        state = proposed.snapshot
        async with self.resources() as transaction, transaction.begin(read_only=True):
            if not isinstance(transaction, DiscoveryTransaction):
                raise AdmissionService.refusal()
            saved = await transaction.discovery_runs.get(scope=state.scope, run_id=state.id)
        if saved == proposed:
            self.owner.run = saved
        elif saved != self.owner.run:
            raise AdmissionService.refusal()
