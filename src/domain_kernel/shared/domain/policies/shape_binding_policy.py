"""Resolve symbolic guards and directed rules against a checked graph of definitions."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.shared.domain.enums.collection_kind import CollectionKind
from domain_kernel.shared.domain.enums.data_type import DataType
from domain_kernel.shared.domain.enums.value_set_membership import ValueSetMembership
from domain_kernel.shared.domain.value_objects.business_decision_definition import (
    BusinessDecisionDefinition,
)
from domain_kernel.shared.domain.value_objects.concept_definition import ConceptDefinition
from domain_kernel.shared.domain.value_objects.pinned_definition_reference import (
    PinnedDefinitionReference,
)
from domain_kernel.shared.domain.value_objects.relationship_definition import RelationshipDefinition
from domain_kernel.shared.domain.value_objects.scalar_value_type import ScalarValueType
from domain_kernel.shared.domain.value_objects.value_set_definition import ValueSetDefinition
from domain_kernel.shared.domain.value_objects.value_set_type import ValueSetType

if TYPE_CHECKING:
    from collections.abc import Mapping

    from domain_kernel.modeling.domain.identifiers.condition_id import ConditionId
    from domain_kernel.shared.domain.types.definition_body import DefinitionBody
    from domain_kernel.shared.domain.types.definition_reference import DefinitionReference
    from domain_kernel.shared.domain.value_objects.cardinality_rule import CardinalityRule
    from domain_kernel.shared.domain.value_objects.process_definition import ProcessDefinition


@final
class ShapeBindingPolicy:
    """Check cross-definition bindings after resolving typed references."""

    @staticmethod
    def guard_owners(
        *, process: ProcessDefinition, bodies: Mapping[DefinitionReference, DefinitionBody]
    ) -> dict[ConditionId, DefinitionReference | None]:
        """Index exact conditions once per referenced decision. Ambiguous owners map to None."""
        decisions = {a.decision_id for a in process.activities if a.decision_id is not None}
        guards = {guard.id: guard for guard in process.conditions}
        owners: dict[ConditionId, DefinitionReference | None] = {}
        for ref in decisions:
            table = bodies[ref]
            if not isinstance(table, BusinessDecisionDefinition):
                continue
            for condition in table.conditions:
                if guards.get(condition.id) == condition:
                    owners[condition.id] = None if condition.id in owners else ref
        return owners

    @staticmethod
    def valid_rule(
        *, rule: CardinalityRule, bodies: Mapping[DefinitionReference, DefinitionBody]
    ) -> bool:
        """Bind a count rule to its directed source and compatible single scalar field."""
        relation = bodies[rule.relationship]
        focus = bodies[rule.focus]
        if not isinstance(relation, RelationshipDefinition) or not isinstance(
            focus, ConceptDefinition
        ):
            return False
        source = relation.source_concept_id
        if (
            isinstance(rule.relationship, PinnedDefinitionReference)
            and isinstance(rule.focus, PinnedDefinitionReference)
            and source == rule.focus.definition_id
            and rule.relationship.model == rule.focus.model
        ):
            source = rule.focus
        if source != rule.focus:
            return False
        when = rule.when
        if when is None:
            return True
        field = next((a for a in focus.attributes if a.id == when.attribute), None)
        if field is None or field.collection is not CollectionKind.SINGLE:
            return False
        if isinstance(field.value_type, ValueSetType):
            return type(when.value) is str and ShapeBindingPolicy._valid_code(
                owner=rule.focus, target=field.value_type.value_set, code=when.value, bodies=bodies
            )
        kinds = {DataType.INTEGER: int, DataType.BOOLEAN: bool, DataType.STRING: str}
        return isinstance(field.value_type, ScalarValueType) and type(when.value) is kinds.get(
            field.value_type.data_type
        )

    @staticmethod
    def _valid_code(
        *,
        owner: DefinitionReference,
        target: DefinitionReference,
        code: str,
        bodies: Mapping[DefinitionReference, DefinitionBody],
    ) -> bool:
        """Resolve a dependency's local vocabulary in its own exact model version."""
        if isinstance(owner, PinnedDefinitionReference) and isinstance(target, DefinitionId):
            vocabulary = next(
                (
                    body
                    for pin, body in bodies.items()
                    if isinstance(pin, PinnedDefinitionReference)
                    and pin.model == owner.model
                    and pin.definition_id == target
                ),
                None,
            )
        else:
            vocabulary = bodies.get(target)
        return isinstance(vocabulary, ValueSetDefinition) and (
            vocabulary.membership is ValueSetMembership.OPEN
            or any(member.code.value == code for member in vocabulary.members)
        )
