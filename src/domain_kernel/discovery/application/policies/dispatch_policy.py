"""Resolve the next handoff from the original run and committed attempts."""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition
from domain_kernel.discovery.domain.value_objects.repeat_plan import RepeatPlan
from domain_kernel.shared.application.idempotency.dispatch_identity import dispatch_identity
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.execution_ledger import ExecutionLedger
    from domain_kernel.discovery.domain.value_objects.logical_request import LogicalRequest
    from domain_kernel.discovery.domain.value_objects.recovery_receipt import RecoveryReceipt
    from domain_kernel.limits import LimitReport


class DispatchPolicy:
    """One allowance across every invocation, stage and retry of a managed run."""

    @staticmethod
    def limits(ledger: ExecutionLedger) -> LimitReport:
        """Never infer disabled clocks or unused calls from missing records."""
        if not ledger.complete or ledger.profile.limits is None or ledger.budget is None:
            raise DispatchDeniedError(
                message="Execution allowance unknown. Start fresh linked work."
            )
        return ledger.profile.limits

    @staticmethod
    def stage_name(request: LogicalRequest) -> str:
        """Keep validation retries within their original stage clock."""
        return f"{request.stage}/{request.stage_pass}"

    @staticmethod
    def used(ledger: ExecutionLedger, request: LogicalRequest) -> int:
        """A re-encoded request or validation retry still belongs to this stage pass."""
        return sum(
            len(prior.reservation_ids)
            for item in ledger.invocations
            if item.header.id == request.invocation_id
            for prior in item.header.requests
            if (prior.stage, prior.stage_pass) == (request.stage, request.stage_pass)
        )

    @staticmethod
    def planned(*, run: DiscoveryRun, request: LogicalRequest) -> Invocation:
        """Derive the exact marker only from the inspected run and previous attempt."""
        return Invocation.resolve(
            project_id=run.snapshot.scope.project_id,
            model_id=run.snapshot.scope.model_id,
            key=request.id,
            actor=run.actor,
            operation="pending_model_dispatch",
            intent=(
                "repeat-v1",
                run.snapshot.id.value,
                request.invocation_id.value,
                request.issuance,
                request.policy,
                request.attempts[-1].id,
            ),
        )

    @classmethod
    def plan(cls, *, run: DiscoveryRun, request: LogicalRequest) -> RepeatPlan:
        """Prepare a repeat identity without claiming the request or changing the workspace."""
        ledger = run.ledger
        if ledger is None or not request.attempts or not request.complete_history:
            raise StaleStateError(message="Inspect the original discovery request.")
        marker = cls.planned(run=run, request=request)
        return RepeatPlan(
            run_id=run.snapshot.id,
            version=run.snapshot.version,
            invocation_id=request.invocation_id,
            request_id=request.id,
            previous_attempt_id=request.attempts[-1].id,
            planned_attempt_id=dispatch_identity(
                request_key=request.id, marker=marker.request_hash.value
            ),
            intent=ledger.intent,
            policy=request.policy,
            issuance=request.issuance,
        )

    @classmethod
    def timeout(cls, *, ledger: ExecutionLedger, stage: str) -> tuple[float | None, str | None]:
        """Resolve the shortest live clock. Fail closed on incomplete timing evidence."""
        limits = cls.limits(ledger)
        budget = ledger.budget
        if budget is None or not budget.verified or (window := budget.stage(stage)) is None:
            raise DispatchDeniedError(
                message="Execution time unavailable. Start fresh authorized linked work."
            )
        clock = limits["discovery.call_timeout"]
        times = {bound.path: bound.value for bound in clock.constraints}
        times[limits.stage_timeout.path] = window.remaining
        times[limits.run_timeout.path] = budget.run.remaining
        value, path = min(
            ((float(value), path) for path, value in times.items() if value is not None),
            default=(None, None),
        )
        if value is not None and value <= 0:
            raise DispatchDeniedError(
                message=f"{path} expired before dispatch. Start new authorized work."
            )
        return value, path

    @staticmethod
    def grant(*, ledger: ExecutionLedger, request: LogicalRequest) -> RecoveryReceipt | None:
        """Refuse unrelated fallback, changed framing and automatic uncertain repeats."""
        for item in ledger.invocations:
            if (
                item.header.boundary == "custom"
                and item.header.id != request.invocation_id
                and item.header.outcome != "returned"
            ):
                decision = ledger.decision(previous=item.header.id.value)
                if decision is None or not decision.consumed:
                    raise DispatchUncertainError(
                        message="Resolve the previous custom invocation before continuing."
                    )
            for prior in item.header.requests:
                if not prior.attempts:
                    continue
                last = prior.attempts[-1]
                if not last.uncertain:
                    continue
                decision = ledger.decision(previous=last.id)
                if (
                    decision is not None
                    and decision.disposition is RecoveryDisposition.VERIFIED_RESPONSE
                    and decision.consumed
                ):
                    continue
                # A separately admitted consolidation may require a new review cycle.
                # Preserve earlier uncertainty even when the new operation is distinct.
                if (
                    item.header.outcome == "returned"
                    and item.header.id != request.invocation_id
                    and (
                        prior.stage != request.stage
                        or prior.context != request.context
                        or prior.evidence != request.evidence
                    )
                    and (decision is None or decision.disposition is not RecoveryDisposition.REFUSE)
                ):
                    continue
                if (
                    prior.id != request.id
                    or decision is None
                    or decision.consumed
                    or decision.disposition
                    not in (
                        RecoveryDisposition.ACCEPT_DUPLICATE_RISK,
                        RecoveryDisposition.VERIFIED_NO_EFFECT,
                    )
                    or decision.plan.run_id != request.run_id
                    or decision.plan.intent != ledger.intent
                    or decision.plan.issuance != request.issuance
                    or decision.plan.invocation_id != request.invocation_id
                    or decision.plan.request_id != request.id
                    or decision.plan.policy != request.policy
                ):
                    raise DispatchUncertainError(
                        message="A previous send is unresolved. Inspect recovery before repeating."
                    )
                return decision
        return None

    @classmethod
    def reserve(
        cls, *, ledger: ExecutionLedger, request: LogicalRequest, planned_id: str
    ) -> ExecutionLedger:
        """Consume the grant and charge the attempt together under the guarded writer."""
        limits = cls.limits(ledger)
        grant = cls.grant(ledger=ledger, request=request)
        cap = limits["inference.max_calls_per_run"].configured
        if cap is not None and ledger.spent >= cap:
            raise DispatchDeniedError(
                message="inference.max_calls_per_run exhausted. Start fresh authorized work."
            )
        maximum = limits["discovery.max_attempts"].effective
        if maximum is None or cls.used(ledger, request) >= maximum:
            raise DispatchDeniedError(
                message="The discovery stage attempt limit is exhausted. Inspect recovery."
            )
        active = sum(
            send.slot_active
            for item in ledger.invocations
            for req in item.header.requests
            for send in req.attempts
            if grant is None or send.id != grant.plan.previous_attempt_id
        )
        if active >= (limits["inference.max_concurrent_calls"].effective or 0):
            raise DispatchDeniedError(
                message="No free call slot. Verify outstanding effects before continuing."
            )
        if (
            request.attempts
            and request.attempts[-1].outcome in ("success", "received", "oversize", "truncated")
            and grant is None
        ):
            raise DispatchDeniedError(
                message="Exact replay unavailable. Restore the original captured reply."
            )
        if grant is None:
            return ledger
        if grant.plan.planned_attempt_id != planned_id:
            raise DispatchUncertainError(message="Inspect the exact authorized repeat.")
        return ledger.consume(grant)
