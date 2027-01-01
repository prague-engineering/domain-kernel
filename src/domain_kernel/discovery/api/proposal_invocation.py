"""Project just the approved immutable request and bounded read handle."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from domain_kernel.discovery.api.discovery_input import DiscoveryInput
from domain_kernel.discovery.api.evidence_reader import EvidenceReader
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.policies.proposal_context_policy import (
    ProposalContextPolicy,
)
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from domain_kernel.discovery.api.discovery_pipeline import DiscoveryPipeline
    from domain_kernel.discovery.application.services.proposal_service import ProposalService
    from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission


class ProposalInvocation:
    """SDK-owned request factory, deliberately absent from the public root."""

    @staticmethod
    async def execute(
        *, owner: ProposalService, pipeline: DiscoveryPipeline, recorder: ReaderRecorder
    ) -> ProposalSubmission:
        """Observe only one authorized strategy entry and its verified, detached return."""
        ProposalInvocation._require_descriptor(owner=owner, pipeline=pipeline)
        await recorder.custom(owner=owner)
        writer = recorder.writer
        ProposalInvocation._require_descriptor(owner=owner, pipeline=pipeline)
        try:
            request = ProposalInvocation.request(owner=owner)
        except Exception:  # noqa: BLE001 - Projection failures can contain private inputs.
            raise InferenceError(
                message="Inspect the independent reader before proceeding."
            ) from None
        await writer.check_entry(custom=True)
        ProposalInvocation._require_descriptor(owner=owner, pipeline=pipeline)
        writer.guidance.require_processing(writer.owner.run.snapshot.id.value)
        ProposalInvocation._require_descriptor(owner=owner, pipeline=pipeline)
        writer.require_unexpired()
        _ = DispatchPolicy.timeout(
            ledger=writer.owner.clock.observe(writer.ledger),
            stage=f"{writer.extraction.invocation.idempotency_key}/",
        )
        if asyncio.get_running_loop().time() >= owner.reader.deadline:
            raise DispatchDeniedError(message="The discovery reader deadline expired.")
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            await asyncio.sleep(0)
            raise asyncio.CancelledError
        try:
            batch = await pipeline.discover(request=request)
        except Exception:  # noqa: BLE001 - Third-party failures can contain private inputs.
            raise InferenceError(
                message="Inspect the independent reader before proceeding."
            ) from None
        try:
            _ = await owner.capture(batch=batch)
        except Exception:
            await recorder.finish(outcome="invalid")
            raise
        submission = SubmissionService.sealed(owner=owner)
        await recorder.returned(submission=submission)
        return submission

    @staticmethod
    def _require_descriptor(*, owner: ProposalService, pipeline: DiscoveryPipeline) -> None:
        """Translate an unavailable host descriptor before the reader takes control."""
        try:
            current = pipeline.descriptor
        except (OSError, ValueError, TypeError):
            raise DispatchDeniedError(message="Restore the discovery reader descriptor.") from None
        if owner.scope.descriptor != current:
            raise StaleStateError(message="Select the authorized discovery strategy.")

    @staticmethod
    def request(*, owner: ProposalService) -> DiscoveryInput:
        """Issue no persistence, review or publication capability."""
        scope = owner.scope
        return DiscoveryInput(
            purpose=scope.purpose,
            questions=scope.questions,
            manifest=scope.manifest,
            context=ProposalContextPolicy.project(scope=scope),
            limits=scope.limits,
            descriptor=scope.descriptor,
            reader=EvidenceReader(service=owner.reader),
            deadline=owner.reader.deadline,
        )
