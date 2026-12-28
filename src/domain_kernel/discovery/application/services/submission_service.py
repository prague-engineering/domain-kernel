"""Adapt a revoked #86 invocation to the existing proposal and review contracts."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.policies.proposal_binding_policy import (
    ProposalBindingPolicy,
)
from domain_kernel.discovery.application.policies.proposal_constraint_policy import (
    ProposalConstraintPolicy,
)
from domain_kernel.discovery.application.policies.proposal_evidence_policy import (
    ProposalEvidencePolicy,
)
from domain_kernel.discovery.application.results.captured_proposals import CapturedProposals
from domain_kernel.discovery.application.services.proposal_service import ProposalService
from domain_kernel.discovery.application.value_objects.proposal_authority import ProposalAuthority
from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
from domain_kernel.discovery.domain.snapshots.proposal import Proposal
from domain_kernel.discovery.domain.value_objects.evidence_context import EvidenceContext
from domain_kernel.discovery.domain.value_objects.extraction_provenance import ExtractionProvenance
from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
from domain_kernel.review.domain.identifiers.proposal_id import ProposalId
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.domain.entities.definition import Definition
from domain_kernel.shared.domain.validators.definition_support_validation import support_basis
from domain_kernel.shared.domain.value_objects.attribution_selector import digest
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from domain_kernel.discovery.application.results.bound_batch import BoundBatch
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.value_objects.discovery_context import DiscoveryContext
    from domain_kernel.discovery.domain.value_objects.pipeline_descriptor import PipelineDescriptor
    from domain_kernel.discovery.domain.value_objects.proposal_identity import ProposalIdentity


class SubmissionService:
    """Only the coordinated SDK owner can supply this correspondence at consolidation."""

    @staticmethod
    def context(
        *, run: DiscoveryRun, descriptor: PipelineDescriptor, approved: DiscoveryContext
    ) -> EvidenceContext:
        """Bind original reader authorization to the run, projected content and exact pins."""
        state = run.snapshot
        context = state.context
        invocation = Invocation.resolve(
            project_id=state.scope.project_id,
            model_id=state.scope.model_id,
            operation="advance_discovery",
            key=state.id.value,
            actor=run.actor,
            intent=state.id.value,
        )
        return EvidenceContext(
            scope=state.scope,
            run_id=state.id,
            intent=invocation.request_hash,
            strategy=digest((descriptor, run.workflow_profile, run.schema_version)),
            approved=digest((context, state.prompt, approved)),
            pins=digest((context.dependencies, context.baseline, context.reference_pack)),
        )

    @staticmethod
    def sealed(*, owner: ProposalService) -> ProposalSubmission:
        """Keep the original receipt and bounded payload without retaining a live reader."""
        result = owner.captured
        if result is None or result.payload is None or owner.receipt is None:
            raise StaleStateError(message="Recover the original sealed proposal response.")
        return ProposalSubmission(
            scope=owner.scope,
            receipt=owner.receipt,
            batch=result.batch,
            checked_shapes=ProposalConstraintPolicy.shapes(
                bodies=tuple(p.content.body for p in result.batch.proposals)
            ),
            payload=result.payload,
            evidence=result.evidence,
        )

    @staticmethod
    def template(*, intent: ExtractionIntent, submission: ProposalSubmission) -> DiscoveryDraft:
        """Capture the extraction envelope without assigning any durable proposal identity."""
        descriptor = submission.scope.descriptor
        return DiscoveryDraft(
            id=intent.id,
            scope=intent.context.scope,
            run_id=intent.run_id,
            context=intent.context,
            source_revisions=intent.source_revisions,
            proposals=(),
            prompt=intent.prompt,
            processing_fingerprint=intent.processing_fingerprint,
            provenance=ExtractionProvenance(
                processing_fingerprint=intent.processing_fingerprint,
                extractor_id=descriptor.name,
                extractor_version=descriptor.version,
            ),
        )

    @staticmethod
    def bind(
        *,
        run: DiscoveryRun,
        draft: DiscoveryDraft,
        submission: ProposalSubmission,
        identity: ProposalIdentity | None,
    ) -> tuple[BoundBatch, DiscoveryDraft]:
        """Revalidate the sealed response under the caller's checked grant and run fence."""
        scope = submission.scope
        manifest = scope.manifest
        source_keys = {(s.source_id, s.revision_id) for s in draft.source_revisions}
        if (
            manifest.run_id != run.snapshot.id
            or scope.purpose != draft.context.model_description
            or scope.context.reference_pack != draft.context.reference_pack
            or {(c.source_id, c.revision_id) for c in manifest.captures} != source_keys
            or (draft.provenance.extractor_id, draft.provenance.extractor_version)
            != (scope.descriptor.name, scope.descriptor.version)
        ):
            raise StaleStateError(message="Reinspect the original strategy, sources and context.")
        current = SubmissionService.context(
            run=run, descriptor=scope.descriptor, approved=scope.context
        )
        validated, issued = ProposalService.verify_issuance(
            scope=scope,
            receipt=submission.receipt,
            verified=submission.checked_shapes,
            captured=CapturedProposals(
                batch=submission.batch, payload=submission.payload, evidence=submission.evidence
            ),
            authority=ProposalAuthority(current=current, authorized=True, cancelled=False),
        )
        bound = ProposalBindingPolicy.bind(
            scope=scope,
            validated=validated,
            identity=identity,
            witnesses=ProposalEvidencePolicy(
                scope=scope, issued=issued, evidence=submission.evidence
            ),
        )
        sources = {e.id: e for e in submission.evidence}
        citations = {item.witness_id: sources[item.evidence_id] for item in issued}
        ids = dict(bound.identity.definitions)
        proposed: list[Proposal] = []
        for item, support in zip(bound.batch.proposals, bound.support, strict=True):
            evidence = tuple(citations[c.witness_id] for c in item.citations)
            content = item.content
            definition = Definition(
                id=ids[item.key],
                scope=draft.scope,
                revision=1,
                name=content.name,
                display_name=content.display_name,
                meaning=content.meaning,
                body=content.body,
                aliases=content.aliases,
                terminology=content.terminology,
                basis=support_basis(support),
                evidence=evidence,
            )
            proposed.append(
                Proposal(
                    id=ProposalId(value=definition.id.value),
                    scope=draft.scope,
                    definition=definition,
                    basis=definition.basis,
                    evidence=evidence,
                    provenance=draft.provenance,
                )
            )
        return bound, replace(draft, proposals=tuple(proposed))
