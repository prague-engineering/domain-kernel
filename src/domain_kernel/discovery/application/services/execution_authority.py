"""Order withdrawal against grant use on the same guarded run across clients."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from domain_kernel.discovery.application.state.execution_clock import ExecutionClock
from domain_kernel.discovery.domain.value_objects.execution_decision import ExecutionDecision
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.protocols.lease_inspection import LeaseInspection
from domain_kernel.shared.domain.value_objects.attribution_selector import digest
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.discovery_transaction import (
        DiscoveryTransaction,
    )
    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame


class ExecutionAuthority:
    """The host owns grant changes. Only the current run owner can confirm a stop."""

    @staticmethod
    def advancement(run: DiscoveryRun) -> Invocation:
        """Share the exact run lease identity across advancement and recovery decisions."""
        state = run.snapshot
        return Invocation.resolve(
            project_id=state.scope.project_id,
            model_id=state.scope.model_id,
            operation="advance_discovery",
            key=state.id.value,
            actor=run.actor,
            intent=state.id.value,
        )

    @staticmethod
    def initial(*, frame: AdmissionFrame) -> ExecutionDecision:
        """Attach the original host order to the sealed inputs, independent of the lease."""
        return ExecutionDecision(
            invocation_id=frame.invocation_id,
            binding=digest(frame),
            identity=uuid4().hex,
            state="granted",
        )

    @staticmethod
    def uncertain() -> StaleStateError:
        """Describe the safe next step for missing or unconfirmed history."""
        return StaleStateError(
            message="Admission stop unconfirmed. Verify the host decision and recorded stop."
        )

    @staticmethod
    def inspect(*, run: DiscoveryRun, frame: AdmissionFrame) -> ExecutionDecision:
        """Require one intact history for the selected run, issuance, result and policy."""
        if frame.run_id != run.snapshot.id or not (
            (run.sealed is not None and run.sealed.frame == frame)
            or any(item.frame == frame for item in run.admissions)
        ):
            raise ExecutionAuthority.uncertain()
        binding = digest(frame)
        prior = None
        seen: set[str] = set()
        for item in run.execution:
            if item.invocation_id != frame.invocation_id:
                continue
            if (
                item.binding != binding
                or not item.identity
                or item.identity in seen
                or item.previous != (prior.identity if prior else None)
                or (prior.state if prior else None, item.state)
                not in (
                    (None, "granted"),
                    ("granted", "withdrawn"),
                    ("continued", "withdrawn"),
                    ("withdrawn", "stopped"),
                    ("stopped", "continued"),
                )
            ):
                raise ExecutionAuthority.uncertain()
            seen.add(item.identity)
            prior = item
        if prior is None:
            raise ExecutionAuthority.uncertain()
        return prior

    @staticmethod
    def require(*, run: DiscoveryRun, frame: AdmissionFrame) -> None:
        """Reject a withdrawn order across takeover even when the response is available."""
        decision = ExecutionAuthority.inspect(run=run, frame=frame)
        ExecutionAuthority._require_active(decision)

    @staticmethod
    def _require_active(decision: ExecutionDecision) -> None:
        """Reject unconfirmed withdrawal and confirmed stop independently."""
        if decision.state == "withdrawn":
            raise ExecutionAuthority.uncertain()
        if decision.state == "stopped":
            raise StaleStateError(
                message="Admission stopped. Obtain current continuation authorization."
            )

    @staticmethod
    def current(run: DiscoveryRun) -> tuple[ExecutionDecision, ...]:
        """Resolve the current host decision for each exact admitted or sealed frame."""
        frames = [record.frame for record in run.admissions]
        if run.sealed is not None:
            frames.append(run.sealed.frame)
        if {frame.invocation_id for frame in frames} != {
            entry.invocation_id for entry in run.execution
        }:
            raise ExecutionAuthority.uncertain()
        return tuple(ExecutionAuthority.inspect(run=run, frame=frame) for frame in frames)

    @staticmethod
    def require_current(run: DiscoveryRun) -> None:
        """Check every outstanding host grant, including a withdrawal during a later stage."""
        for decision in ExecutionAuthority.current(run):
            ExecutionAuthority._require_active(decision)

    @staticmethod
    async def _append(
        *,
        transaction: DiscoveryTransaction,
        run: DiscoveryRun,
        frame: AdmissionFrame,
        decision: ExecutionDecision,
    ) -> DiscoveryRun:
        """Advance only the current head while retaining all existing effects and outcomes."""
        state = run.snapshot
        await transaction.discovery_runs.guard(
            scope=state.scope, run_id=state.id, version=state.version
        )
        if await transaction.discovery_runs.get(scope=state.scope, run_id=state.id) != run:
            raise ExecutionAuthority.uncertain()
        updated = replace(
            run,
            snapshot=replace(state, version=state.version + 1),
            execution=(*run.execution, decision),
        )
        updated = ExecutionClock().checkpoint(updated)
        _ = ExecutionAuthority.inspect(run=updated, frame=frame)
        await transaction.discovery_runs.save(run=updated, expected_version=state.version)
        return updated

    @staticmethod
    async def withdraw(
        *,
        transaction: DiscoveryTransaction,
        run: DiscoveryRun,
        frame: AdmissionFrame,
        grant: ExecutionDecision,
    ) -> DiscoveryRun:
        """Withdraw a current host grant before asking the worker to stop."""
        if grant != ExecutionAuthority.inspect(run=run, frame=frame) or grant.state not in (
            "granted",
            "continued",
        ):
            raise ExecutionAuthority.uncertain()
        return await ExecutionAuthority._append(
            transaction=transaction,
            run=run,
            frame=frame,
            decision=replace(
                grant, state="withdrawn", previous=grant.identity, identity=uuid4().hex
            ),
        )

    @staticmethod
    async def confirm(
        *, transaction: DiscoveryTransaction, owner: _Worker, frame: AdmissionFrame
    ) -> DiscoveryRun:
        """Recover a committed stop or finish a withdrawal only under the current fence."""
        state = owner.run.snapshot
        run = await transaction.discovery_runs.get(scope=state.scope, run_id=state.id)
        decision = ExecutionAuthority.inspect(run=run, frame=frame)
        if decision.state == "stopped":
            return run
        operation = owner.invocation
        inspector = transaction.operations
        if (
            decision.state != "withdrawn"
            or owner.run != run
            or operation.operation != "advance_discovery"
            or operation.idempotency_key != state.id.value
            or operation.project_id != state.scope.project_id
            or operation.model_id != state.scope.model_id
            or operation.actor != run.actor
            or not isinstance(inspector, LeaseInspection)
            or not await inspector.is_current(invocation=operation, lease=owner.lease)
        ):
            raise ExecutionAuthority.uncertain()
        updated = await ExecutionAuthority._append(
            transaction=transaction,
            run=run,
            frame=frame,
            decision=replace(
                decision, state="stopped", previous=decision.identity, identity=uuid4().hex
            ),
        )
        await transaction.operations.release(invocation=operation, lease=owner.lease)
        return updated

    @staticmethod
    async def continue_work(
        *,
        transaction: DiscoveryTransaction,
        run: DiscoveryRun,
        frame: AdmissionFrame,
        stop: ExecutionDecision,
        authorization: str,
    ) -> DiscoveryRun:
        """Record distinct host permission to revalidate this exact result."""
        if (
            stop.state != "stopped"
            or stop != ExecutionAuthority.inspect(run=run, frame=frame)
            or not authorization.strip()
            or any(item.identity == authorization for item in run.execution)
        ):
            raise ExecutionAuthority.uncertain()
        return await ExecutionAuthority._append(
            transaction=transaction,
            run=run,
            frame=frame,
            decision=replace(
                stop, state="continued", previous=stop.identity, identity=authorization
            ),
        )
