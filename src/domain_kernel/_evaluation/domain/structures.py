"""Observed type graphs and role-qualified edges under the selected private mapping."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel._evaluation.domain.codec import canonical
from domain_kernel._evaluation.domain.shapes import normalize_bodies, normalized_owner
from domain_kernel.modeling.domain.enums.definition_kind import DefinitionKind
from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.shared.domain.policies.shape_ontology_policy import ShapeOntologyPolicy
from domain_kernel.shared.domain.policies.shape_traversal_policy import ShapeTraversalPolicy
from domain_kernel.shared.domain.value_objects.business_decision_definition import (
    BusinessDecisionDefinition,
)
from domain_kernel.shared.domain.value_objects.concept_definition import ConceptDefinition
from domain_kernel.shared.domain.value_objects.process_definition import ProcessDefinition
from domain_kernel.shared.domain.value_objects.relationship_definition import RelationshipDefinition
from domain_kernel.shared.domain.value_objects.rule_definition import RuleDefinition
from domain_kernel.shared.domain.value_objects.semantic_link_definition import (
    SemanticLinkDefinition,
)
from domain_kernel.shared.domain.value_objects.structured_value_definition import (
    StructuredValueDefinition,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel._evaluation.domain.alternatives import Alternative, EmissionSlot
    from domain_kernel._evaluation.domain.grading import Guide
    from domain_kernel._evaluation.domain.observations import Emission
    from domain_kernel.shared.domain.types.definition_body import DefinitionBody
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference


def _context(
    *, root: DefinitionReference, expected: dict[DefinitionReference, DefinitionBody]
) -> dict[DefinitionReference, DefinitionBody]:
    """Only dependencies of this owner can invalidate its bindings."""
    needed: set[DefinitionReference] = set()
    pending = [root]
    while pending:
        ref = pending.pop()
        if ref in needed:
            continue
        needed.add(ref)
        body = expected[ref]
        pending.extend(e.target for e in ShapeTraversalPolicy.shape_references(body=body))
        if ShapeOntologyPolicy.shape_ontology_terms(body=body):
            needed.update(
                key for key, b in expected.items() if b.kind == DefinitionKind.ONTOLOGY_MODULE
            )
    return {key: b for key, b in expected.items() if key in needed}


def binds_local_parts(*, item: Emission) -> bool:
    """These bodies can name guards or attributes belonging to another occurrence."""
    return item.shape is not None and isinstance(
        item.shape.body, (ProcessDefinition, RuleDefinition, SemanticLinkDefinition)
    )


def _field_owner(*, attributes: set[str], copies: list[DefinitionBody]) -> DefinitionBody:
    """A local ID cannot name different fields across otherwise equivalent copies."""
    names: dict[str, str] = {}
    selected = None
    for copy in copies:
        if not isinstance(copy, (ConceptDefinition, StructuredValueDefinition)):
            continue
        fields = {a.id.value: a.name for a in copy.attributes if a.id.value in attributes}
        for identity, name in fields.items():
            if names.setdefault(identity, name) != name:
                raise ValueError("Ambiguous attribute reference")
        if fields.keys() == attributes:
            selected = copy
    if selected is None:
        raise ValueError("No complete attribute owner")
    return selected


def _dependency(
    *, owner: DefinitionBody, ref: DefinitionReference, copies: list[DefinitionBody]
) -> DefinitionBody:
    """Select an intact supported owner before normalizing away its local identities."""
    if len(copies) == 1:
        return copies[0]
    if isinstance(owner, ProcessDefinition):
        guards = set(owner.conditions)
        decisions = [b for b in copies if isinstance(b, BusinessDecisionDefinition)]
        shared = guards.intersection(c for table in decisions for c in table.conditions)
        if shared:
            for table in decisions:
                if shared.issubset(table.conditions):
                    return table
            raise ValueError("No complete guard owner")
        return copies[0]
    if isinstance(owner, RuleDefinition):
        rule = owner.cardinality
        if not rule or rule.focus != ref or not rule.when:
            return copies[0]
        attributes = {rule.when.attribute.value}
    elif isinstance(owner, SemanticLinkDefinition):
        attributes = {
            edge.term.local_path[1]
            for edge in ShapeTraversalPolicy.shape_references(body=owner)
            if edge.target == ref and edge.term and edge.term.local_path
        }
    else:
        return copies[0]
    return _field_owner(attributes=attributes, copies=copies) if attributes else copies[0]


def _matches(
    *,
    root: DefinitionReference,
    body: DefinitionBody,
    expected: dict[DefinitionReference, DefinitionBody],
    supplied: dict[DefinitionReference, list[DefinitionBody]],
) -> bool:
    context = _context(root=root, expected=expected)
    try:
        observed = {
            key: body if key == root else _dependency(owner=body, ref=key, copies=supplied[key])
            for key in context
            if key in supplied
        }
        # Keep relative guard positions consistent across partial graphs.
        return normalize_bodies(supplied=observed)[root] == normalize_bodies(supplied=context)[root]
    except ValueError:
        return False


def mismatches(
    *, roots: Sequence[Emission], context: Sequence[Emission], slots: dict[str, EmissionSlot]
) -> set[str]:
    """Compare every occurrence as its own root without replacing unrelated owners."""
    if not any(i.shape and i.shape.body for i in roots):
        return set()
    items = (*roots, *context)
    bodies = {i.id: i.shape.body for i in items if i.shape and i.shape.body}
    expected: dict[DefinitionReference, DefinitionBody] = {
        DefinitionId(value=name): s.body for name, s in slots.items() if s.body is not None
    }
    refs = {i.id: DefinitionId(value=i.name) for i in items if i.id in bodies}
    supplied: dict[DefinitionReference, list[DefinitionBody]] = {}

    def priority(identity: str) -> tuple[bool, bytes]:
        body = bodies[identity]
        return (
            normalized_owner(body=body) != expected.get(refs[identity]),
            canonical(record=body),
        )

    for identity in sorted(bodies, key=priority):
        supplied.setdefault(refs[identity], []).append(bodies[identity])
    return {
        i.id
        for i in roots
        if i.id in bodies
        and (
            refs[i.id] not in expected
            or not _matches(
                root=refs[i.id], body=bodies[i.id], expected=expected, supplied=supplied
            )
        )
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class Direction:
    """Resolve emitted endpoint IDs only against already supported concept occurrences."""

    name: str
    source: str | None
    target: str | None
    implicit: bool = False

    def matches(self, *, item: Emission, concepts: dict[str, str]) -> bool:
        """An explicit endpoint pair must agree even when a typed body is present."""
        if not self.source or not self.target:
            return False
        if self.implicit and item.source is None and item.target is None:
            return self.source in concepts.values() and self.target in concepts.values()
        if not item.source or not item.target:
            return False
        return concepts.get(item.source) == self.source and concepts.get(item.target) == self.target


def directions(*, alternative: Alternative | None, guide: Guide) -> dict[str, Direction]:
    """Use one direction table for declared links, typed graph edges and supported extras."""
    result = {
        x.name: Direction(name=x.name, source=x.source, target=x.target)
        for x in guide.extras
        if x.kind == DefinitionKind.RELATIONSHIP
    }
    if not alternative:
        return result
    for link in guide.links:
        if link.alternative == alternative.id:
            name = link.slot.value
            result[name] = Direction(name=name, source=link.source.value, target=link.target.value)
            if link.inverse:
                result[link.inverse] = Direction(
                    name=name, source=link.target.value, target=link.source.value
                )
    for slot in alternative.slots:
        if isinstance(slot.body, RelationshipDefinition):
            source = slot.body.source_concept_id
            target = slot.body.target_concept_id
            result[slot.id.value] = Direction(
                name=slot.id.value,
                source=source.value if isinstance(source, DefinitionId) else None,
                target=target.value if isinstance(target, DefinitionId) else None,
                implicit=True,
            )
    return result
