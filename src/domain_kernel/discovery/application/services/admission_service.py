"""Keep coordinated submission, exact recovery and eligibility on the owning transaction."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.discovery_intent import DiscoveryIntent
from domain_kernel.discovery.application.dispatch_evidence import DispatchEvidence
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.policies.coordinated_batch_policy import (
    CoordinatedBatchPolicy,
)
from domain_kernel.discovery.application.policies.recovery_policy import RecoveryPolicy
from domain_kernel.discovery.application.protocols.discovery_transaction import DiscoveryTransaction
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.discovery.application.state.execution_clock import ExecutionClock
from domain_kernel.discovery.domain.enums.run_status import RunStatus
from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import StrategyInvocationId
from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame
from domain_kernel.discovery.domain.value_objects.proposal_admission import ProposalAdmission
from domain_kernel.discovery.domain.value_objects.sealed_draft import SealedDraft
from domain_kernel.modeling.application.dependencies import DependencyTransaction
from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.reference_packs.application.selection_ports import PackSelectionTransaction
from domain_kernel.review.application.ports import ReviewTransaction
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.protocols.lease_inspection import LeaseInspection
from domain_kernel.shared.domain.value_objects.attribution_selector import digest
from domain_kernel.shared.domain.value_objects.pinned_definition_reference import (
    PinnedDefinitionReference,
)
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.sources.application.ports import ParsedSourceRepository, SourceTransaction

if TYPE_CHECKING:
    from domain_kernel.discovery.application.state.leased_extraction import _LeasedExtraction
    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
    from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.issued_evidence import IssuedEvidence
    from domain_kernel.discovery.domain.value_objects.proposal_identity import ProposalIdentity
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.shared.application.idempotency.clock import Clock
    from domain_kernel.shared.application.protocols.transaction import Transaction


class AdmissionService:
    """Bind the SDK's exact fenced discovery result before it can create pending cases."""

    @staticmethod
    def refusal() -> StaleStateError:
        """Keep legacy reads available and require fresh authorized work for new cases."""
        return StaleStateError(
            message="Missing or stale coordinated admission. Start authorized discovery."
        )

    @staticmethod
    def lease_clock(*, transaction: Transaction) -> Clock:
        """Keep only the operation time source outside the transaction."""
        inspector = transaction.operations
        if not isinstance(inspector, LeaseInspection):
            raise AdmissionService.refusal()
        return inspector.lease_clock

    @staticmethod
    def require_unexpired(
        *, clock: Clock, owner: _Worker, leased: _LeasedExtraction | None = None
    ) -> None:
        """Close the interval between the locked checks and the last host callback."""
        now = clock()
        if now >= owner.lease.expires_at or (leased is not None and now >= leased.lease.expires_at):
            raise AdmissionService.refusal()

    @staticmethod
    async def fence(*, transaction: Transaction, owner: _Worker) -> None:
        """Check the current owner again at the last provisional write."""
        inspector = transaction.operations
        if not isinstance(inspector, LeaseInspection) or not await inspector.is_current(
            invocation=owner.invocation, lease=owner.lease, lock=True
        ):
            raise AdmissionService.refusal()

    @staticmethod
    async def current(*, transaction: Transaction, owner: _Worker) -> DiscoveryTransaction:
        """Order grant and checkpoint changes on the exact owning run."""
        state = owner.run.snapshot
        if not isinstance(transaction, DiscoveryTransaction):
            raise AdmissionService.refusal()
        await transaction.discovery_runs.guard(
            scope=state.scope, run_id=state.id, version=state.version
        )
        stored = await transaction.discovery_runs.get(scope=state.scope, run_id=state.id)
        if (
            stored != owner.run
            or owner.invocation.operation != "advance_discovery"
            or owner.invocation.idempotency_key != state.id.value
            or owner.invocation.project_id != state.scope.project_id
            or owner.invocation.model_id != state.scope.model_id
            or owner.invocation.actor != owner.run.actor
        ):
            raise AdmissionService.refusal()
        await AdmissionService.fence(transaction=transaction, owner=owner)
        return transaction

    @staticmethod
    async def check_repair(
        *, transaction: Transaction, owner: _Worker | None, prior: DiscoveryDraft | None
    ) -> None:
        """Check the exact predecessor under the run fence before claiming repair work."""
        if prior is None:
            return
        if owner is None or prior.id != owner.run.snapshot.discovery_id:
            raise AdmissionService.refusal()
        _ = await AdmissionService.current(transaction=transaction, owner=owner)
        _ = AdmissionService.proof(run=owner.run, draft=prior)

    @staticmethod
    async def pins(
        *, transaction: Transaction, draft: DiscoveryDraft, frame: AdmissionFrame
    ) -> None:
        """Recheck the inspected context and exact selected dependencies inside the writer."""
        if not isinstance(transaction, ReviewTransaction) or not isinstance(
            transaction, PackSelectionTransaction
        ):
            raise AdmissionService.refusal()
        pack = await transaction.packs.get(scope=draft.scope)
        if (pack.pin if pack else None) != draft.context.reference_pack:
            raise StaleStateError(
                message="The admission reference pack changed. Inspect a fresh run."
            )
        dependencies = (
            await transaction.dependencies.selected(scope=draft.scope)
            if isinstance(transaction, DependencyTransaction)
            else ()
        )
        if tuple(draft.context.dependencies) != dependencies:
            raise StaleStateError(
                message="The admission pins changed. Reinspect the current dependencies."
            )
        active = {item.id: item for item in await transaction.definitions.active(scope=draft.scope)}
        if any(active.get(item.id) != item for item in draft.context.approved_definitions):
            raise StaleStateError(
                message="The admission context changed. Reinspect current definitions."
            )

        await AdmissionService._evidence(transaction=transaction, draft=draft, frame=frame)
        submission = frame.submission
        if submission is None:
            return
        external = (
            await transaction.dependencies.definitions(scope=draft.scope)
            if isinstance(transaction, DependencyTransaction)
            else {}
        )
        for item in submission.scope.context.definitions:
            ref = item.reference
            selected = (
                external.get(ref)
                if isinstance(ref, PinnedDefinitionReference)
                else active.get(ref)
                if isinstance(ref, DefinitionId)
                else None
            )
            if (
                selected is None
                or selected.revision != item.revision
                or CoordinatedBatchPolicy.content(selected) != item.content
            ):
                raise StaleStateError(message="Restore the inspected context definition and pin.")

    @staticmethod
    async def _evidence(
        *, transaction: Transaction, draft: DiscoveryDraft, frame: AdmissionFrame
    ) -> None:
        """Check committed citations before relying on any issued witness."""
        if not isinstance(transaction, SourceTransaction) or not isinstance(
            transaction.sources, ParsedSourceRepository
        ):
            raise AdmissionService.refusal()
        submission = frame.submission
        evidence = (
            submission.evidence
            if submission
            else tuple(dict.fromkeys(c for p in draft.proposals for c in p.evidence))
        )
        for citation in evidence:
            stored = await transaction.sources.evidence(
                project_id=draft.scope.project_id, identity=citation.id
            )
            if stored != citation:
                raise StaleStateError(message="Recover the exact captured admission evidence.")

    @staticmethod
    def reader_key(*, run: DiscoveryRun, key: str) -> str:
        """Follow only consumed reader decisions from the exact consolidation key."""
        ledger = run.ledger
        if ledger is None or not ledger.decisions:
            return key
        for index, row in enumerate(ledger.invocations):
            if row.key != key or row.header.boundary != "custom":
                continue
            choice = ledger.decision(previous=row.header.id.value)
            if choice is None or not choice.consumed:
                break
            key = choice.plan.planned_attempt_id
            if index + 1 >= len(ledger.invocations):
                raise AdmissionService.refusal()
            successor = ledger.invocations[index + 1]
            if successor.key != key or successor.header.id.value != key:
                raise AdmissionService.refusal()
        return key

    @staticmethod
    def _invocation(
        *,
        run: DiscoveryRun,
        key: str,
        draft: DiscoveryDraft,
        submission: ProposalSubmission | None,
        issued: tuple[IssuedEvidence, ...],
    ) -> StrategyInvocationId:
        """Recover the issuance owner even if the resumed extraction has a new draft ID."""
        if run.ledger is not None:
            key = AdmissionService.reader_key(run=run, key=key)
            for record in run.ledger.invocations:
                if record.key != key:
                    continue
                header = record.header
                if header.outcome != "returned":
                    raise AdmissionService.refusal()
                if submission is None:
                    if header.boundary != "compact" or issued != record.issued:
                        raise AdmissionService.refusal()
                elif (
                    header.boundary != "custom"
                    or header.id != submission.receipt.invocation_id
                    or header.id != submission.batch.invocation_id
                    or (
                        header.descriptor is not None
                        and header.descriptor != submission.scope.descriptor
                    )
                    or header.self_report != submission.batch.reported
                    or record.result is None
                ):
                    raise AdmissionService.refusal()
                return header.id
            raise AdmissionService.refusal()
        return (
            submission.receipt.invocation_id
            if submission
            else StrategyInvocationId(value=draft.id.value)
        )

    @staticmethod
    def _frame(
        *,
        run: DiscoveryRun,
        draft: DiscoveryDraft,
        leased: _LeasedExtraction,
        prior: DiscoveryDraft | None,
    ) -> AdmissionFrame:
        """Pin original invocation, ordered issuance and all transport facts actually available."""
        return AdmissionFrame(
            run_id=run.snapshot.id,
            invocation_id=AdmissionService._invocation(
                run=run,
                draft=draft,
                key=leased.invocation.idempotency_key,
                submission=leased.submission,
                issued=leased.issued,
            ),
            submission=leased.submission,
            draft_id=draft.id,
            prior=prior.id if prior else None,
            key=leased.invocation.idempotency_key,
            intent=leased.invocation.request_hash,
            policy=digest(
                (
                    run.workflow_profile,
                    run.schema_version,
                    run.snapshot.context,
                    run.snapshot.prompt,
                )
            ),
            issued=leased.issued,
            receipt=digest((draft.provenance, draft.schema_review_receipt)),
            result=digest(draft),
        )

    @staticmethod
    def _verify(*, run: DiscoveryRun, draft: DiscoveryDraft, frame: AdmissionFrame) -> None:
        """Reconstruct the extraction request from the ordered contributing source checkpoints."""
        state = run.snapshot
        sources = tuple(task for task in run.tasks if task.source in draft.source_revisions)
        inputs = tuple(task.draft_id for task in sources if task.draft_id is not None)
        key = DiscoveryIntent.consolidation_key(
            schema_version=run.schema_version, run_id=state.id, sources=inputs, prior=frame.prior
        )
        intent = DiscoveryIntent.extraction(
            revisions=tuple(draft.source_revisions),
            prompt=state.prompt,
            schema_version=run.schema_version,
            sources=inputs,
        )
        expected = Invocation.resolve(
            project_id=state.scope.project_id,
            model_id=state.scope.model_id,
            operation="extract_proposals",
            actor=run.actor,
            key=frame.key,
            intent=intent,
        )
        if (
            draft.scope != state.scope
            or draft.run_id != state.id
            or frame.run_id != state.id
            or frame.draft_id != draft.id
            or frame.invocation_id
            != AdmissionService._invocation(
                run=run,
                draft=draft,
                key=frame.key,
                submission=frame.submission,
                issued=frame.issued,
            )
            or frame.key != key
            or frame.intent != expected.request_hash
            or (
                frame.prior is not None
                and not any(
                    item.frame.draft_id == frame.prior and item.frame.draft_id != draft.id
                    for item in run.admissions
                )
            )
            or frame.result != digest(replace(draft, proposals=()) if frame.submission else draft)
            or frame.receipt != digest((draft.provenance, draft.schema_review_receipt))
            or frame.policy
            != digest((run.workflow_profile, run.schema_version, state.context, state.prompt))
            or draft.prompt != state.prompt
            or draft.context != state.context
            or tuple(task.source for task in sources) != tuple(draft.source_revisions)
            or len(inputs) != len(sources)
            or draft.id in inputs
        ):
            raise AdmissionService.refusal()

    @staticmethod
    async def seal(
        *,
        transaction: Transaction,
        owner: _Worker,
        draft: DiscoveryDraft,
        leased: _LeasedExtraction,
        prior: DiscoveryDraft | None,
    ) -> DiscoveryRun:
        """Save the validated nonauthoritative response for interruption recovery."""
        tx = await AdmissionService.current(transaction=transaction, owner=owner)
        run = owner.run
        frame = AdmissionService._frame(run=run, draft=draft, leased=leased, prior=prior)
        AdmissionService._verify(run=run, draft=draft, frame=frame)
        if (
            tuple(t.source for t in run.tasks if t.draft_id is not None)
            != tuple(draft.source_revisions)
            or (
                prior is not None
                and (prior.id != run.snapshot.discovery_id or prior.run_id != draft.run_id)
            )
            or not isinstance(tx.operations, LeaseInspection)
            or not await tx.operations.is_current(
                invocation=leased.invocation, lease=leased.lease, lock=True
            )
        ):
            raise AdmissionService.refusal()
        if run.sealed is not None or any(a.frame.key == frame.key for a in run.admissions):
            raise AdmissionService.refusal()
        sealed = SealedDraft(draft=draft, frame=frame, binding=digest(frame))
        updated = replace(
            run.advance(status=run.snapshot.status),
            sealed=sealed,
            execution=(*run.execution, ExecutionAuthority.initial(frame=frame)),
        )
        updated = owner.clock.checkpoint(updated)
        await tx.discovery_runs.save(run=updated, expected_version=run.snapshot.version)
        await AdmissionService.fence(transaction=transaction, owner=owner)
        return updated

    @staticmethod
    def recover(*, run: DiscoveryRun, invocation: Invocation) -> DiscoveryDraft | None:
        """Resume only an exact sealed attempt without issuing new witnesses."""
        sealed = run.sealed
        known = {item.frame.invocation_id for item in run.admissions}
        if sealed is not None:
            known.add(sealed.frame.invocation_id)
        if known != {item.invocation_id for item in run.execution}:
            raise ExecutionAuthority.uncertain()
        if sealed is None:
            return None
        ExecutionAuthority.require(run=run, frame=sealed.frame)
        if sealed.frame.prior is not None:
            # A repair has its own grant. Its predecessor can be stopped independently
            # while the repair is sealed, including across a lease takeover.
            if sealed.frame.prior != run.snapshot.discovery_id:
                raise AdmissionService.refusal()
            _ = AdmissionService._authorized(run=run, draft_id=sealed.frame.prior)
        if (
            sealed.binding != digest(sealed.frame)
            or invocation.request_hash != sealed.frame.intent
            or invocation.idempotency_key != sealed.frame.key
        ):
            raise AdmissionService.refusal()
        AdmissionService._verify(run=run, draft=sealed.draft, frame=sealed.frame)
        return sealed.draft

    @staticmethod
    def _record(
        *,
        run: DiscoveryRun,
        draft: DiscoveryDraft,
        frame: AdmissionFrame,
        identity: ProposalIdentity | None = None,
    ) -> tuple[ProposalAdmission, DiscoveryDraft]:
        """Compute the durable map, checked support and payload commitments as a unit."""
        if frame.submission is None:
            bound = CoordinatedBatchPolicy.bind(draft=draft, frame=frame)
        else:
            bound, draft = SubmissionService.bind(
                run=run, draft=draft, submission=frame.submission, identity=identity
            )
        batch = digest(bound.batch)
        return ProposalAdmission(
            frame=frame,
            identity=bound.identity,
            batch_digest=batch,
            support=bound.support,
            unsupported=bound.unsupported,
            binding=digest((frame, batch, bound.identity, bound.support, bound.unsupported, draft)),
        ), draft

    @staticmethod
    async def require_clearance(
        *, tx: DiscoveryTransaction, run: DiscoveryRun, custom: bool
    ) -> None:
        """Check the current execution grant and restored copy under the same run guard."""
        ExecutionAuthority.require_current(run)
        hold = await tx.discovery_runs.restoration()
        if hold is not None and not RecoveryPolicy.cleared(run=run, hold=hold, custom=custom):
            raise DispatchDeniedError(
                message="Resolve the restored workspace hold for this exact run and authority."
            )

    @staticmethod
    async def admit(
        *, transaction: Transaction, owner: _Worker, draft: DiscoveryDraft, invocation: Invocation
    ) -> tuple[DiscoveryRun, DiscoveryDraft]:
        """Join the extraction completion transaction with the exact owning run fence."""
        tx = await AdmissionService.current(transaction=transaction, owner=owner)
        run = owner.run
        owner.clock.require_run(run)
        if run.sealed is None or AdmissionService.recover(run=run, invocation=invocation) != draft:
            raise AdmissionService.refusal()
        await AdmissionService.pins(transaction=tx, draft=draft, frame=run.sealed.frame)
        await AdmissionService.require_clearance(
            tx=tx, run=run, custom=run.sealed.frame.submission is not None
        )
        admission, draft = AdmissionService._record(run=run, draft=draft, frame=run.sealed.frame)
        updated = replace(
            run.advance(status=run.snapshot.status),
            sealed=None,
            admissions=(*run.admissions, admission),
        )
        updated = owner.clock.checkpoint(updated)
        await tx.discovery_runs.save(run=updated, expected_version=run.snapshot.version)
        return updated, draft

    @staticmethod
    async def require(
        *, transaction: Transaction, draft: DiscoveryDraft
    ) -> tuple[ProposalAdmission, DiscoveryRun]:
        """Check eligibility before claim replay, existing alignment lookup or new effects."""
        if not isinstance(transaction, DiscoveryTransaction):
            raise AdmissionService.refusal()
        try:
            run = await transaction.discovery_runs.get(scope=draft.scope, run_id=draft.run_id)
        except StaleStateError:
            raise AdmissionService.refusal() from None
        await transaction.discovery_runs.guard(
            scope=draft.scope, run_id=draft.run_id, version=run.snapshot.version
        )
        admission = AdmissionService.proof(run=run, draft=draft)
        await AdmissionService.pins(transaction=transaction, draft=draft, frame=admission.frame)
        if (admission, draft) != AdmissionService._record(
            run=run, draft=draft, frame=admission.frame, identity=admission.identity
        ):
            raise AdmissionService.refusal()
        await AdmissionService.require_clearance(
            tx=transaction, run=run, custom=admission.frame.submission is not None
        )
        if run.snapshot.status is RunStatus.CANCELLED:
            raise DispatchDeniedError(message="Obtain explicit continuation after cancellation.")
        await DispatchEvidence.require_complete(transaction=transaction, run=run)
        ExecutionClock().require_run(run)
        return admission, run

    @staticmethod
    def _authorized(*, run: DiscoveryRun, draft_id: DiscoveryDraftId) -> ProposalAdmission:
        """Resolve the current execution decision for exactly one admitted draft."""
        matches = [a for a in run.admissions if a.frame.draft_id == draft_id]
        if len(matches) != 1:
            raise AdmissionService.refusal()
        admission = matches[0]
        ExecutionAuthority.require(run=run, frame=admission.frame)
        return admission

    @staticmethod
    def proof(*, run: DiscoveryRun, draft: DiscoveryDraft) -> ProposalAdmission:
        """Check the immutable admission independently of subsequent approved revisions."""
        admission = AdmissionService._authorized(run=run, draft_id=draft.id)
        AdmissionService._verify(run=run, draft=draft, frame=admission.frame)
        if admission.binding != digest(
            (
                admission.frame,
                admission.batch_digest,
                admission.identity,
                admission.support,
                admission.unsupported,
                draft,
            )
        ):
            raise AdmissionService.refusal()
        return admission
