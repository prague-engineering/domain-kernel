"""Compose a host reader with the registered discovery run and its live fence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel.discovery.api.proposal_invocation import ProposalInvocation
from domain_kernel.discovery.application.policies.coordinated_batch_policy import (
    CoordinatedBatchPolicy,
)
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.application.services.proposal_service import ProposalService
from domain_kernel.discovery.application.services.read_evidence_service import ReadEvidenceService
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy
from domain_kernel.discovery.domain.value_objects.context_definition import ContextDefinition
from domain_kernel.discovery.domain.value_objects.discovery_context import DiscoveryContext
from domain_kernel.discovery.domain.value_objects.evidence_read_limits import EvidenceReadLimits
from domain_kernel.discovery.domain.value_objects.proposal_limits import ProposalLimits
from domain_kernel.discovery.domain.value_objects.proposal_scope import ProposalScope

if TYPE_CHECKING:
    from domain_kernel.discovery.api.discovery_pipeline import DiscoveryPipeline
    from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
    from domain_kernel.discovery.application.settings.extraction_settings import ExtractionSettings
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.sources.application.service import Sources


@dataclass(frozen=True, slots=True, kw_only=True)
class CoordinatedReader:
    """Supply only SDK-issued evidence and the approved interpretation snapshot."""

    pipeline: DiscoveryPipeline
    sources: Sources

    async def execute(
        self, *, recorder: ReaderRecorder, settings: ExtractionSettings
    ) -> ProposalSubmission:
        """Keep reader access inside one authorized consolidation."""
        worker = recorder.writer.owner
        run = worker.run
        lease = worker.evidence_lease
        descriptor = settings.descriptor
        if descriptor is None or lease is None or settings.gateway is not None:
            raise AdmissionService.refusal()
        context = run.snapshot.context
        options = run.snapshot.prompt.schema_options
        approved = DiscoveryContext(
            definitions=tuple(
                ContextDefinition(
                    reference=item.id,
                    revision=item.revision,
                    content=CoordinatedBatchPolicy.content(item),
                )
                for item in context.approved_definitions
            ),
            reference_pack=context.reference_pack,
        )
        limits = ProposalLimits(
            max_proposals=settings.max_proposals, max_bytes=settings.max_output_bytes
        )
        # Inherit the stage already opened before input preparation. The evidence
        # protocol still requires a finite lifetime when all clocks are disabled.
        timeout, _ = DispatchPolicy.timeout(
            ledger=worker.clock.observe(recorder.writer.ledger),
            stage=f"{recorder.writer.extraction.invocation.idempotency_key}/",
        )
        async with ReadEvidenceService.open_evidence(
            lease=lease,
            sources=self.sources,
            selections=run,
            limits=EvidenceReadLimits(
                max_page_bytes=settings.max_input_bytes,
                max_total_bytes=settings.max_input_bytes,
                max_page_reads=limits.max_collection,
                max_distinct_captures=len(run.tasks),
                max_issued_witnesses=limits.max_collection,
                max_elapsed_seconds=timeout
                or SchemaDiscoveryPolicy.DISCOVERY_STAGE_TIMEOUT_SECONDS,
                max_concurrent_reads=1,
            ),
            context=SubmissionService.context(run=run, descriptor=descriptor, approved=approved),
        ) as service:
            scope = ProposalScope(
                manifest=service.manifest,
                purpose=context.model_description,
                questions=options.competency_questions if options else (),
                descriptor=descriptor,
                context=approved,
                limits=limits,
            )
            return await ProposalInvocation.execute(
                owner=ProposalService(scope=scope, reader=service),
                pipeline=self.pipeline,
                recorder=recorder,
            )
