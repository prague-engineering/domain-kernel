"""Hand-authored modeling expectations, independent of discovery and extraction support."""

from __future__ import annotations

from dataclasses import replace
from typing import get_args

import pytest

import domain_kernel as dk
from domain_kernel import evaluation as ev
from domain_kernel.shared.domain.codecs.record_restoration import RecordRestoration
from tests.support.discovery.pipeline.conformance import closure
from tests.support.evaluation import digest

_ORDER = dk.DefinitionId(value="order")
_QUANTITY = dk.DefinitionId(value="quantity")
_SUPPLIER = dk.DefinitionId(value="supplier")


def workflow(*, exception: bool, guard: dk.Condition | None = None) -> dk.ProcessDefinition:
    buyer = dk.Role(name="buyer", meaning="Checks the shipping advice.")
    check = dk.Activity(
        name="check",
        roles=(buyer,),
        inputs=(_ORDER,),
        decision=dk.DefinitionId(value="alert") if guard else None,
    )
    start = dk.Event(name="received", kind=dk.EventKind.START)
    end = dk.Event(name="received-goods", kind=dk.EventKind.END)
    gateway = dk.Gateway(
        name="review", kind=dk.GatewayKind.EXCLUSIVE, direction=dk.GatewayDirection.SPLIT
    )
    missing = guard or dk.Condition(
        name="missing", expression="Supplier missing", description="The supplier is unknown."
    )
    activities = [check]
    flows = [dk.Flow(name="start", source=start, target=check)]
    if guard is not None:
        confirm = dk.Activity(name="confirm", decision=dk.DefinitionId(value="confirm-alert"))
        activities.append(confirm)
        flows.append(dk.Flow(name="consult", source=check, target=confirm))
    flows.extend(
        (
            dk.Flow(name="verify", source=activities[-1], target=gateway),
            dk.Flow(
                name="repeat",
                source=gateway,
                target=check,
                kind=dk.FlowKind.CONDITIONAL,
                condition=missing,
            ),
            dk.Flow(name="finish", source=gateway, target=end, kind=dk.FlowKind.DEFAULT),
        )
    )
    events = [start, end]
    if exception:
        failure = dk.Event(name="failure", kind=dk.EventKind.EXCEPTION)
        events.append(failure)
        flows.extend(
            (
                dk.Flow(name="failed", source=check, target=failure, kind=dk.FlowKind.EXCEPTION),
                dk.Flow(name="recover", source=failure, target=check),
            )
        )
    return dk.ProcessDefinition(
        roles=(buyer,),
        activities=activities,
        conditions=(missing,),
        events=events,
        gateways=(gateway,),
        flows=flows,
    )


def decision() -> dk.BusinessDecisionDefinition:
    late = dk.Condition(
        name="late", description="Check days.", expression="days > 0", input_ids=("days",)
    )
    return dk.BusinessDecisionDefinition(
        inputs=(
            dk.DecisionInput(
                id="days", name="Days", definition_id=_ORDER, data_type=dk.DataType.INTEGER
            ),
        ),
        outputs=(
            dk.DecisionOutput(
                id="alert", name="Alert", definition_id=_ORDER, data_type=dk.DataType.BOOLEAN
            ),
        ),
        conditions=(late,),
        hit_policy=dk.HitPolicy.FIRST,
        rules=(
            dk.DecisionRule(
                id="late",
                condition_ids=(late.id,),
                output_values=(("alert", dk.DecisionValue(value=True)),),
            ),
            dk.DecisionRule(
                id="fallback",
                condition_ids=(),
                output_values=(("alert", dk.DecisionValue(value=False)),),
            ),
        ),
    )


def vocabulary() -> dict[str, dk.DefinitionBody]:
    graph = closure()
    term = graph.documents[0].terms[0]
    number = dk.AttributeDefinition.string(name="number", required=True)
    date = dk.AttributeDefinition.string(name="promised")
    amount = dk.AttributeDefinition.decimal(name="amount", required=True)
    unit = dk.AttributeDefinition.value_set(
        name="unit", value_set=dk.DefinitionId(value="units"), required=True
    )
    member = dk.ValueSetMember(
        code=dk.BusinessCode(value="kg"),
        label=dk.LabelText(value="kg"),
        meaning=dk.MeaningText(value="Kilogram"),
        unit=dk.DefinitionId(value="kilogram"),
    )
    return {
        "order": dk.ConceptDefinition(
            attributes=(date, number),
            keys=(dk.KeyDefinition(name="identity", attributes=(number.id,)),),
        ),
        "supplier": dk.ConceptDefinition(),
        "quantity": dk.StructuredValueDefinition(
            attributes=(amount, unit),
            quantity=dk.QuantityBinding(magnitude=amount.id, unit=unit.id, quantity_kind=term),
        ),
        "kilogram": dk.UnitDefinition(symbol="kg", ontology_term=term),
        "units": dk.ValueSetDefinition(membership=dk.ValueSetMembership.CLOSED, members=(member,)),
        "supplied_by": dk.RelationshipDefinition(
            source_concept_id=_ORDER,
            target_concept_id=_SUPPLIER,
            cardinality=dk.RelationshipCardinality.many_to_one(),
        ),
        "rule": dk.RuleDefinition(
            statement="Require a supplier for order 27 unless cancelled.",
            cardinality=dk.CardinalityRule(
                focus=_ORDER,
                relationship=dk.DefinitionId(value="supplied_by"),
                minimum=dk.Count(value=1),
                when=dk.AttributeEquals(attribute=number.id, value="27"),
            ),
        ),
        "typed": dk.AcceptanceCheckDefinition(
            statement=dk.MeaningText(value="Check quantities."),
            requirement=dk.CheckRequirement.REQUIRED,
            predicate=dk.QuantityRequiredCheck(structure=_QUANTITY),
        ),
        "manual": dk.AcceptanceCheckDefinition(
            statement=dk.MeaningText(value="Ask the buyer about overrides."),
            requirement=dk.CheckRequirement.ADVISORY,
            predicate=dk.ManualCriterion(),
        ),
        "flow": workflow(exception=True),
        "alert": decision(),
        "link": dk.SemanticLinkDefinition(
            subject=dk.ModelTermReference(
                definition=_ORDER,
                entity_kind=dk.OntologyEntityKind.DATA_PROPERTY,
                local_path=("attributes", number.id.value),
            ),
            object=term,
            relation=dk.SemanticRelation.SEE_ALSO,
        ),
        "module": dk.OntologyModuleDefinition(ontology=graph),
    }


def model(*, key: ev.Expectations, bodies: dict[str, dk.DefinitionBody]) -> ev.Expectations:
    promise = replace(
        key.required[0],
        qualifications=("unless cancelled",),
        exclusions=("unconfirmed",),
        conflicts=("second estimate",),
        ambiguities=("time zone",),
        severity=ev.Severity.WARNING,
    )
    arm = ev.Alternative(
        id=ev.AlternativeId(value="typed"),
        slots=[
            ev.EmissionSlot(id=ev.SlotId(value=name), kind=body.kind, body=body)
            for name, body in bodies.items()
        ],
        assignments=[
            ev.Assignment(observable=promise.id, slot=ev.SlotId(value=name), role=name)
            for name in bodies
        ],
    )
    probe = ev.Probe(
        id=ev.ProbeId(value="limit"),
        kind=ev.ProbeKind.FORBID_ASSERTION,
        question=promise.question,
        detail="Do not infer a deadline.",
        roles=(promise.id,),
    )
    return ev.Expectations(
        required=[promise], alternatives=[arm], probes=[probe], rubric=key.rubric
    )


def test_all_kinds_and_generated_local_names(
    key: ev.Expectations, prepared: ev.PreparedCase
) -> None:
    bodies = vocabulary()
    assert {type(body) for body in bodies.values()} == set(
        get_args(RecordRestoration.expand_alias(hint=dk.DefinitionBody))
    )
    assert {body.kind for body in bodies.values()} == set(dk.DefinitionKind)
    first = model(key=key, bodies=bodies).bind(case=prepared)
    reopened = ev.BoundExpectations.deserialize(
        payload=first.serialize(), expected_hash=first.digest
    )
    assert reopened == first
    fact = reopened.expectations.required[0]
    assert fact.source_role == "promised"
    assert fact.model_role == "commitment"
    assert fact.qualifications == ("unless cancelled",)
    assert fact.exclusions == ("unconfirmed",)
    assert fact.conflicts == ("second estimate",)
    assert fact.ambiguities == ("time zone",)
    assert fact.severity is ev.Severity.WARNING
    assert reopened.expectations.probes[0].kind is ev.ProbeKind.FORBID_ASSERTION
    assert reopened.expectations.rubric == key.rubric
    original = bodies["order"]
    fresh = vocabulary()
    order = fresh["order"]
    assert isinstance(original, dk.ConceptDefinition)
    assert isinstance(order, dk.ConceptDefinition)
    assert original.attributes[0].id != order.attributes[0].id
    fresh["order"] = replace(order, attributes=tuple(reversed(order.attributes)))
    permuted = model(key=key, bodies=dict(reversed(fresh.items()))).bind(case=prepared)
    assert permuted.serialize() == first.serialize()
    restored = {item.id.value: item.body for item in reopened.expectations.alternatives[0].slots}
    owner, rule = restored["order"], restored["rule"]
    assert isinstance(owner, dk.ConceptDefinition)
    assert isinstance(rule, dk.RuleDefinition)
    assert rule.cardinality is not None
    assert rule.cardinality.when is not None
    assert rule.cardinality.when.attribute == owner.keys[0].attributes[0]


def changes(bodies: dict[str, dk.DefinitionBody]) -> dict[str, dk.DefinitionBody]:
    order, quantity, unit, units, relationship, rule, typed, manual, alert, link = (
        bodies[name]
        for name in (
            "order",
            "quantity",
            "kilogram",
            "units",
            "supplied_by",
            "rule",
            "typed",
            "manual",
            "alert",
            "link",
        )
    )
    assert isinstance(order, dk.ConceptDefinition)
    assert isinstance(quantity, dk.StructuredValueDefinition)
    assert isinstance(unit, dk.UnitDefinition)
    assert isinstance(units, dk.ValueSetDefinition)
    assert isinstance(relationship, dk.RelationshipDefinition)
    assert isinstance(rule, dk.RuleDefinition)
    assert isinstance(typed, dk.AcceptanceCheckDefinition)
    assert isinstance(manual, dk.AcceptanceCheckDefinition)
    assert isinstance(alert, dk.BusinessDecisionDefinition)
    assert isinstance(link, dk.SemanticLinkDefinition)
    return {
        "order": replace(order, keys=()),
        "quantity": replace(quantity, quantity=None),
        "kilogram": replace(unit, symbol="kilogram"),
        "units": replace(units, membership=dk.ValueSetMembership.OPEN),
        "supplied_by": replace(
            relationship,
            source_concept_id=_SUPPLIER,
            target_concept_id=_ORDER,
            cardinality=dk.RelationshipCardinality.one_to_many(),
        ),
        "rule": replace(rule, cardinality=None),
        "typed": replace(typed, predicate=dk.ManualCriterion()),
        "manual": replace(manual, requirement=dk.CheckRequirement.REQUIRED),
        "flow": workflow(exception=False),
        "alert": replace(alert, hit_policy=dk.HitPolicy.COLLECT),
        "link": replace(link, subject=link.object, object=link.subject),
        "module": dk.OntologyModuleDefinition(ontology=closure("mile")),
    }


def test_nested_changes_affect_grading_only(
    key: ev.Expectations, prepared: ev.PreparedCase
) -> None:
    bodies = vocabulary()
    mutations = changes(bodies)
    assert {body.kind for body in mutations.values()} == set(dk.DefinitionKind)
    for name, changed in mutations.items():
        scope = bodies
        if name == "supplied_by":
            # Compare directions without a rule that requires the original source.
            scope = {slot: bodies[slot] for slot in ("order", "supplier", "supplied_by")}
        if name in {"units", "module"}:
            diagnostic = "ontology_term_missing" if name == "module" else "quantity"
            with pytest.raises(ValueError, match=diagnostic):
                _ = model(key=key, bodies={**bodies, name: changed})
            # A different closure or open set can stand alone, outside the original quantity graph.
            scope = (
                {name: bodies[name]}
                if name == "module"
                else {slot: bodies[slot] for slot in ("units", "kilogram", "module")}
            )
        baseline = model(key=key, bodies=scope).bind(case=prepared)
        alternate = model(key=key, bodies={**scope, name: changed}).bind(case=prepared)
        assert alternate.digest != baseline.digest, name
        assert ev.BoundExpectations.deserialize(payload=alternate.serialize()) == alternate
        assert alternate.manifest(case=prepared).input_digest == prepared.input.digest


def test_ordered_decision_rows_have_an_independent_wire_vector(key: ev.Expectations) -> None:
    table = decision()
    bodies: dict[str, dk.DefinitionBody] = {"alert": table, "order": dk.ConceptDefinition()}
    initial = model(key=key, bodies=bodies)
    rows = (
        b'{"condition_ids":["part-0"],"evidence":[],"id":"late","output_values":[["alert",{"data_type":"boolean","lexical_value":"true"}]]}',
        b'{"condition_ids":[],"evidence":[],"id":"fallback","output_values":[["alert",{"data_type":"boolean","lexical_value":"false"}]]}',
    )
    assert b",".join(rows) in initial.serialize()
    reversed_bytes = initial.serialize().replace(b",".join(rows), b",".join(reversed(rows)))
    bodies["alert"] = replace(table, rules=tuple(reversed(table.rules)))
    updated = model(key=key, bodies=bodies)
    assert updated.serialize() == reversed_bytes
    assert updated.digest == digest(reversed_bytes)
    assert updated.digest != initial.digest


def test_shared_guard_keeps_its_decision_across_reopening(
    key: ev.Expectations, prepared: ev.PreparedCase
) -> None:
    def bind(*, selected: str) -> ev.BoundExpectations:
        tables = {"alert": decision(), "confirm-alert": decision()}
        guard = tables[selected].conditions[0]
        return model(
            key=key,
            bodies={
                **tables,
                "order": dk.ConceptDefinition(),
                "flow": workflow(exception=False, guard=guard),
            },
        ).bind(case=prepared)

    original = bind(selected="alert")
    other = bind(selected="confirm-alert")
    assert original.digest != other.digest
    assert original.serialize() == bind(selected="alert").serialize()
    for bound, selected in ((original, "alert"), (other, "confirm-alert")):
        reopened = ev.BoundExpectations.deserialize(payload=bound.serialize())
        slots = reopened.expectations.alternatives[0].slots
        process = next(slot.body for slot in slots if slot.id.value == "flow")
        assert isinstance(process, dk.ProcessDefinition)
        (guard,) = process.conditions
        assert [flow.condition_id for flow in process.flows if flow.condition_id] == [guard.id]
        tables = {
            slot.id.value: slot.body
            for slot in slots
            if isinstance(slot.body, dk.BusinessDecisionDefinition)
        }
        assert [name for name, table in tables.items() if guard in table.conditions] == [selected]
        assert tables[selected].rules[0].condition_ids == (guard.id,)
        assert reopened.manifest(case=prepared) == bound.manifest(case=prepared)


@pytest.mark.parametrize("ambiguous", [False, True], ids=["unbound", "ambiguous"])
def test_symbolic_guard_requires_one_matching_decision(
    key: ev.Expectations, *, ambiguous: bool
) -> None:
    table = decision()
    guard = (table if ambiguous else decision()).conditions[0]
    with pytest.raises(ValueError, match="unbound_condition"):
        _ = model(
            key=key,
            bodies={
                "order": dk.ConceptDefinition(),
                "alert": table,
                "confirm-alert": table,
                "flow": workflow(exception=False, guard=guard),
            },
        )


@pytest.mark.parametrize("conditional", [False, True], ids=["unconditional", "conditional"])
def test_rule_requires_its_relationship_source(key: ev.Expectations, *, conditional: bool) -> None:
    bodies = vocabulary()
    rule = bodies["rule"]
    assert isinstance(rule, dk.RuleDefinition)
    assert rule.cardinality is not None
    if not conditional:
        bodies["rule"] = replace(rule, cardinality=replace(rule.cardinality, when=None))
    bodies["supplied_by"] = changes(bodies)["supplied_by"]
    with pytest.raises(ValueError, match="invalid_rule_binding"):
        _ = model(key=key, bodies=bodies)


def test_rule_requires_a_compatible_trigger(key: ev.Expectations) -> None:
    bodies = vocabulary()
    rule = bodies["rule"]
    assert isinstance(rule, dk.RuleDefinition)
    assert rule.cardinality is not None
    assert rule.cardinality.when is not None
    trigger = replace(rule.cardinality.when, value=True)
    bodies["rule"] = replace(rule, cardinality=replace(rule.cardinality, when=trigger))
    with pytest.raises(ValueError, match="invalid_rule_binding"):
        _ = model(key=key, bodies=bodies)


@pytest.mark.parametrize(
    ("membership", "code", "valid"),
    [
        (dk.ValueSetMembership.CLOSED, "kg", True),
        (dk.ValueSetMembership.CLOSED, "unknown", False),
        (dk.ValueSetMembership.OPEN, "unknown", True),
    ],
)
def test_rule_respects_closed_and_open_vocabularies(
    key: ev.Expectations, membership: dk.ValueSetMembership, code: str, *, valid: bool
) -> None:
    bodies = vocabulary()
    order, rule, units = bodies["order"], bodies["rule"], bodies["units"]
    assert isinstance(order, dk.ConceptDefinition)
    assert isinstance(rule, dk.RuleDefinition)
    assert rule.cardinality is not None
    assert isinstance(units, dk.ValueSetDefinition)
    unit = dk.AttributeDefinition.value_set(name="unit", value_set=dk.DefinitionId(value="units"))
    bodies["order"] = replace(order, attributes=(*order.attributes, unit))
    del bodies["quantity"], bodies["typed"]
    bodies["units"] = replace(units, membership=membership)
    trigger = dk.AttributeEquals(attribute=unit.id, value=code)
    bodies["rule"] = replace(rule, cardinality=replace(rule.cardinality, when=trigger))
    if valid:
        result = model(key=key, bodies=bodies)
        assert ev.Expectations.deserialize(payload=result.serialize()) == result
    else:
        with pytest.raises(ValueError, match="invalid_rule_binding"):
            _ = model(key=key, bodies=bodies)


def _nested(*, order: tuple[str, str]) -> dict[str, dk.DefinitionBody]:
    constraints = tuple(
        dk.ConstraintDefinition(
            id=language,
            description=language,
            expression=language,
            language=dk.ConstraintLanguage.TEXT,
        )
        for language in order
    )
    terms = dk.Terminology(
        labels=tuple(
            dk.LocalizedLabel(text=dk.LabelText(value=code), language=dk.LanguageTag(value=code))
            for code in order
        ),
        descriptions=tuple(
            dk.LocalizedDescription(
                text=dk.MeaningText(value=code), language=dk.LanguageTag(value=code)
            )
            for code in order
        ),
    )
    attribute = dk.AttributeDefinition.string(
        name="date", constraints=constraints, terminology=terms
    )
    roles = tuple(dk.Role(name=name, meaning=name) for name in order)
    task = dk.Activity(name="agree", roles=roles)
    start = dk.Event(name="start", kind=dk.EventKind.START)
    end = dk.Event(name="end", kind=dk.EventKind.END)
    return {
        "attributes": dk.ConceptDefinition(attributes=(attribute,)),
        "terms": dk.ValueSetDefinition(
            membership=dk.ValueSetMembership.OPEN,
            members=(
                dk.ValueSetMember(
                    code=dk.BusinessCode(value="kg"),
                    label=dk.LabelText(value="kg"),
                    meaning=dk.MeaningText(value="Kilogram"),
                    terminology=terms,
                ),
            ),
        ),
        "rules": dk.RuleDefinition(statement="Require both", constraints=constraints),
        "roles": dk.ProcessDefinition(
            roles=roles,
            activities=(task,),
            events=(start, end),
            flows=(
                dk.Flow(name="first", source=start, target=task),
                dk.Flow(name="last", source=task, target=end),
            ),
        ),
    }


@pytest.mark.parametrize("name", ["attributes", "terms", "rules", "roles"])
def test_nested_set_permutations(
    key: ev.Expectations, prepared: ev.PreparedCase, name: str
) -> None:
    first = _nested(order=("en", "fr"))[name]
    second = _nested(order=("fr", "en"))[name]
    original = model(key=key, bodies={name: first}).bind(case=prepared)
    permuted = model(key=key, bodies={name: second}).bind(case=prepared)
    assert original.serialize() == permuted.serialize()
    assert original.digest == permuted.digest


def test_composite_key_field_order_is_significant(key: ev.Expectations) -> None:
    prefix = dk.AttributeDefinition.string(name="prefix", required=True)
    number = dk.AttributeDefinition.string(name="number", required=True)

    def identified(*, parts: tuple[dk.AttributeId, dk.AttributeId]) -> ev.Expectations:
        body = dk.ConceptDefinition(
            attributes=(prefix, number), keys=(dk.KeyDefinition(name="identity", attributes=parts),)
        )
        return model(key=key, bodies={"order": body})

    assert (
        identified(parts=(prefix.id, number.id)).digest
        != identified(parts=(number.id, prefix.id)).digest
    )


def test_slot_detaches_nested_restored_parts(
    key: ev.Expectations, prepared: ev.PreparedCase
) -> None:
    evidence: list[str] = []
    role = dk.Role.restore(
        id=dk.RoleId(value="role"),
        name="buyer",
        display_name="Buyer",
        meaning="Buyer",
        evidence=evidence,
    )
    task = dk.Activity(name="agree", roles=(role,))
    start = dk.Event(name="start", kind=dk.EventKind.START)
    end = dk.Event(name="end", kind=dk.EventKind.END)
    process = dk.ProcessDefinition(
        roles=(role,),
        activities=(task,),
        events=(start, end),
        flows=(
            dk.Flow(name="first", source=start, target=task),
            dk.Flow(name="last", source=task, target=end),
        ),
    )
    frozen = model(key=key, bodies={"process": process}).bind(case=prepared)
    before = frozen.serialize()
    reopened = ev.BoundExpectations.deserialize(payload=before)
    evidence.append("caller changed this")
    assert evidence == ["caller changed this"]
    assert frozen == reopened
    assert frozen.serialize() == before
    assert frozen.digest == digest(before)
