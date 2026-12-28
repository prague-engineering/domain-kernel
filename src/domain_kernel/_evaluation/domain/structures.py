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
from domain_kernel.shared.domain.value_objects.concept_definition import ConceptDefinition
from domain_kernel.shared.domain.value_objects.relationship_definition import RelationshipDefinition
from domain_kernel.shared.domain.value_objects.rule_definition import RuleDefinition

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


def _matches(
    *,
    root: DefinitionReference,
    body: DefinitionBody,
    expected: dict[DefinitionReference, DefinitionBody],
    supplied: dict[DefinitionReference, DefinitionBody],
) -> bool:
    context = _context(root=root, expected=expected)
    observed = {key: supplied[key] for key in context if key in supplied}
    observed[root] = body
    try:
        # Keep relative guard positions consistent across partial graphs.
        return normalize_bodies(supplied=observed)[root] == normalize_bodies(supplied=context)[root]
    except ValueError:
        return False


def mismatches(*, items: Sequence[Emission], slots: dict[str, EmissionSlot]) -> set[str]:
    """Compare every occurrence as its own root without replacing unrelated owners."""
    bodies = {i.id: i.shape.body for i in items if i.shape and i.shape.body}
    expected: dict[DefinitionReference, DefinitionBody] = {
        DefinitionId(value=name): s.body for name, s in slots.items() if s.body is not None
    }
    refs = {i.id: DefinitionId(value=i.name) for i in items if i.id in bodies}
    supplied: dict[DefinitionReference, DefinitionBody] = {}
    triggers = {
        b.cardinality.when.attribute
        for b in bodies.values()
        if isinstance(b, RuleDefinition) and b.cardinality and b.cardinality.when
    }

    def priority(identity: str) -> tuple[bool, bool, bytes]:
        body = bodies[identity]
        referenced = isinstance(body, ConceptDefinition) and any(
            a.id in triggers for a in body.attributes
        )
        return (
            normalized_owner(body=body) != expected.get(refs[identity]),
            not referenced,
            canonical(record=body),
        )

    for identity in sorted(bodies, key=priority):
        _ = supplied.setdefault(refs[identity], bodies[identity])
    return {
        identity
        for identity, body in bodies.items()
        if refs[identity] not in expected
        or not _matches(root=refs[identity], body=body, expected=expected, supplied=supplied)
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
        if self.implicit and item.source is None and item.target is None:
            return True
        if not self.source or not self.target or not item.source or not item.target:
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
