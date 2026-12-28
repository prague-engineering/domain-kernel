"""Independent evidence, consumer and structural counterexamples."""

from dataclasses import replace

import pytest

import domain_kernel as dk
from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.scoring import grade, ratio, revised
from tests.unit.evaluation.test_policy import authorized
from tests.unit.evaluation.test_vocabulary import decision, model, vocabulary, workflow


def test_empty_cited_lines_do_not_discard_valid_neighbors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orders, "PROMISE", orders.PROMISE + b"\n\nAnother record.\n")
    task, out = orders.example(events=False)
    first = out.citations[0].location
    third = task.case.locate(pin=first.pin, line=3)
    citations = (*out.citations, ev.Citation(id="third", location=third))
    for line in (2, 4, 5):
        with pytest.raises(ValueError, match="Missing evidence line"):
            _ = task.case.locate(pin=first.pin, line=line)
        invalid = ev.Citation(id="absent", location=replace(first, line=line))
        report = grade(task, replace(out, citations=(*citations, invalid)))
        assert report.evidence.resolution == ratio(3, 4)
        assert report.evidence.complete == ratio(3, 3)


def test_support_three_distinct_denominators_and_evidence_inventories() -> None:
    task, out = orders.example(events=False)
    a, b = out.citations
    bad = ev.Citation(id="c", location=replace(a.location, line=5))
    order = out.emissions[0]
    number = order.claims[0]
    left, right = number.citations
    partial = replace(
        number, citations=(left, replace(right, role="received"), replace(left, citation="c"))
    )
    observed = replace(
        out,
        emissions=(replace(order, claims=(partial,)),),
        citations=(a, b, bad),
        parsed=(a.location,),
        issued=(b.location,),
        selected=(),
    )
    proof = grade(task, observed).evidence
    assert (proof.resolution, proof.support, proof.complete) == (
        ratio(2, 3),
        ratio(1, 3),
        ratio(0, 1),
    )
    assert set(proof.original) == {a.location, b.location}
    assert (proof.parsed, proof.issued, proof.selected) == (ratio(1, 2), ratio(1, 2), ratio(0, 2))
    fixed = replace(partial, citations=(*partial.citations, right))
    assert grade(
        task, replace(observed, emissions=(replace(order, claims=(fixed,)),))
    ).evidence.complete == ratio(1, 1)
    other = task.case.locate(pin=b.location.pin, line=2)
    fact = task.key.expectations.required[-1]
    groups = (
        replace(fact.witnesses[0], members=(a.location, other)),
        ev.WitnessGroup(id=ev.WitnessGroupId("other"), members=(b.location, other)),
    )
    key = replace(
        task.key.expectations,
        required=(*task.key.expectations.required[:-1], replace(fact, witnesses=groups)),
    )
    report = grade(
        revised(task, key=key), replace(out, emissions=(replace(order, claims=(number,)),))
    )
    assert report.evidence.support == ratio(2, 2)
    assert report.evidence.complete == ratio(0, 1)


def test_support_labels_and_negative_probes() -> None:
    task, out = orders.example(events=False)
    order = out.emissions[0]
    number, promise, receipt = order.claims

    def changed(fact: ev.Fact) -> ev.Report:
        item = replace(order, claims=(number, promise, replace(receipt, fact=fact)))
        return grade(task, replace(out, emissions=(item,)))

    actual = receipt.fact
    for fact, expected in (
        (
            replace(actual, value="12 May"),
            {ev.Error.CONTRADICTION, ev.Error.WRONG_DATE, ev.Error.COUNTEREXAMPLE},
        ),
        (replace(actual, role="commitment"), {ev.Error.WRONG_ROLE, ev.Error.FALSE_MERGE}),
        (replace(actual, subject="PO 72"), {ev.Error.FALSE_SPLIT, ev.Error.WRONG_JOIN}),
        (replace(actual, force="may"), {ev.Error.WRONG_FORCE}),
        (replace(actual, exception="if paid"), {ev.Error.CHANGED_EXCEPTION}),
    ):
        row = changed(fact)
        assert row.recall == ratio(2, 3)
        assert {i.error for i in row.issues}.issuperset(expected | {ev.Error.UNSUPPORTED})
        assert any(i.critical for i in row.issues)
    bound = ev.BoundCheck(probe=ev.ProbeId("limit"), name="order", conforming=1, near_miss=2)
    limited = revised(task, guide=replace(task.guide, bounds=(bound,)))
    for maximum, accepted in ((1, True), (2, False)):
        report = grade(limited, replace(out, emissions=(replace(order, maximum=maximum),)))
        result = next(p for p in report.probes if p.probe == bound.probe)
        assert (result.conforming, result.near_miss_rejected, result.passed) == (
            True,
            accepted,
            accepted,
        )


def test_support_inverse_and_join_require_endpoints_and_correct_order() -> None:
    task, out = orders.example(events=True)
    order, *_, link = out.emissions
    claim = order.claims[0]
    wrong = replace(
        order,
        id="different",
        claims=(replace(claim, fact=replace(claim.fact, subject="PO 72", value="PO 72")),),
    )
    for mistake in (
        replace(link, name="has_receipt"),
        replace(link, target=wrong.id),
        replace(link, target="missing"),
    ):
        report = grade(task, replace(out, emissions=(*out.emissions[:-1], wrong, mistake)))
        assert any(i.error == ev.Error.WRONG_JOIN and i.critical for i in report.issues)
        assert not report.complete
        assert not next(p for p in report.probes if p.probe.value == "same").passed
        assert report.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ratio(1, 2)
    _, other = orders.example(events=False)
    hybrid = grade(task, replace(out, emissions=(*other.emissions, out.emissions[2])))
    assert not hybrid.complete
    assert hybrid.recall != ratio(3, 3)


def test_support_approved_synonym_has_same_semantics_for_every_probe() -> None:
    task, out = orders.example(events=False)
    order = out.emissions[0]
    alias = replace(order.claims[2].fact, subject="Purchase order 27")
    m = task.guide.meanings
    guide = replace(task.guide, meanings=(m[0], replace(m[1], synonyms=(alias,)), m[2]))
    updated = replace(order, claims=(*order.claims[:2], replace(order.claims[2], fact=alias)))
    observed = replace(out, emissions=(updated,))
    assert not grade(task, observed).complete
    assert grade(revised(task, guide=guide), observed).complete


def _typed_emissions(
    *, bodies: dict[str, dk.DefinitionBody], claim: ev.Claim
) -> tuple[ev.Emission, ...]:
    return tuple(
        ev.Emission(
            id=name,
            name=name,
            kind=body.kind,
            claims=(replace(claim, part=name),),
            shape=ev.EmissionSlot(id=ev.SlotId(name), kind=body.kind, body=body),
        )
        for name, body in bodies.items()
    )


def _typed_answer(*, bodies: dict[str, dk.DefinitionBody]) -> tuple[ev.ScoringTask, ev.Observation]:
    task, out = orders.example(events=False)
    key = model(key=task.key.expectations, bodies=bodies)
    required = replace(key.required[0], ambiguities=())
    claim = out.emissions[0].claims[1]
    fact = replace(claim.fact, qualifications=required.qualifications)
    typed = revised(
        task,
        key=replace(key, required=(required,), probes=()),
        guide=ev.Guide(meanings=(ev.Meaning(observable=required.id, fact=fact),)),
        alternative="typed",
    )
    items = _typed_emissions(bodies=bodies, claim=replace(claim, fact=fact))
    return typed, replace(out, emissions=items)


def test_process_guard_uses_the_referenced_decision_copy() -> None:
    first, last = sorted((decision(), decision()), key=lambda d: d.conditions[0].id.value)
    for main, other in ((first, last), (last, first)):
        task, out = _typed_answer(
            bodies={
                "order": dk.ConceptDefinition(),
                "flow": workflow(exception=False, guard=main.conditions[0]),
                "alert": main,
                "confirm-alert": decision(),
            }
        )
        order, flow, alert, confirm = out.emissions
        assert alert.shape
        copy = replace(alert, id="copy", shape=replace(alert.shape, body=other))
        for items in ((*out.emissions, copy), (copy, *out.emissions)):
            report = grade(task, replace(out, emissions=items))
            assert report.counts(kind=dk.DefinitionKind.PROCESS).precision == ratio(1, 1)
            assert report.counts(kind=dk.DefinitionKind.BUSINESS_DECISION).precision == ratio(2, 3)
            assert report.recall == ratio(1, 1)
        unbound = grade(task, replace(out, emissions=(order, flow, copy, confirm)))
        assert unbound.counts(kind=dk.DefinitionKind.PROCESS).precision == ratio(0, 1)


def test_rejected_decision_cannot_supply_a_guard_for_an_unrelated_copy() -> None:
    main = decision()
    task, out = _typed_answer(
        bodies={
            "order": dk.ConceptDefinition(),
            "flow": workflow(exception=False, guard=main.conditions[0]),
            "alert": main,
            "confirm-alert": decision(),
        }
    )
    order, flow, alert, confirm = out.emissions
    assert alert.shape
    copy = replace(alert, id="copy", shape=replace(alert.shape, body=decision()))
    policy = ev.Policy(
        version="all",
        thresholds=(ev.Threshold(measure=ev.Measure.RECALL, minimum_bps=10000),),
    )
    for rejected in (
        replace(alert, claims=(replace(alert.claims[0], citations=()),)),
        replace(
            alert, shape=replace(alert.shape, body=replace(main, hit_policy=dk.HitPolicy.COLLECT))
        ),
    ):
        observed = replace(out, emissions=(order, flow, confirm, copy, rejected))
        report = ev.score(
            task=authorized(orders.reseal(task=task, observed=observed), policy),
            observation=observed,
            policy=policy,
        )
        assert report.recall == ratio(0, 1)
        assert report.counts(kind=dk.DefinitionKind.PROCESS).precision == ratio(0, 1)
        assert report.verdict == ev.Verdict.FAIL


def test_uncited_order_cannot_supply_local_attributes_for_an_unrelated_copy() -> None:
    task, out = _typed_answer(bodies=vocabulary())
    order, *rest = out.emissions
    assert order.shape
    copy = replace(order, id="copy", shape=replace(order.shape, body=vocabulary()["order"]))
    unsupported = replace(order, claims=(replace(order.claims[0], citations=()),))
    for items in ((unsupported, *rest, copy), (copy, *rest, unsupported)):
        report = grade(task, replace(out, emissions=items))
        assert report.counts(kind=dk.DefinitionKind.RULE).precision == ratio(0, 1)
        assert report.counts(kind=dk.DefinitionKind.SEMANTIC_LINK).precision == ratio(0, 1)
        assert report.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ratio(1, 1)
        assert report.recall == ratio(0, 1)


def test_shared_attribute_ids_must_mean_the_same_field_on_each_supported_copy() -> None:
    task, out = _typed_answer(bodies=vocabulary())
    order, *rest = out.emissions
    assert order.shape
    assert isinstance(order.shape.body, dk.ConceptDefinition)
    date, number = (a.id.value.encode() for a in order.shape.body.attributes)
    # Swap the local field IDs consistently, including the key on this copy only.
    original = replace(out, emissions=(order,)).serialize()
    exchanged = (
        original.replace(date, b"temporary").replace(number, date).replace(b"temporary", number)
    )
    conflicting = ev.Observation.deserialize(payload=exchanged).emissions[0]
    for duplicate, expected in ((order, ratio(1, 1)), (conflicting, ratio(0, 1))):
        copies = replace(out, emissions=(order, *rest, replace(duplicate, id="copy")))
        for first, last in ((b"aaa", b"zzz"), (b"zzz", b"aaa")):
            renamed = copies.serialize().replace(date, first).replace(number, last)
            report = grade(task, ev.Observation.deserialize(payload=renamed))
            assert report.counts(kind=dk.DefinitionKind.CONCEPT).precision == ratio(2, 3)
            assert report.counts(kind=dk.DefinitionKind.RULE).precision == expected
            assert report.counts(kind=dk.DefinitionKind.SEMANTIC_LINK).precision == expected
            assert report.recall == expected


def test_typed_edges_require_supported_endpoints_even_without_local_ids() -> None:
    task, out = _typed_answer(
        bodies={
            "order": dk.ConceptDefinition(),
            "supplier": dk.ConceptDefinition(),
            "supplied_by": vocabulary()["supplied_by"],
        }
    )
    order, supplier, edge = out.emissions
    unsupported = replace(supplier, claims=(replace(supplier.claims[0], citations=()),))
    for link in (edge, replace(edge, source=order.id, target=supplier.id)):
        good = grade(task, replace(out, emissions=(order, supplier, link)))
        bad = grade(task, replace(out, emissions=(order, unsupported, link)))
        assert good.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ratio(1, 1)
        assert bad.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ratio(0, 1)
        assert any(i.item == edge.id and i.error == ev.Error.WRONG_JOIN for i in bad.issues)


def test_support_typed_graph_key_quantity_predicate_process_decision_and_ontology() -> None:
    task, out = orders.example(events=False)
    key = model(key=task.key.expectations, bodies=vocabulary())
    claim = out.emissions[0].claims[1]
    fact = replace(claim.fact, qualifications=("unless cancelled",))
    deadline = ev.Fact(subject="PO 27", role="deadline", value="12 May")
    guide = ev.Guide(
        meanings=(ev.Meaning(observable=ev.ObservableId("promise"), fact=fact),),
        prohibitions=(ev.Prohibition(probe=key.probes[0].id, fact=deadline),),
    )
    typed = revised(task, key=key, guide=guide, alternative="typed")
    items = _typed_emissions(bodies=vocabulary(), claim=replace(claim, fact=fact))
    report = grade(typed, replace(out, emissions=items))
    assert report.unresolved  # The independent key also requires resolving a time zone.
    assert not report.complete
    assert report.recall == ratio(1, 1)
    unambiguous = replace(key, required=(replace(key.required[0], ambiguities=()),))
    assert grade(revised(typed, key=unambiguous), replace(out, emissions=items)).complete
    invented = ev.Emission(
        id="deadline",
        name="deadline",
        kind=ev.DetailKind.CLAUSE,
        claims=(replace(claim, fact=deadline),),
    )
    assert grade(typed, replace(out, emissions=(*items, invented))).probes[0].passed is False
    original = next(i for i in items if i.name == "order")
    duplicate = replace(
        original,
        id="copy",
        shape=ev.EmissionSlot(
            id=ev.SlotId("order"), kind=dk.DefinitionKind.CONCEPT, body=vocabulary()["order"]
        ),
    )
    for copies in ((*items, duplicate), (duplicate, *items)):
        actual = grade(typed, replace(out, emissions=copies))
        assert actual.recall == ratio(1, 1)
        assert actual.counts(kind=dk.DefinitionKind.CONCEPT).precision == ratio(2, 3)
    swapped = tuple(
        replace(i, source="supplier", target="order") if i.name == "supplied_by" else i
        for i in items
    )
    assert grade(typed, replace(out, emissions=swapped)).counts(
        kind=dk.DefinitionKind.RELATIONSHIP
    ).precision == ratio(0, 1)
    partial = grade(typed, replace(out, emissions=tuple(i for i in items if i.name != "supplier")))
    assert partial.counts(kind=dk.DefinitionKind.ACCEPTANCE_CHECK).precision == ratio(2, 2)
    assert partial.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ratio(0, 1)
    for name in ("order", "quantity", "typed", "flow", "alert", "module"):
        changed = tuple(replace(i, shape=None) if i.name == name else i for i in items)
        assert grade(typed, replace(out, emissions=changed)).recall == ratio(0, 1)


def test_support_no_unconnected_fact_or_mixed_partial_endpoints() -> None:
    task, out = orders.example(events=True)
    order, promise, receipt, first, last = out.emissions
    detached = grade(task, replace(out, emissions=(order, promise, receipt, first)))
    assert ev.ObservableId("receipt") in detached.missed
    assert detached.recall == ratio(1, 3)
    assert detached.supported == (promise.claims[0].fact,)
    # A relationship may only join the occurrence whose proof was actually submitted.
    decoy = replace(receipt, id="decoy", claims=(replace(receipt.claims[0], citations=()),))
    mixed = grade(
        task,
        replace(
            out, emissions=(order, promise, receipt, first, decoy, replace(last, source="decoy"))
        ),
    )
    assert ev.ObservableId("receipt") in mixed.missed


def test_support_required_atomic_clauses_and_constraints_have_separate_denominators() -> None:
    task, out = orders.example(events=False)
    key = task.key.expectations
    parts = key.alternatives[0].assignments
    slots = tuple(
        ev.EmissionSlot(
            id=ev.SlotId(part.role),
            kind=dk.DefinitionKind.RULE,
            body=dk.RuleDefinition(statement=f"Require {part.role}."),
        )
        for part in parts
    )
    alt = ev.Alternative(
        id=ev.AlternativeId("rules"),
        slots=slots,
        assignments=tuple(replace(part, slot=ev.SlotId(part.role)) for part in parts),
    )
    details = tuple(
        ev.Detail(
            alternative=alt.id,
            slot=s.id,
            kind=ev.DetailKind.CONSTRAINT if s.id.value == "number" else ev.DetailKind.CLAUSE,
        )
        for s in slots
    )
    updated = revised(
        task,
        key=replace(key, alternatives=(alt,)),
        guide=replace(task.guide, links=(), details=details),
        alternative="rules",
    )
    units = tuple(
        ev.Emission(
            name=c.part,
            id=c.part,
            kind=ev.DetailKind.CONSTRAINT if c.part == "number" else ev.DetailKind.CLAUSE,
            claims=(c,),
            shape=next(s for s in slots if s.id.value == c.part),
        )
        for c in out.emissions[0].claims
    )
    report = grade(updated, replace(out, emissions=units))
    assert report.complete
    assert report.counts(kind=ev.DetailKind.CLAUSE).recall == ratio(2, 2)
    assert report.counts(kind=ev.DetailKind.CONSTRAINT).recall == ratio(1, 1)
    assert report.counts(kind=dk.DefinitionKind.RULE).recall == ratio(0, 0)
