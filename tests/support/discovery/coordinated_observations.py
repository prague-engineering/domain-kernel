"""Exercise controlled structured observations through an actual coordinated run."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from domain_kernel.discovery.application.services.extract_proposals_service import (
    ExtractProposalsService,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel import DiscoveryDraft, Model, SourceRevision
    from domain_kernel.discovery.application.commands.extract_captured_proposals_command import (
        ExtractCapturedProposalsCommand,
    )
    from domain_kernel.discovery.application.requests.extraction_request import ExtractionRequest
    from domain_kernel.discovery.application.requests.inference_input import InferenceInput
    from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission


async def coordinated_observations(
    *,
    model: Model,
    source_revisions: Sequence[SourceRevision],
    idempotency_key: str | None = None,
    interrupt_after_admission: bool = False,
) -> DiscoveryDraft:
    """Supply the structured fixture contract only at consolidation, before validation.

    Existing structured fixtures use a different provider response format from v23.
    Keep the real run, input capture, dispatch controls, binder, leases, storage,
    alignment and recovery. No previously extracted draft enters this adapter.
    """
    schema = ExtractProposalsService.discover_schema
    extract = ExtractProposalsService.extract_captured
    results: list[DiscoveryDraft] = []

    class LostConfirmationError(Exception):
        """Interrupt just after the coordinated admission has committed."""

    async def observations(
        self: ExtractProposalsService,
        *,
        request: ExtractionRequest,
        intent: ExtractionIntent,
        inputs: tuple[InferenceInput, ...],
        recorder: ReaderRecorder | None,
    ) -> DiscoveryDraft | ProposalSubmission:
        if request.schema_sources is None:
            return await schema(self, request=request, intent=intent, inputs=inputs)
        assert recorder is not None
        await recorder.compact(intent=intent)
        return await self.capture_observations(
            request=request,
            intent=intent,
            inputs=inputs,
            corpus=tuple(c for item in inputs for c in item.evidence),
        )

    async def observe(
        self: ExtractProposalsService, *, command: ExtractCapturedProposalsCommand
    ) -> DiscoveryDraft:
        result = await extract(self, command=command)
        if command.owner is not None:
            results.append(result)
            if interrupt_after_admission:
                raise LostConfirmationError
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ExtractProposalsService, "discover_schema", observations)
        patch.setattr(ExtractProposalsService, "extract_captured", observe)
        try:
            run = await model.discover(sources=source_revisions, idempotency_key=idempotency_key)
        except LostConfirmationError:
            return results[-1]
    assert run.discovery_id is not None, run.failures
    assert run.reconciliation_id is not None, run.failures
    return next(draft for draft in results if draft.id == run.discovery_id)
