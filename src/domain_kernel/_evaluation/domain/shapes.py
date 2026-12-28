"""Normalize private example graphs while preserving the ordered modeling constructs."""

from collections.abc import Sequence
from dataclasses import fields, replace

from domain_kernel._evaluation.domain.codec import canonical
from domain_kernel.modeling.domain.identifiers.condition_id import ConditionId
from domain_kernel.shared.domain.codecs.record_restoration import RecordRestoration
from domain_kernel.shared.domain.entities.activity import Activity
from domain_kernel.shared.domain.entities.attribute_definition import AttributeDefinition
from domain_kernel.shared.domain.entities.condition import Condition
from domain_kernel.shared.domain.policies.local_parts_policy import LocalPartsPolicy
from domain_kernel.shared.domain.policies.shape_binding_policy import ShapeBindingPolicy
from domain_kernel.shared.domain.policies.shape_graph_validation_policy import (
    ShapeGraphValidationPolicy,
)
from domain_kernel.shared.domain.types.definition_body import DefinitionBody
from domain_kernel.shared.domain.types.definition_reference import DefinitionReference
from domain_kernel.shared.domain.value_objects.attribution_selector import normalized_body
from domain_kernel.shared.domain.value_objects.business_decision_definition import (
    BusinessDecisionDefinition,
)
from domain_kernel.shared.domain.value_objects.concept_definition import ConceptDefinition
from domain_kernel.shared.domain.value_objects.process_definition import ProcessDefinition
from domain_kernel.shared.domain.value_objects.rule_definition import RuleDefinition
from domain_kernel.shared.domain.value_objects.structured_value_definition import (
    StructuredValueDefinition,
)
from domain_kernel.shared.domain.value_objects.terminology import Terminology
from domain_kernel.shared.domain.value_objects.value_set_definition import ValueSetDefinition


def _ordered[T](*, parts: Sequence[T]) -> tuple[T, ...]:
    return tuple(sorted(parts, key=lambda item: canonical(record=item)))


def _terms(*, terms: Terminology) -> Terminology:
    return Terminology(
        labels=_ordered(parts=terms.labels), descriptions=_ordered(parts=terms.descriptions)
    )


def _restore[T: (Activity, Condition, AttributeDefinition)](*, part: T, **updates: object) -> T:
    """Preserve generated identities until all owner-relative edges can be rewritten."""
    attributes: dict[str, object] = {item.name: getattr(part, item.name) for item in fields(part)}
    restored = RecordRestoration.construct_record(
        record=type(part), attributes={**attributes, **updates}
    )
    if not isinstance(restored, type(part)):
        raise TypeError("Expected the original model part type")
    return restored


def _attributes(
    *, body: ConceptDefinition | StructuredValueDefinition
) -> tuple[AttributeDefinition, ...]:
    return tuple(
        _restore(
            part=attribute,
            constraints=_ordered(parts=attribute.constraints),
            terminology=_terms(terms=attribute.terminology),
        )
        for attribute in sorted(body.attributes, key=lambda item: item.name)
    )


def _conditions(*, body: BusinessDecisionDefinition | ProcessDefinition) -> tuple[Condition, ...]:
    return tuple(
        _restore(part=condition, input_ids=tuple(sorted(condition.input_ids)))
        for condition in sorted(body.conditions, key=lambda item: item.name)
    )


def _activities(*, body: ProcessDefinition) -> tuple[Activity, ...]:
    roles = {role.id: role.name for role in body.roles}
    return tuple(
        _restore(
            part=activity,
            role_ids=tuple(sorted(activity.role_ids, key=roles.__getitem__)),
            input_ids=_ordered(parts=activity.input_ids),
            output_ids=_ordered(parts=activity.output_ids),
        )
        for activity in sorted(body.activities, key=lambda item: item.name)
    )


def _declarations(*, body: DefinitionBody) -> DefinitionBody:
    """Order independent named parts before normalizing local IDs. Keep decision rule order."""
    if isinstance(body, ConceptDefinition):
        return replace(
            body,
            attributes=_attributes(body=body),
            keys=sorted(body.keys, key=lambda k: k.name),
        )
    if isinstance(body, StructuredValueDefinition):
        return replace(body, attributes=_attributes(body=body))
    if isinstance(body, ValueSetDefinition):
        return replace(
            body,
            members=tuple(
                replace(member, terminology=_terms(terms=member.terminology))
                for member in sorted(body.members, key=lambda item: item.code.value)
            ),
        )
    if isinstance(body, BusinessDecisionDefinition):
        return replace(
            body,
            inputs=sorted(body.inputs, key=lambda i: i.id),
            outputs=sorted(body.outputs, key=lambda o: o.id),
            conditions=_conditions(body=body),
        )
    if isinstance(body, ProcessDefinition):
        return replace(
            body,
            activities=_activities(body=body),
            roles=sorted(body.roles, key=lambda r: r.name),
            events=sorted(body.events, key=lambda e: e.name),
            gateways=sorted(body.gateways, key=lambda g: g.name),
            flows=sorted(body.flows, key=lambda f: f.name),
            conditions=_conditions(body=body),
        )
    return body


def _guard_ids(
    *, bodies: dict[DefinitionReference, DefinitionBody]
) -> dict[DefinitionReference, dict[ConditionId, ConditionId]]:
    """Resolve exact guards before replacing generated IDs. Slots are ordered by author name."""
    positions = {ref: index for index, ref in enumerate(bodies)}
    links: dict[DefinitionReference, dict[ConditionId, ConditionId]] = {}
    for ref, process in bodies.items():
        if not isinstance(process, ProcessDefinition):
            continue
        owners = ShapeBindingPolicy.guard_owners(process=process, bodies=bodies)
        has_decision = any(activity.decision_id is not None for activity in process.activities)
        for guard in process.conditions:
            owner = owners.get(guard.id)
            if owner is None:
                if guard.input_ids:
                    raise ValueError("Invalid expectation graph (unbound_condition)")
                if has_decision:
                    # Keep an independent guard distinct from same-position decision parts.
                    links.setdefault(ref, {})[guard.id] = ConditionId(value=f"local-{guard.name}")
                continue
            shared = ConditionId(value=f"guard-{positions[owner]}-{guard.name}")
            links.setdefault(ref, {})[guard.id] = shared
            links.setdefault(owner, {})[guard.id] = shared
    return links


def normalize_bodies(
    *, supplied: dict[DefinitionReference, DefinitionBody]
) -> dict[DefinitionReference, DefinitionBody]:
    """Qualify all edges before replacing generated IDs with their canonical positions."""
    issues = ShapeGraphValidationPolicy.validate_body_graph(bodies=supplied, ontologies=())
    if issues:
        message = f"Invalid expectation graph ({issues[0].code})"
        raise ValueError(message)
    guards = _guard_ids(bodies=supplied)
    bodies = {key: _declarations(body=value) for key, value in supplied.items()}
    normalized = LocalPartsPolicy.comparable_shape_bodies(
        bodies=bodies, replacements={}, condition_ids=guards
    )
    # Trigger attributes belong to the focus concept, outside the rule's local parts.
    for identity, body in normalized.items():
        if not isinstance(body, RuleDefinition):
            continue
        rule = body.cardinality
        if rule is not None and not ShapeBindingPolicy.valid_rule(rule=rule, bodies=bodies):
            raise ValueError("Invalid expectation graph (invalid_rule_binding)")
        if rule is not None and rule.when:
            before, after = bodies[rule.focus], normalized[rule.focus]
            if not isinstance(before, ConceptDefinition) or not isinstance(
                after, ConceptDefinition
            ):
                raise ValueError("Expected rule focus concept")
            remapped = {
                old.id: new.id for old, new in zip(before.attributes, after.attributes, strict=True)
            }
            trigger = replace(rule.when, attribute=remapped[rule.when.attribute])
            rule = replace(rule, when=trigger)
        normalized[identity] = replace(
            body, cardinality=rule, constraints=_ordered(parts=body.constraints)
        )
    return {key: normalized_body(value) for key, value in normalized.items()}


def normalized_owner(*, body: DefinitionBody) -> DefinitionBody:
    """Compare local copies without discarding cross-definition condition IDs."""
    if isinstance(body, (ConceptDefinition, StructuredValueDefinition)):
        return normalized_body(
            LocalPartsPolicy.normalize_local_parts(body=_declarations(body=body))
        )
    return body
