"""Adapt the built-in consolidated schema to the detached proposal contract."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from domain_kernel.discovery.application.policies.proposal_binding_policy import (
    ProposalBindingPolicy,
)
from domain_kernel.discovery.application.policies.proposal_context_policy import (
    ProposalContextPolicy,
)
from domain_kernel.discovery.application.policies.proposal_evidence_policy import (
    ProposalEvidencePolicy,
)
from domain_kernel.discovery.application.policies.proposal_policy import ProposalPolicy
from domain_kernel.discovery.domain.enums.answer_status import AnswerStatus
from domain_kernel.discovery.domain.enums.proposal_outcome import ProposalOutcome
from domain_kernel.discovery.domain.identifiers.evidence_capture_id import EvidenceCaptureId
from domain_kernel.discovery.domain.identifiers.issued_witness_id import IssuedWitnessId
from domain_kernel.discovery.domain.value_objects.competency_question import CompetencyQuestion
from domain_kernel.discovery.domain.value_objects.context_definition import ContextDefinition
from domain_kernel.discovery.domain.value_objects.definition_proposal import DefinitionProposal
from domain_kernel.discovery.domain.value_objects.discovery_answer import DiscoveryAnswer
from domain_kernel.discovery.domain.value_objects.discovery_context import DiscoveryContext
from domain_kernel.discovery.domain.value_objects.evidence_capture import EvidenceCapture
from domain_kernel.discovery.domain.value_objects.evidence_manifest import EvidenceManifest
from domain_kernel.discovery.domain.value_objects.evidence_read_limits import EvidenceReadLimits
from domain_kernel.discovery.domain.value_objects.issued_evidence import IssuedEvidence
from domain_kernel.discovery.domain.value_objects.pipeline_descriptor import PipelineDescriptor
from domain_kernel.discovery.domain.value_objects.proposal_assertion import ProposalAssertion
from domain_kernel.discovery.domain.value_objects.proposal_batch import ProposalBatch
from domain_kernel.discovery.domain.value_objects.proposal_citation import ProposalCitation
from domain_kernel.discovery.domain.value_objects.proposal_group import ProposalGroup
from domain_kernel.discovery.domain.value_objects.proposal_identity import ProposalIdentity
from domain_kernel.discovery.domain.value_objects.proposal_limits import ProposalLimits
from domain_kernel.discovery.domain.value_objects.proposal_scope import ProposalScope
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.domain.enums.evidence_basis import EvidenceBasis
from domain_kernel.shared.domain.policies.shape_traversal_policy import ShapeTraversalPolicy
from domain_kernel.shared.domain.value_objects.attribution_selector import digest
from domain_kernel.shared.domain.value_objects.authored_content import AuthoredContent
from domain_kernel.shared.domain.value_objects.definition_support import (
    Qualification,
    QualificationKind,
    SourcedOrigin,
)
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.inference_input import InferenceInput
    from domain_kernel.discovery.application.results.bound_batch import BoundBatch
    from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.snapshots.proposal import Proposal
    from domain_kernel.discovery.domain.types.source_role import SourceRole
    from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame
    from domain_kernel.shared.domain.entities.definition import Definition
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference
    from domain_kernel.sources.domain.identifiers.evidence_id import EvidenceId
    from domain_kernel.sources.domain.models import SourceRevision


class CoordinatedBatchPolicy:
    """Issue witnesses before provider work and bind only SDK-created proposals."""

    @staticmethod
    def issue(
        *, intent: ExtractionIntent, inputs: tuple[InferenceInput, ...]
    ) -> tuple[IssuedEvidence, ...]:
        """Freeze authorized source roles and payload commitments before the first request."""
        return CoordinatedBatchPolicy._inventory(intent=intent, inputs=inputs, saved=None)

    @staticmethod
    def restore(
        *,
        intent: ExtractionIntent,
        inputs: tuple[InferenceInput, ...],
        saved: tuple[IssuedEvidence, ...],
    ) -> tuple[IssuedEvidence, ...]:
        """Validate all evidence against the sealed namespace without issuing any new IDs."""
        if (
            not saved
            or CoordinatedBatchPolicy._inventory(intent=intent, inputs=inputs, saved=saved) != saved
        ):
            raise StaleStateError(
                message="Restore the original witnesses and exact source evidence."
            )
        return saved

    @staticmethod
    def _inventory(
        *,
        intent: ExtractionIntent,
        inputs: tuple[InferenceInput, ...],
        saved: tuple[IssuedEvidence, ...] | None,
    ) -> tuple[IssuedEvidence, ...]:
        """Pair each original issued witness with its verified source and locator."""
        options = intent.prompt.schema_options
        roles: dict[SourceRevision, SourceRole] = (
            {item.revision: item.role for item in options.source_context} if options else {}
        )
        default_role: SourceRole = "unknown"
        captures: dict[tuple[SourceRevision, str], EvidenceCaptureId] = {}
        issued: dict[EvidenceId, IssuedEvidence] = {}
        for item in inputs:
            payload = item.text.encode()
            for citation in item.evidence:
                source = citation.source
                fingerprint = citation.processing.fingerprint
                key = source, fingerprint
                if saved is not None and len(issued) >= len(saved):
                    raise StaleStateError(message="Restore the exact evidence inventory.")
                prior = saved[len(issued)] if saved is not None else None
                if key not in captures:
                    captures[key] = (
                        prior.capture_id if prior else EvidenceCaptureId(value=uuid4().hex)
                    )
                if citation.id in issued:
                    raise StaleStateError(
                        message="Select distinct evidence for coordinated discovery."
                    )
                issued[citation.id] = IssuedEvidence(
                    witness_id=prior.witness_id if prior else IssuedWitnessId(value=uuid4().hex),
                    capture_id=captures[key],
                    source_id=source.source_id,
                    revision_id=source.revision_id,
                    fingerprint=fingerprint,
                    evidence_id=citation.id,
                    locator=citation.locator,
                    source_role=roles.get(source, default_role),
                    citation_digest=Hashing.hash_bytes(content=RecordCodec.encode(value=citation)),
                    content_digest=Hashing.hash_bytes(content=payload),
                    byte_length=len(payload),
                    characters=None if item.is_table else len(item.text),
                    kind="table" if item.is_table else "text",
                )
        return tuple(issued.values())

    @staticmethod
    def content(item: Definition) -> AuthoredContent:
        """Project the exact definition into a detached, nonauthoritative body."""
        return AuthoredContent(
            name=item.name,
            display_name=item.display_name,
            meaning=item.meaning,
            body=item.body,
            aliases=item.aliases,
            terminology=item.terminology,
        )

    @staticmethod
    def _manifest(*, frame: AdmissionFrame) -> EvidenceManifest:
        """Describe only the inputs already delivered. No new reader is opened."""
        groups: dict[EvidenceCaptureId, list[IssuedEvidence]] = {}
        for item in frame.issued:
            groups.setdefault(item.capture_id, []).append(item)
        headers = tuple(
            EvidenceCapture(
                id=key,
                source_id=group[0].source_id,
                revision_id=group[0].revision_id,
                processing_fingerprint=group[0].fingerprint,
                source_role=group[0].source_role,
                coverage=None,
                evidence_count=len(group),
            )
            for key, group in groups.items()
        )
        size = sum(item.byte_length for item in frame.issued)
        if not headers or not size:
            raise StaleStateError(message="Restore exact admission evidence before continuing.")
        return EvidenceManifest(
            run_id=frame.run_id,
            invocation_id=frame.invocation_id,
            digest=digest((frame.intent, frame.issued)),
            captures=headers,
            limits=EvidenceReadLimits(
                max_page_bytes=size,
                max_total_bytes=size,
                max_page_reads=1,
                max_distinct_captures=len(headers),
                max_issued_witnesses=len(frame.issued),
                max_elapsed_seconds=1,
                max_concurrent_reads=1,
            ),
        )

    @staticmethod
    def _scope(*, draft: DiscoveryDraft, frame: AdmissionFrame) -> ProposalScope:
        """Include the exact closed approved subgraph needed by the built-in batch."""
        active: dict[DefinitionReference, Definition] = {
            d.id: d for d in draft.context.approved_definitions
        }
        needed = {
            edge.target
            for p in draft.proposals
            for edge in ShapeTraversalPolicy.shape_references(body=p.definition.body)
        }
        pending = list(needed)
        while pending:
            item = active.get(pending.pop())
            if item is not None:
                for edge in ShapeTraversalPolicy.shape_references(body=item.body):
                    if edge.target not in needed:
                        needed.add(edge.target)
                        pending.append(edge.target)
        definitions = tuple(
            ContextDefinition(
                reference=d.id, revision=d.revision, content=CoordinatedBatchPolicy.content(d)
            )
            for ref, d in active.items()
            if ref in needed
        )
        context = DiscoveryContext(
            definitions=definitions, reference_pack=draft.context.reference_pack
        )
        return ProposalScope(
            manifest=CoordinatedBatchPolicy._manifest(frame=frame),
            purpose=draft.context.model_description,
            questions=(CompetencyQuestion(id="purpose", text=draft.context.model_description),),
            descriptor=PipelineDescriptor(
                name=draft.provenance.extractor_id,
                version=draft.provenance.extractor_version,
                kinds=(DefinitionKind.CONCEPT, DefinitionKind.RELATIONSHIP),
            ),
            context=context,
            limits=ProposalLimits(),
        )

    @staticmethod
    def _assertion(
        *,
        item: Proposal,
        issued: dict[EvidenceId, IssuedWitnessId],
        aliases: dict[DefinitionReference, DefinitionReference],
    ) -> DefinitionProposal:
        """Keep schema observations on the hypothesis and preserve their applicable limits."""
        if any(c.id not in issued for c in item.evidence):
            raise StaleStateError(message="Use only the original admission witnesses.")
        citations = tuple(ProposalCitation(witness_id=issued[c.id]) for c in item.evidence)
        body = ShapeTraversalPolicy.remap_shape(body=item.definition.body, replacements=aliases)
        observations = item.schema_review.observations if item.schema_review else ()
        limits = tuple(
            dict.fromkeys(
                Qualification(kind=kind, clause=clause)
                for observation in observations
                for kind, clause in (
                    (QualificationKind.APPLICABILITY, observation.applicability),
                    *((QualificationKind.CONDITION, q) for q in observation.qualifiers),
                )
                if clause.strip()
            )
        )
        return DefinitionProposal(
            key=item.id.value,
            question_ids=("purpose",),
            citations=citations,
            content=replace(CoordinatedBatchPolicy.content(item.definition), body=body),
            support=ProposalAssertion(
                origin=SourcedOrigin(
                    basis=EvidenceBasis.DATA_INFERENCE,
                    derivation="Candidate inferred from the cited passages by schema discovery.",
                ),
                groups=(ProposalGroup(witnesses=tuple(c.witness_id for c in citations)),),
                qualifications=limits,
            ),
        )

    @staticmethod
    def bind(*, draft: DiscoveryDraft, frame: AdmissionFrame) -> BoundBatch:
        """Validate the entire submitted set and preserve the SDK's run-scoped occurrence IDs."""
        scope = CoordinatedBatchPolicy._scope(draft=draft, frame=frame)
        projected = ProposalContextPolicy.project(scope=scope)
        aliases = {
            actual.reference: alias.reference
            for actual, alias in zip(scope.context.definitions, projected.definitions, strict=True)
        }
        aliases.update(
            (p.definition.id, ProposalScope.local(manifest=scope.manifest, key=p.id.value))
            for p in draft.proposals
        )
        issued = {item.evidence_id: item.witness_id for item in frame.issued}
        proposals = tuple(
            CoordinatedBatchPolicy._assertion(item=p, issued=issued, aliases=aliases)
            for p in draft.proposals
        )
        batch = ProposalBatch(
            invocation_id=frame.invocation_id,
            proposals=proposals,
            dispositions=(
                DiscoveryAnswer(
                    question_id="purpose",
                    status=AnswerStatus.SUPPORTED if proposals else AnswerStatus.NO_ANSWER,
                    reason="Consolidated candidates for the captured purpose.",
                    proposal_keys=tuple(p.key for p in proposals),
                ),
            ),
            outcome=ProposalOutcome.COMPLETE,
        )
        evidence = tuple(dict.fromkeys(c for p in draft.proposals for c in p.evidence))
        validated = ProposalPolicy.validate(
            scope=scope,
            batch=batch,
            verified=(),
            issued=frame.issued,
            evidence=evidence,
        )
        # These identities originate in SchemaProposalMapper, never in the provider response.
        # Its current concept and relationship bodies have only natural bound roles.
        identity = ProposalIdentity(
            invocation_id=frame.invocation_id,
            definitions=tuple(sorted((p.id.value, p.definition.id) for p in draft.proposals)),
            members=tuple((member, member.key) for member in validated.members),
        )
        bound = ProposalBindingPolicy.bind(
            scope=scope,
            validated=validated,
            identity=identity,
            witnesses=ProposalEvidencePolicy(scope=scope, issued=frame.issued, evidence=evidence),
        )
        if any(
            p.content != CoordinatedBatchPolicy.content(item.definition)
            for p, item in zip(bound.batch.proposals, draft.proposals, strict=True)
        ):
            raise StaleStateError(
                message="Rebuild the coordinated admission from its exact inputs."
            )
        return bound
