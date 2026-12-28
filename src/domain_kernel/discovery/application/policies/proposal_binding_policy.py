"""Bind validated, detached #86 symbols to one durable identity inventory."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from domain_kernel.discovery.application.policies.proposal_context_policy import (
    ProposalContextPolicy,
)
from domain_kernel.discovery.application.policies.proposal_graph_policy import ProposalGraphPolicy
from domain_kernel.discovery.domain.errors.proposal_validation_error import ProposalValidationError
from domain_kernel.discovery.domain.value_objects.proposal_identity import ProposalIdentity
from domain_kernel.discovery.domain.value_objects.proposal_member import ProposalMember
from domain_kernel.discovery.domain.value_objects.proposal_scope import ProposalScope
from domain_kernel.discovery.domain.value_objects.record_claim import RecordClaim
from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.shared.diagnostics.issue import Issue
from domain_kernel.shared.domain.policies.shape_binding_policy import ShapeBindingPolicy
from domain_kernel.shared.domain.value_objects.attribution_selector import (
    AttributionPart,
)
from domain_kernel.shared.domain.value_objects.process_definition import ProcessDefinition

if TYPE_CHECKING:
    from domain_kernel.discovery.application.policies.proposal_evidence_policy import (
        ProposalEvidencePolicy,
    )
    from domain_kernel.discovery.application.results.validated_batch import ValidatedBatch
    from domain_kernel.discovery.domain.value_objects.definition_proposal import DefinitionProposal
    from domain_kernel.shared.domain.types.definition_body import DefinitionBody
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference
    from domain_kernel.shared.domain.value_objects.definition_support import (
        ProposedSupport,
    )
    from domain_kernel.shared.identifiers.opaque_identifier import OpaqueIdentifier


from domain_kernel.discovery.application.policies.proposal_parts_policy import ProposalPartsPolicy
from domain_kernel.discovery.application.policies.proposal_selection_policy import (
    GENERATED,
    ProposalSelectionPolicy,
)
from domain_kernel.discovery.application.results.bound_batch import BoundBatch


class ProposalBindingPolicy:
    """Rebuild the complete batch using only typed keys and the trusted context."""

    @staticmethod
    def _invalid() -> ProposalValidationError:
        """Refuse a mismatched map without allocating a replacement."""
        return ProposalValidationError(
            issue=Issue(
                code="invalid_binding",
                path=("proposals",),
                message="Revalidate the complete original invocation and its scoped identity map.",
            )
        )

    @staticmethod
    def _guards(
        *, bodies: dict[DefinitionReference, DefinitionBody], local: set[DefinitionId]
    ) -> dict[ProposalMember, ProposalMember | str]:
        """Resolve shared guards only against the exact referenced decision's condition."""
        linked: dict[ProposalMember, ProposalMember | str] = {}
        for owner in local:
            body = bodies[owner]
            if isinstance(body, ProcessDefinition):
                for condition, target in ShapeBindingPolicy.guard_owners(
                    process=body, bodies=bodies
                ).items():
                    if target is None:
                        continue
                    symbol = ProposalMember(
                        owner=owner, part=AttributionPart.CONDITION, key=condition.value
                    )
                    linked[symbol] = (
                        replace(symbol, owner=target)
                        if isinstance(target, DefinitionId) and target in local
                        else condition.value
                    )
        return linked

    @staticmethod
    def _reserve(
        *,
        validated: ValidatedBatch,
        guards: dict[ProposalMember, ProposalMember | str],
        previous: ProposalIdentity | None,
    ) -> ProposalIdentity:
        """Use a prior reservation as a whole, with no fall-through to new allocation."""
        keys = sorted(p.key for p in validated.batch.proposals)
        members = validated.members
        if previous is None:
            allocated = {
                m: uuid4().hex if m.part in GENERATED else m.key for m in members if m not in guards
            }
            for member, target in guards.items():
                allocated[member] = target if isinstance(target, str) else allocated[target]
            return ProposalIdentity(
                invocation_id=validated.batch.invocation_id,
                definitions=tuple((key, DefinitionId(value=uuid4().hex)) for key in keys),
                members=tuple((m, allocated[m]) for m in members),
            )
        restored = dict(previous.members)
        if (
            previous.invocation_id != validated.batch.invocation_id
            or [key for key, _ in previous.definitions] != keys
            or len({ref for _, ref in previous.definitions}) != len(keys)
            or tuple(m for m, _ in previous.members) != members
        ):
            raise ProposalBindingPolicy._invalid()
        generated: set[str] = set()
        for member, key in previous.members:
            target = guards.get(member)
            if target is not None:
                if key != (target if isinstance(target, str) else restored[target]):
                    raise ProposalBindingPolicy._invalid()
            elif member.part in GENERATED:
                if not key or key in generated:
                    raise ProposalBindingPolicy._invalid()
                generated.add(key)
            elif member.key != key:
                raise ProposalBindingPolicy._invalid()
        return previous

    @staticmethod
    def bind(
        *,
        scope: ProposalScope,
        validated: ValidatedBatch,
        witnesses: ProposalEvidencePolicy,
        identity: ProposalIdentity | None = None,
    ) -> BoundBatch:
        """Reserve all scoped identities before following edges through the durable map."""
        batch = validated.batch
        if batch.invocation_id != scope.manifest.invocation_id:
            raise ProposalBindingPolicy._invalid()
        projected = ProposalContextPolicy.project(scope=scope)
        local = {
            item.key: ProposalScope.local(manifest=scope.manifest, key=item.key)
            for item in batch.proposals
        }
        bodies: dict[DefinitionReference, DefinitionBody] = {
            item.reference: item.content.body for item in projected.definitions
        }
        bodies.update((local[item.key], item.content.body) for item in batch.proposals)
        reserved = ProposalBindingPolicy._reserve(
            validated=validated,
            guards=ProposalBindingPolicy._guards(bodies=bodies, local=set(local.values())),
            previous=identity,
        )
        durable = dict(reserved.definitions)
        replacements = {
            alias.reference: actual.reference
            for alias, actual in zip(projected.definitions, scope.context.definitions, strict=True)
        }
        if set(durable.values()).intersection(replacements.values()):
            raise ProposalBindingPolicy._invalid()
        replacements.update((key, durable[name]) for name, key in local.items())
        children: dict[DefinitionId, dict[OpaqueIdentifier, str]] = {
            key: {} for key in local.values()
        }
        for member, value in reserved.members:
            nominal = GENERATED.get(member.part)
            if nominal is not None:
                children[member.owner][nominal(value=member.key)] = value
        bindings = ProposalPartsPolicy(definitions=replacements, children=children)
        restored: dict[DefinitionId, DefinitionBody] = {}
        proposals: list[DefinitionProposal] = []
        supports: list[ProposedSupport] = []
        for index, proposal in enumerate(batch.proposals):
            if witnesses.resolve(index=index, proposal=proposal) != validated.support[index]:
                raise ProposalBindingPolicy._invalid()
            owner = local[proposal.key]
            body = bindings.body(local=owner, body=proposal.content.body)
            restored[durable[proposal.key]] = body
            selection = ProposalSelectionPolicy(keys=children[owner], body=body)
            proposals.append(
                replace(
                    proposal,
                    content=replace(proposal.content, body=body),
                    citations=tuple(
                        replace(
                            c,
                            selection=replace(
                                c.selection,
                                source_id=replacements.get(
                                    c.selection.source_id, c.selection.source_id
                                ),
                                target_id=replacements.get(
                                    c.selection.target_id, c.selection.target_id
                                ),
                            ),
                        )
                        if isinstance(c.selection, RecordClaim)
                        else c
                        for c in proposal.citations
                    ),
                    support=selection.assertion(proposal.support),
                    exceptions=tuple(selection.assertion(item) for item in proposal.exceptions),
                )
            )
            supports.append(witnesses.resolve(index=index, proposal=proposals[-1]))
        _ = ProposalGraphPolicy.check_bodies(scope=scope, context=scope.context, local=restored)
        return BoundBatch(
            identity=reserved,
            batch=replace(batch, proposals=tuple(proposals)),
            support=tuple(supports),
            unsupported=validated.unsupported,
        )
