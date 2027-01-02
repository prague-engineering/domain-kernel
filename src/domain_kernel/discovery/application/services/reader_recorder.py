"""Observe the SDK-owned invocation boundary and associate its voluntary report once."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal

from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.policies.logical_request_policy import LogicalRequestPolicy
from domain_kernel.discovery.application.policies.recovery_policy import RecoveryPolicy
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition
from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import StrategyInvocationId
from domain_kernel.discovery.domain.value_objects.invocation_record import InvocationRecord
from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.history_access import HistoryAccess
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.services.execution_writer import ExecutionWriter
    from domain_kernel.discovery.application.services.proposal_service import ProposalService
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.value_objects.pipeline_descriptor import PipelineDescriptor
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.discovery.domain.value_objects.recovery_receipt import RecoveryReceipt
    from domain_kernel.discovery.domain.value_objects.reported_usage import ReportedUsage


@dataclass(slots=True, kw_only=True)
class ReaderRecorder:
    """Own transient timing and the active stage for one fenced reader."""

    writer: ExecutionWriter
    access: HistoryAccess
    recovered_attempts: frozenset[str] | None = None
    started: float | None = None
    stage: RequestRecorder | None = None

    @property
    def entered(self) -> bool:
        """A missing entry is distinct from a reader that returned nothing."""
        rows = self.writer.ledger.invocations
        return bool(rows and rows[-1].key == self.writer.reader_key)

    async def compact(self, *, intent: ExtractionIntent) -> None:
        """Recover exactly the same ordered evidence issuance across worker takeover."""
        writer = self.writer
        issued = writer.extraction.issued
        if self.entered:
            record = writer.current
            if (
                record.header.boundary != "compact"
                or record.header.policy != writer.profile.identity
                or issued != record.issued
                or record.header.issuance
                != writer.key.fingerprint(
                    "issuance", RecordCodec.to_value(value=(record.header.id, issued))
                )
            ):
                raise AdmissionService.refusal()
            _ = DispatchPolicy.limits(writer.ledger)
            writer.extraction.issued = record.issued
            # Only attempts already present on entry belong to a prior execution.
            # Renewing either live lease rotates its token without restarting the reader.
            self.recovered_attempts = frozenset(
                request.attempts[-1].id for request in record.header.requests if request.attempts
            )
            return
        rows = writer.ledger.invocations
        identity = StrategyInvocationId(value=intent.id.value)
        self.started = monotonic()
        await writer.save(
            record=InvocationRecord(
                key=writer.extraction.invocation.idempotency_key,
                issued=issued,
                header=ReaderInvocation(
                    policy=writer.profile.identity,
                    input_bytes=writer.profile.input_bytes,
                    id=identity,
                    run_id=intent.run_id,
                    predecessor_id=rows[-1].header.id if rows else None,
                    strategy=writer.key.fingerprint(
                        "strategy",
                        (
                            "domain-kernel/schema-discovery",
                            writer.owner.run.schema_version,
                            writer.owner.run.workflow_profile,
                        ),
                    ),
                    descriptor=None,
                    boundary="compact",
                    declaration=None,
                    declaration_source="absent",
                    issuance=writer.key.fingerprint(
                        "issuance", RecordCodec.to_value(value=(identity, issued))
                    ),
                    started_at=datetime.now(UTC),
                ),
            )
        )

    def _custom_grant(
        self,
        *,
        invocation_id: StrategyInvocationId,
        strategy: str,
        public_descriptor: PipelineDescriptor | None,
    ) -> RecoveryReceipt | None:
        """Check both declarations, the exact new invocation and one independent decision."""
        ledger = self.writer.ledger
        for row in reversed(ledger.invocations):
            prior = row.header
            if prior.boundary != "custom" or prior.outcome == "returned":
                continue
            receipt = ledger.decision(previous=prior.id.value)
            if receipt and receipt.consumed:
                continue
            plan = RecoveryPolicy.custom_plan(
                run=self.writer.owner.run, reader=prior, ledger=ledger
            )
            if (
                prior.id != self.writer.current.header.id
                or not prior.declares_safe
                or prior.strategy != strategy
                or prior.descriptor != public_descriptor
                or prior.policy != self.writer.profile.identity
                or invocation_id.value != plan.planned_attempt_id
                or receipt is None
                or receipt.disposition
                not in (
                    RecoveryDisposition.ACCEPT_DUPLICATE_RISK,
                    RecoveryDisposition.VERIFIED_NO_EFFECT,
                )
                or replace(receipt.plan, version=plan.version) != plan
            ):
                raise AdmissionService.refusal()
            self.writer.guidance.require_processing(prior.id.value)
            return receipt
        return None

    async def custom(self, *, owner: ProposalService) -> None:
        """Observe the selected descriptor before granting control to independent code."""
        writer = self.writer
        await writer.check_entry(custom=True)
        scope = owner.scope
        manifest = scope.manifest
        descriptor = scope.descriptor
        if (
            manifest.run_id != writer.owner.run.snapshot.id
            or owner.reader.freeze().context
            != SubmissionService.context(
                run=writer.owner.run, descriptor=descriptor, approved=scope.context
            )
        ):
            raise AdmissionService.refusal()
        rows = writer.ledger.invocations
        strategy = writer.key.fingerprint("strategy", RecordCodec.to_value(value=descriptor))
        public_descriptor = (
            descriptor
            if AttemptPolicy.identifier(descriptor.name) is not None
            and AttemptPolicy.identifier(descriptor.version) is not None
            else None
        )
        grant = self._custom_grant(
            invocation_id=manifest.invocation_id,
            strategy=strategy,
            public_descriptor=public_descriptor,
        )
        if self.entered != (grant is not None):
            raise AdmissionService.refusal()
        started = monotonic()
        await writer.save(
            verified=grant,
            record=InvocationRecord(
                key=grant.plan.planned_attempt_id if grant else writer.reader_key,
                issued=(),
                header=ReaderInvocation(
                    policy=writer.profile.identity,
                    input_bytes=writer.profile.input_bytes,
                    id=manifest.invocation_id,
                    run_id=manifest.run_id,
                    predecessor_id=rows[-1].header.id if rows else None,
                    strategy=strategy,
                    descriptor=public_descriptor,
                    boundary="custom",
                    declaration=descriptor.reinvocation_safety,
                    declaration_source="absent"
                    if descriptor.reinvocation_safety is None
                    else "descriptor",
                    issuance=writer.key.fingerprint(
                        "issuance", RecordCodec.to_value(value=manifest)
                    ),
                    started_at=datetime.now(UTC),
                ),
            ),
        )
        self.started = started
        await writer.check_entry(custom=True)

    async def returned(self, *, submission: ProposalSubmission) -> None:
        """Bind one validated SDK return without copying its self-report to requests."""
        record = self.writer.current
        header = record.header
        manifest = submission.scope.manifest
        if (
            header.boundary != "custom"
            or header.strategy
            != self.writer.key.fingerprint(
                "strategy", RecordCodec.to_value(value=submission.scope.descriptor)
            )
            or header.id != submission.batch.invocation_id
            or header.id != manifest.invocation_id
            or header.id != submission.receipt.invocation_id
            or header.run_id != submission.receipt.context.run_id
            or header.issuance
            != self.writer.key.fingerprint("issuance", RecordCodec.to_value(value=manifest))
        ):
            raise IdempotencyConflictError
        commitment = self.writer.key.fingerprint(
            "return", RecordCodec.to_value(value=submission.receipt)
        )
        if record.result is not None:
            if record.result != commitment or header.self_report != submission.batch.reported:
                raise IdempotencyConflictError
            return
        await self.finish(outcome="returned", report=submission.batch.reported, result=commitment)

    async def finish(
        self,
        *,
        outcome: Literal["returned", "failed", "cancelled", "invalid"],
        report: ReportedUsage | None = None,
        result: str | None = None,
    ) -> None:
        """Leave monotonic duration unknown when the original interval was interrupted."""
        record = self.writer.current
        if record.result is not None:
            raise IdempotencyConflictError
        header = replace(
            record.header,
            outcome=outcome,
            ended_at=datetime.now(UTC),
            elapsed_seconds=None if self.started is None else monotonic() - self.started,
            self_report=report,
        )
        await self.writer.save(record=replace(record, header=header, result=result))

    async def stopped(self, *, error: BaseException) -> None:
        """End only the locally started interval. A refused takeover cannot end its predecessor."""
        if (
            self.started is not None
            and self.entered
            and self.writer.current.result is None
            and self.writer.current.header.outcome != "invalid"
        ):
            await self.finish(
                outcome="cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
            )

    def start_stage(self, *, request: ModelRequest) -> RequestRecorder:
        """Bind a fresh call recorder to this invocation, not the gateway singleton."""
        state = self.writer.owner.run.snapshot
        self.stage = RequestRecorder(
            writer=self.writer,
            profile=self.access.profile(stage=request.provider_stage),
            stage_pass=LogicalRequestPolicy.stage_pass(request),
            recovered_attempts=self.recovered_attempts,
            fresh=state.experiment_from_id is not None
            or self.writer.current.header.predecessor_id is not None,
        )
        return self.stage

    async def validated(self, *, valid: bool) -> None:
        """Finish the latest call after the stage contract has been checked."""
        if self.stage is not None:
            if not valid and (captures := self.stage.rejected_captures()):
                await self.writer.check_entry()
                await self.access.discard_rejected(key=self.writer.key, captures=captures)
            await self.stage.validated(valid=valid)
