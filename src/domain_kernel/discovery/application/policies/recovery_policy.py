"""Derive advice from a single detached read. No claim, decision or send occurs here."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.discovery.application.state.execution_clock import ExecutionClock
from domain_kernel.discovery.domain.enums.duplicate_risk import DuplicateRisk
from domain_kernel.discovery.domain.enums.recovery_action import RecoveryAction
from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition
from domain_kernel.discovery.domain.enums.run_status import RunStatus
from domain_kernel.discovery.domain.value_objects.recovery_item import RecoveryItem
from domain_kernel.discovery.domain.value_objects.repeat_plan import RepeatPlan
from domain_kernel.limits import LimitConstraint, LimitRecord, LimitReport, LimitState
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.discovery_history import DiscoveryHistory
    from domain_kernel.discovery.domain.value_objects.discovery_step import DiscoveryStep
    from domain_kernel.discovery.domain.value_objects.execution_ledger import ExecutionLedger
    from domain_kernel.discovery.domain.value_objects.logical_request import LogicalRequest
    from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation
    from domain_kernel.maintenance.contracts import RestoredHold


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryPolicy:
    """Apply the registered stop, local work, limits, resolution and repeat ordering."""

    run: DiscoveryRun
    history: DiscoveryHistory
    held: bool
    authorized: bool

    @staticmethod
    def _progress(record: LimitRecord, used: float) -> LimitRecord:
        """Report spending even when the host explicitly removed the ceiling."""
        maximum = record.effective
        return replace(
            record, used=used, remaining=None if maximum is None else max(0, maximum - used)
        )

    @staticmethod
    def _unknown(record: LimitRecord) -> LimitRecord:
        """Mark incomplete evidence without inventing a remaining allowance."""
        return replace(
            record,
            constraints=(LimitConstraint(path="history", state=LimitState.UNKNOWN, value=None),),
        )

    @staticmethod
    def _clock(record: LimitRecord, remaining: float | None) -> LimitRecord:
        """Apply the tighter remaining time without changing the configured value."""
        if remaining is None or record.configured is None:
            return record
        return replace(
            record,
            used=record.configured - remaining,
            remaining=remaining,
            constraints=(
                *record.constraints,
                LimitConstraint(path=record.path + ".remaining", value=remaining),
            ),
        )

    @staticmethod
    def cleared(*, run: DiscoveryRun, hold: RestoredHold, custom: bool = False) -> bool:
        """A new lease or repeat choice does not clear a restored copy."""
        binding = hold.binding
        ledger = run.ledger
        return (
            binding is not None
            and ledger is not None
            and binding.actor == run.actor
            and binding.intent == ledger.intent
            and binding.authority == ledger.profile.identity
            and hold.eligible(
                work=binding,
                boundary="custom" if custom else "managed",
                operation="continuation",
                authorized=True,
                policy_allows=True,
                allowance_remaining=True,
            )
        )

    def _limits(
        self, ledger: ExecutionLedger, *, request: LogicalRequest | None
    ) -> LimitReport | None:
        """Measure one step against its original attempts, slots and live clocks."""
        limits = ledger.profile.limits
        if limits is None:
            return None
        budget = ledger.budget
        active = None
        if budget is not None:
            active = budget.stages[-1] if budget.stages else None
            if request is not None:
                key = next(
                    r.key for r in ledger.invocations if r.header.id == request.invocation_id
                )
                active = budget.stage(f"{key}/{DispatchPolicy.stage_name(request)}")
        unknown = budget is None or not budget.verified or (request is not None and active is None)
        intact = ledger.complete and all(
            req.complete_history for owner in self.history.invocations for req in owner.requests
        )
        slots = sum(
            send.slot_active
            for item in ledger.invocations
            for req in item.header.requests
            for send in req.attempts
        )
        counts = {
            "inference.max_calls_per_run": ledger.spent,
            "inference.max_concurrent_calls": slots,
            "discovery.max_attempts": DispatchPolicy.used(ledger, request) if request else 0,
        }
        remaining = {
            limits.run_timeout.path: budget.run.remaining if budget else None,
            limits.stage_timeout.path: active.remaining if active else None,
        }

        def measured(item: LimitRecord) -> LimitRecord:
            """Apply the same clock reading to each applicable constraint."""
            if item.path in counts:
                return self._progress(item, counts[item.path]) if intact else self._unknown(item)
            if item.path in remaining:
                return self._unknown(item) if unknown else self._clock(item, remaining[item.path])
            if item.path != "discovery.call_timeout":
                return item
            if unknown:
                return self._unknown(item)
            constraints = tuple(
                replace(c, value=remaining[c.path])
                if c.path in remaining and remaining[c.path] is not None
                else c
                for c in item.constraints
            )
            value = replace(item, constraints=constraints)
            return replace(value, remaining=value.effective)

        return LimitReport(records=tuple(measured(item) for item in limits))

    def _withdrawn(self) -> str | None:
        """Distinguish a confirmed stop from missing or inconsistent decisions."""
        try:
            states = {item.state for item in ExecutionAuthority.current(self.run)}
        except StaleStateError:
            return "Stop unconfirmed. Verify the original authorization and stop history."
        if "withdrawn" in states:
            return "Stop unconfirmed. Verify the withdrawal with the current owner."
        if "stopped" in states:
            return "Stopped. Obtain explicit continuation of this exact work."
        return None

    def _stop(self, limits: LimitReport | None) -> str | None:
        """Resolve prohibitions that also prevent automatic local continuation."""
        if self.held:
            return "Restored workspace held. Obtain matching host reconciliation."
        if stopped := self._withdrawn():
            return stopped
        if self.run.snapshot.status is RunStatus.CANCELLED:
            return "Stopped by cancellation. Obtain explicit authorized continuation."
        if not self.authorized:
            return "Authority unavailable. Confirm the original host permission."
        if limits is None or limits.run_timeout.state is LimitState.UNKNOWN:
            return "Time or policy unknown. Start fresh authorized linked work."
        return (
            "inference.run_timeout_seconds expired. Start fresh authorized linked work."
            if limits.run_timeout.state is LimitState.EXHAUSTED
            else None
        )

    def _item(self, *, ledger: ExecutionLedger | None, step: DiscoveryStep) -> RecoveryItem:
        """Report the first applicable action, with evidence for this step alone."""
        reader = next((r for r in self.history.invocations if r.id == step.invocation_id), None)
        request = (
            next((req for req in reader.requests if req.id == step.request_id), None)
            if reader
            else None
        )
        attempt = request.attempts[-1] if request and request.attempts else None
        limits = self._limits(ledger, request=request) if ledger else None
        risk, plan = self._risk(ledger=ledger, step=step, reader=reader, request=request)
        receipt = ledger.decision(previous=plan.previous_attempt_id) if plan and ledger else None
        if receipt and receipt.consumed:
            plan = None

        def result(action: RecoveryAction, message: str) -> RecoveryItem:
            """Keep advice, typed risk and the remaining allowance together."""
            count = limits["inference.max_calls_per_run"] if limits else None
            detail = f" {count.explanation}" if count else ""
            return RecoveryItem(
                step_id=step.id,
                next_action=action,
                duplicate_risk=risk,
                repeat_plan=plan,
                limits=limits,
                explanation=(
                    f"{step.operation} {step.outcome or step.dispatch}. {message} "
                    f"Duplicate risk {risk.value}.{detail}"
                ),
            )

        stop = self._stop(limits)
        if stop or limits is None:
            return result(RecoveryAction.STOP_RUN, stop or "Missing limits.")
        if receipt and receipt.disposition is RecoveryDisposition.REFUSE:
            return result(RecoveryAction.STOP_RUN, "Repeat refused. Obtain a new disposition.")
        if step.operation == "alignment" and step.draft_id is not None:
            return result(RecoveryAction.RESUME_ADMITTED, "Resume committed work without a call.")
        if (
            step.outcome == "sealed"
            or (
                attempt
                and attempt.replay.response == "available"
                and attempt.outcome not in ("timeout", "invalid", "oversize", "truncated")
            )
            or (receipt and receipt.disposition is RecoveryDisposition.VERIFIED_RESPONSE)
        ):
            return result(
                RecoveryAction.USE_SAVED_REPLY,
                "Revalidate the exact captured reply without a call.",
            )
        if (
            reader
            and reader.boundary != "custom"
            and limits["inference.max_concurrent_calls"].state is LimitState.EXHAUSTED
            and not (plan and attempt and attempt.slot_active)
        ):
            return result(RecoveryAction.STOP_RUN, "No free slot. Verify the outstanding call.")
        action, reason = self._repeat(
            step=step,
            limits=limits,
            reader=reader,
            unresolved=plan is not None,
            authorized=receipt is not None and not receipt.consumed,
        )
        return result(action, reason)

    def _risk(
        self,
        *,
        ledger: ExecutionLedger | None,
        step: DiscoveryStep,
        reader: ReaderInvocation | None,
        request: LogicalRequest | None,
    ) -> tuple[DuplicateRisk, RepeatPlan | None]:
        """Offer a stable repeat identity only for a verifiable prior operation."""
        if not ledger or not ledger.complete or step.dispatch == "unknown":
            return DuplicateRisk.UNKNOWN, None
        if reader and reader.boundary == "custom" and not reader.requests:
            return DuplicateRisk.POSSIBLE, self.custom_plan(
                run=self.run, reader=reader, ledger=ledger
            )
        if request and request.complete_history and request.attempts:
            attempt = request.attempts[-1]
            if attempt.uncertain:
                return DuplicateRisk.POSSIBLE, DispatchPolicy.plan(run=self.run, request=request)
            if attempt.handoff == "not_sent":
                return DuplicateRisk.RULED_OUT, None
        if step.dispatch == "unreserved":
            return DuplicateRisk.RULED_OUT, None
        return DuplicateRisk.UNKNOWN, None

    @staticmethod
    def _repeat(
        *,
        step: DiscoveryStep,
        limits: LimitReport,
        reader: ReaderInvocation | None,
        unresolved: bool,
        authorized: bool,
    ) -> tuple[RecoveryAction, str]:
        """Distinguish an exhausted step from one eligible for a host decision."""
        if reader and reader.boundary == "custom":
            if not reader.declares_safe:
                return (
                    RecoveryAction.STOP_RUN,
                    "Custom repeat safety is unverified. Consult the host.",
                )
        elif (
            step.dispatch == "unknown"
            or limits["inference.max_calls_per_run"].state
            in (LimitState.UNKNOWN, LimitState.EXHAUSTED)
            or limits.stage_timeout.state in (LimitState.UNKNOWN, LimitState.EXHAUSTED)
            or limits["discovery.max_attempts"].state is LimitState.EXHAUSTED
        ):
            return (
                RecoveryAction.STOP_RUN,
                "Allowance unavailable or expired. Start new authorized linked work.",
            )
        if unresolved and not authorized:
            return RecoveryAction.CHECK_PREVIOUS_ATTEMPT, (
                "Delivery and billing are unknown. Refuse, verify the outcome or "
                "accept possible duplicate charges."
            )
        if authorized or step.dispatch == "unreserved" or step.outcome == "denied":
            return RecoveryAction.RETRY_WITHIN_POLICY, (
                "Recheck authorization before retrying within the original limits."
            )
        return (
            RecoveryAction.STOP_RUN,
            "Verify the previous result. Exact replay may be unavailable.",
        )

    @staticmethod
    def custom_plan(
        *, run: DiscoveryRun, reader: ReaderInvocation, ledger: ExecutionLedger
    ) -> RepeatPlan:
        """Bind the host choice to both the previous and proposed reader invocation."""
        state = run.snapshot
        return RepeatPlan(
            run_id=state.id,
            version=state.version,
            invocation_id=reader.id,
            request_id=reader.id.value,
            previous_attempt_id=reader.id.value,
            planned_attempt_id=Hashing.hash_json(
                value=(ledger.intent, reader.id.value, reader.issuance, reader.policy)
            ).value,
            intent=ledger.intent,
            policy=reader.policy,
            issuance=reader.issuance,
        )

    def project(self) -> DiscoveryHistory:
        """Observe UTC once for the complete read. Never persist an inspection."""
        ledger = self.run.ledger
        if ledger and ledger.budget and ledger.profile.limits:
            ledger = replace(
                ledger,
                budget=ledger.budget.observe(
                    now=ExecutionClock.utc_now(), elapsed=0.0, limits=ledger.profile.limits
                ),
            )
        outstanding = self.history.outstanding_steps
        if not outstanding and self._withdrawn():
            # A stop after admission preserves the completed step and bars new effects.
            outstanding = self.history.completed_steps[-1:]
        latest = (
            next(
                (
                    req
                    for row in reversed(ledger.invocations)
                    for req in reversed(row.header.requests)
                ),
                None,
            )
            if ledger
            else None
        )
        return replace(
            self.history,
            limits=self._limits(ledger, request=latest) if ledger else None,
            recovery=tuple(self._item(ledger=ledger, step=step) for step in outstanding),
            recovery_decisions=ledger.decisions if ledger else (),
        )
