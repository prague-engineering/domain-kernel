"""Independent evidence, consumer and structural counterexamples."""

from dataclasses import replace

import domain_kernel as dk
from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.scoring import grade, ratio, revised
from tests.unit.evaluation.test_vocabulary import model, vocabulary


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
    items = tuple(
        ev.Emission(
            id=name,
            name=name,
            kind=body.kind,
            claims=(replace(claim, part=name, fact=fact),),
            shape=ev.EmissionSlot(id=ev.SlotId(name), kind=body.kind, body=body),
        )
        for name, body in vocabulary().items()
    )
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
