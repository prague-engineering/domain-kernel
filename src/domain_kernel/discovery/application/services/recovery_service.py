"""Record a host decision through the existing guarded run and idempotency writer."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.data_handling import DataAccess, DataAction, DataCategory, granted
from domain_kernel.discovery.application.commands.recovery_decision import RecoveryDecision
from domain_kernel.discovery.application.dispatch_evidence import DispatchEvidence
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.policies.recovery_policy import RecoveryPolicy
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.discovery.application.state.execution_clock import ExecutionClock
from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition
from domain_kernel.discovery.domain.value_objects.recovery_receipt import RecoveryReceipt
from domain_kernel.discovery.domain.value_objects.repeat_plan import RepeatPlan
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.idempotency.operation_outcome import OperationOutcome
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from domain_kernel.discovery.application.guidance_access import GuidanceAccess
    from domain_kernel.discovery.application.protocols.discovery_transaction import (
        DiscoveryTransaction,
    )
    from domain_kernel.discovery.application.protocols.extract_proposals import ExtractProposals
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.shared.domain.value_objects.model_scope import ModelScope


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryService:
    """An inspection or a lease alone never grants duplicate-risk permission."""

    scope: ModelScope
    resources: UnitOfWorkFactory[DiscoveryTransaction]
    guidance: GuidanceAccess
    extraction: ExtractProposals | None

    @staticmethod
    def _existing(*, run: DiscoveryRun, choice: RecoveryReceipt) -> RecoveryReceipt | None:
        """Return the original disposition even after a later consumption."""
        if run.ledger is not None:
            for saved in run.ledger.decisions:
                if saved.key_digest == choice.key_digest:
                    if replace(saved, consumed=False) != choice:
                        raise IdempotencyConflictError
                    return saved
        return None

    async def record(
        self, *, plan: RepeatPlan, decision: RecoveryDecision, idempotency_key: str
    ) -> RecoveryReceipt:
        """Replay a committed identical choice before testing the current version."""
        self._require_input(plan, decision, idempotency_key)
        actor = self.guidance.actor
        supplied = decision.verified_response
        choice = RecoveryReceipt(
            plan=plan,
            actor=actor,
            disposition=decision.disposition,
            key_digest=Hashing.hash_json(value=idempotency_key).value,
            response_digest=supplied.digest if supplied else None,
        )
        return await self._write(choice=choice, decision=decision, idempotency_key=idempotency_key)

    @staticmethod
    def _require_input(plan: RepeatPlan, decision: RecoveryDecision, idempotency_key: str) -> None:
        """Accept only typed decisions with a nonempty replay key."""
        if (
            type(plan) is not RepeatPlan
            or type(decision) is not RecoveryDecision
            or type(idempotency_key) is not str
            or not idempotency_key.strip()
        ):
            raise ValueError(
                "Supply the inspected plan, typed choice and a nonempty idempotency key."
            )

    async def _write(
        self, *, choice: RecoveryReceipt, decision: RecoveryDecision, idempotency_key: str
    ) -> RecoveryReceipt:
        """Read before leasing, then fence and record a genuinely new decision."""
        actor = choice.actor
        supplied = decision.verified_response
        plan = choice.plan
        async with self.resources() as tx, tx.begin(read_only=True):
            run = await tx.discovery_runs.get(scope=self.scope, run_id=plan.run_id)
        self.guidance.require_read(prompt=run.snapshot.prompt, run_id=plan.run_id)
        ledger = run.ledger
        if ledger is None or ledger.profile.limits is None:
            raise StaleStateError(
                message="The original allowance is unavailable. Start linked work."
            )
        if supplied is not None:
            supplied.verify(
                plan=plan,
                ceiling=int(ledger.profile.limits["discovery.max_output_bytes"].effective or 0),
            )
        if existing := self._existing(run=run, choice=choice):
            return existing
        if self.extraction is None or not granted(
            authority=self.guidance.authority,
            access=DataAccess(
                action=DataAction.PROCESS,
                category=DataCategory.MODEL_REQUEST,
                actor=actor,
                reference=plan.previous_attempt_id,
            ),
        ):
            raise StaleStateError(
                message="Obtain current host authority for this exact disposition."
            )
        key = await self.extraction.history.key(version=ledger.key_version)
        profile = self.extraction.for_discovery().execution_policy(key=key)
        if profile.delivery != ledger.profile.delivery or profile.limits != ledger.profile.limits:
            raise StaleStateError(
                message="Restore the original policy and gateway before deciding."
            )
        request = Invocation.resolve(
            project_id=self.scope.project_id,
            model_id=self.scope.model_id,
            operation="record_recovery_decision",
            actor=actor,
            key=idempotency_key,
            intent=RecordCodec.to_value(value=choice),
        )
        async with self.resources() as tx, tx.begin():
            claim = await tx.operations.claim(invocation=request, owner=choice.key_digest)
            current = await tx.discovery_runs.get(scope=self.scope, run_id=plan.run_id)
            if isinstance(claim, OperationOutcome):
                saved = self._existing(run=current, choice=choice)
                if saved is not None and claim.resource_id == current.snapshot.id.value:
                    return saved
                raise IdempotencyConflictError
            if run != current or plan.version != current.snapshot.version:
                raise StaleStateError(message="Inspect a fresh repeat plan.")
            await self._record_guarded(tx=tx, current=current, choice=choice)
            await tx.operations.complete(
                invocation=request,
                lease=claim,
                outcome=OperationOutcome(
                    resource_kind="discovery_run",
                    resource_id=plan.run_id.value,
                    resource_version=str(plan.version + 1),
                ),
            )
        return choice

    async def _record_guarded(
        self, *, tx: DiscoveryTransaction, current: DiscoveryRun, choice: RecoveryReceipt
    ) -> None:
        """Hold the advancement lease only for the guarded disposition transaction."""
        ledger = current.ledger
        if ledger is None:
            raise StaleStateError(message="Missing execution ledger.")
        plan = choice.plan
        advancement = ExecutionAuthority.advancement(current)
        lease = await tx.operations.claim(invocation=advancement, owner=choice.key_digest)
        if isinstance(lease, OperationOutcome):
            raise StaleStateError(message="Inspect the completed run.")
        await tx.discovery_runs.guard(scope=self.scope, run_id=plan.run_id, version=plan.version)
        await DispatchEvidence.require_complete(transaction=tx, run=current)
        hold = await tx.discovery_runs.restoration()
        if hold is not None and not RecoveryPolicy.cleared(run=current, hold=hold):
            raise StaleStateError(message="Reconcile the restored workspace independently.")
        ExecutionAuthority.require_current(current)
        observed = ExecutionClock().observe(ledger)
        self._validate(run=replace(current, ledger=observed), choice=choice)
        updated = replace(
            current,
            snapshot=replace(current.snapshot, version=plan.version + 1),
            ledger=replace(observed, decisions=(*observed.decisions, choice)),
        )
        await tx.discovery_runs.save(run=updated, expected_version=plan.version)
        await tx.operations.release(invocation=advancement, lease=lease)

    @staticmethod
    def _validate(*, run: DiscoveryRun, choice: RecoveryReceipt) -> None:
        """Compare the proposed host choice with the exact current operation."""
        plan = choice.plan
        ledger = run.ledger
        if ledger is None:
            raise StaleStateError(message="Missing execution ledger.")
        for row in ledger.invocations:
            if row.header.id != plan.invocation_id:
                continue
            if row.header.boundary == "custom":
                previous = ledger.decision(previous=row.header.id.value)
                if (
                    plan != RecoveryPolicy.custom_plan(run=run, reader=row.header, ledger=ledger)
                    or row.header.outcome == "returned"
                    or (
                        choice.disposition is not RecoveryDisposition.REFUSE
                        and not row.header.declares_safe
                    )
                    or (
                        previous
                        and (previous.consumed or previous.disposition is choice.disposition)
                    )
                    or choice.disposition is RecoveryDisposition.VERIFIED_RESPONSE
                ):
                    break
                return
            for request in row.header.requests:
                if (
                    request.id != plan.request_id
                    or not request.attempts
                    or not request.attempts[-1].uncertain
                ):
                    continue
                previous = ledger.decision(previous=request.attempts[-1].id)
                if (
                    previous and (previous.consumed or previous.disposition is choice.disposition)
                ) or plan != DispatchPolicy.plan(run=run, request=request):
                    break
                RecoveryService._allowance(choice=choice, run=run)
                return
        raise StaleStateError(
            message="Inspect an unresolved original attempt and supply its exact plan."
        )

    @staticmethod
    def _allowance(*, choice: RecoveryReceipt, run: DiscoveryRun) -> None:
        """Reject a repeat grant when no further dispatch can be authorized."""
        if choice.disposition in (
            RecoveryDisposition.REFUSE,
            RecoveryDisposition.VERIFIED_RESPONSE,
        ):
            return
        ledger = run.ledger
        if ledger is None:
            raise StaleStateError(message="Missing execution ledger.")
        row = next(row for row in ledger.invocations if row.header.id == choice.plan.invocation_id)
        request = next(req for req in row.header.requests if req.id == choice.plan.request_id)
        limits = DispatchPolicy.limits(ledger)
        cap = limits["inference.max_calls_per_run"].configured
        if (cap is not None and ledger.spent >= cap) or DispatchPolicy.used(ledger, request) >= (
            limits["discovery.max_attempts"].effective or 0
        ):
            raise StaleStateError(message="Discovery allowance exhausted. Start fresh linked work.")
        _ = DispatchPolicy.timeout(
            ledger=ledger, stage=f"{row.key}/{DispatchPolicy.stage_name(request)}"
        )
