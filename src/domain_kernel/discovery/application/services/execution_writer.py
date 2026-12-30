"""Commit execution facts through the existing guarded discovery checkpoint."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.data_handling import DataAccess, DataAction, DataCategory, granted
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.policies.recovery_policy import RecoveryPolicy
from domain_kernel.discovery.application.protocols.discovery_transaction import DiscoveryTransaction
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.shared.application.idempotency.dispatch_identity import dispatch_identity
from domain_kernel.shared.application.protocols.lease_inspection import LeaseInspection
from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from domain_kernel.discovery.application.guidance_access import GuidanceAccess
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
    from domain_kernel.discovery.domain.value_objects.recovery_receipt import RecoveryReceipt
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
    guidance: GuidanceAccess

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

    async def begin_stage(self, *, name: str) -> None:
        """Checkpoint a stage before it can consume time preparing evidence or retrying."""
        ledger = self.ledger
        limits = DispatchPolicy.limits(ledger)
        budget = ledger.budget
        key = self.extraction.invocation.idempotency_key
        if budget is None:
            raise AdmissionService.refusal()
        if any(
            f"{row.key}/{DispatchPolicy.stage_name(req)}"
            not in {stage.name for stage in budget.stages}
            for row in ledger.invocations
            for req in row.header.requests
        ):
            raise DispatchDeniedError(
                message="Stage time unavailable. Start fresh authorized linked work."
            )
        if budget.begin(key=key, name=name, limits=limits) is budget:
            return
        run = self.owner.run
        async with self._fenced(resolving=None) as tx:
            current = self.owner.clock.observe(ledger, advance=True)
            if current.budget is None:
                raise AdmissionService.refusal()
            updated = replace(
                run,
                snapshot=replace(run.snapshot, version=run.snapshot.version + 1),
                ledger=replace(
                    current, budget=current.budget.begin(key=key, name=name, limits=limits)
                ),
            )
            await tx.discovery_runs.save(run=updated, expected_version=run.snapshot.version)
        self.owner.run = updated

    async def check_entry(self, *, custom: bool = False) -> None:
        """Recheck current grants and restored-work authority just before external entry."""
        async with self._fenced(resolving=None) as tx:
            await self._restored(tx=tx, custom=custom)
        if custom:
            self.owner.clock.require_run(self.owner.run)
            self.require_processing(self.owner.run.snapshot.id.value)
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError

    def require_processing(self, reference: str) -> None:
        """Recheck permission outside the transaction at this host boundary."""
        if not granted(
            authority=self.guidance.authority,
            access=DataAccess(
                actor=self.guidance.actor,
                action=DataAction.PROCESS,
                category=DataCategory.MODEL_REQUEST,
                reference=reference,
            ),
        ):
            raise DispatchDeniedError(
                message="Obtain host processing permission for this operation."
            )

    async def _restored(self, *, tx: DiscoveryTransaction, custom: bool = False) -> None:
        """Require both the live grant and applicable restoration clearance."""
        ExecutionAuthority.require_current(self.owner.run)
        hold = await tx.discovery_runs.restoration()
        if hold is None:
            return
        if not RecoveryPolicy.cleared(run=self.owner.run, hold=hold, custom=custom):
            raise DispatchDeniedError(
                message="Resolve the restored workspace hold for this exact run and authority."
            )

    async def _charge(
        self, *, tx: DiscoveryTransaction, pending: Invocation, ledger: ExecutionLedger
    ) -> ExecutionLedger:
        """Serialize marker replacement and grant consumption with the reservation."""
        await self._restored(tx=tx)
        request = next(
            item for item in self.current.header.requests if item.id == pending.idempotency_key
        )
        _ = DispatchPolicy.timeout(
            ledger=ledger, stage=f"{self.current.key}/{DispatchPolicy.stage_name(request)}"
        )
        charged = DispatchPolicy.reserve(
            ledger=ledger,
            request=request,
            planned_id=dispatch_identity(request_key=request.id, marker=pending.request_hash.value),
        )
        if not isinstance(tx.operations, PendingDispatches):
            raise AdmissionService.refusal()
        if request.attempts and request.attempts[-1].uncertain:
            await tx.operations.replace_dispatch(attempt=pending, previous=request.attempts[-1].id)
        elif not await tx.operations.reserve_dispatch(attempt=pending):
            raise DispatchUncertainError(
                message="A provider attempt is unresolved. Reconcile it before retrying."
            )
        return charged

    async def save(
        self,
        *,
        record: InvocationRecord,
        pending: Invocation | None = None,
        resolving: Invocation | None = None,
        verified: RecoveryReceipt | None = None,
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
            async with self._fenced(resolving=resolving) as tx:
                ledger = self.owner.clock.observe(ledger, advance=True)
                if verified is not None:
                    ledger = ledger.consume(verified)
                if pending is not None:
                    ledger = await self._charge(tx=tx, pending=pending, ledger=ledger)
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
            if not isinstance(error, Exception) or isinstance(
                error, (DispatchUncertainError, DispatchDeniedError)
            ):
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
        self, *, resolving: Invocation | None
    ) -> AsyncGenerator[DiscoveryTransaction]:
        """Reserve or resolve inside both fences. Keep adapter calls outside the transaction."""
        async with self.resources() as transaction, transaction.begin():
            tx = await AdmissionService.current(transaction=transaction, owner=self.owner)
            if not isinstance(tx.operations, LeaseInspection) or not await tx.operations.is_current(
                invocation=self.extraction.invocation, lease=self.extraction.lease, lock=True
            ):
                raise AdmissionService.refusal()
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
