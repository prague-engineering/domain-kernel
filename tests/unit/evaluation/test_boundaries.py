"""Cross-check labels, missing evidence and question provenance."""

from dataclasses import replace

import pytest

import domain_kernel as dk
from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.scoring import empty, grade, ratio, revised


def test_forbidden_assertion_and_uncertainty_are_distinct_checks() -> None:
    task, out = orders.example(events=False)
    negative = empty(task)
    probes = tuple(
        ev.Probe(id=ev.ProbeId(name), question=orders.QUESTION, kind=kind, detail=name)
        for name, kind in (
            ("invented", ev.ProbeKind.FORBID_ASSERTION),
            ("unknown", ev.ProbeKind.REQUIRE_UNCERTAINTY),
        )
    )
    negative = revised(negative, key=replace(negative.key.expectations, probes=probes))
    blank = replace(out, emissions=(), answers=(), citations=())
    honest = replace(blank, delivery=ev.Delivery.ABSTAINED)
    for observed, expected in (
        (out, [False, False]),
        (blank, [True, False]),
        (honest, [True, True]),
    ):
        report = grade(negative, observed)
        assert [p.passed for p in report.probes] == expected
        assert report.recall == ratio(0, 0)
        assert report.complete == all(expected)


def test_unknown_sets_do_not_satisfy_structural_thresholds() -> None:
    task, out = orders.example(events=False)
    assert task.seal
    policy = ev.Policy(
        version="rel",
        thresholds=[
            ev.Threshold(
                kind=dk.DefinitionKind.RELATIONSHIP, measure=ev.Measure.SLOT_RECALL, minimum_bps=1
            )
        ],
    )
    pinned = replace(task, seal=replace(task.seal, policy_digest=policy.digest))
    assert ev.score(task=pinned, observation=out, policy=policy).verdict == ev.Verdict.INCOMPLETE
    other = replace(policy, required_probes=(ev.ProbeId("missing"),))
    with pytest.raises(ValueError, match="Unknown required"):
        _ = ev.score(
            task=replace(task, seal=replace(task.seal, policy_digest=other.digest)),
            observation=out,
            policy=other,
        )
    with pytest.raises(ValueError, match="tolerance"):
        _ = replace(policy.thresholds[0], tolerance_bps=2)
    with pytest.raises(ValueError, match="unit kind"):
        _ = replace(policy.thresholds[0], kind=None)
    with pytest.raises(ValueError, match="both counts"):
        _ = ev.Ratio(numerator=0, denominator=None)
    with pytest.raises(ValueError, match="Negative"):
        _ = ratio(-1, 2)


def test_each_inventory_loss_is_independent() -> None:
    task, out = orders.example(events=False)
    both = tuple(c.location for c in out.citations)
    full = replace(out, parsed=both, issued=both, selected=both)
    for name, changed in (
        ("parsed", replace(full, parsed=both[:1])),
        ("issued", replace(full, issued=both[:1])),
        ("selected", replace(full, selected=both[:1])),
    ):
        measured = grade(task, changed).evidence
        assert (measured.parsed, measured.issued, measured.selected) == tuple(
            ratio(1 if field == name else 2, 2) for field in ("parsed", "issued", "selected")
        )
    assert grade(task, out).evidence.issued.numerator is None


def test_incompatible_money_missing_telemetry_and_invalid_measurements() -> None:
    task, out = orders.example(events=False)
    first, second = (
        grade(
            task,
            replace(out, blind_id=currency, usage=ev.Usage(cost_micros=100, currency=currency)),
        )
        for currency in ("USD", "EUR")
    )
    summary = ev.summarize(assigned=(first.seal, second.seal), reports=(second, first))
    row = summary.tracks[0]
    assert [(m.currency, m.cost_micros) for m in row.costs] == [("EUR", 100), ("USD", 100)]
    assert row.reviewer_minutes.numerator is None
    with pytest.raises(ValueError, match="pause"):
        _ = ev.Usage(review_ms=111, paused_ms=112)
    with pytest.raises(ValueError, match="currency"):
        _ = ev.Usage(cost_micros=3)
    with pytest.raises(ValueError, match="cached"):
        _ = ev.Usage(tokens=100, cached_tokens=110)
    with pytest.raises(ValueError, match="Negative"):
        _ = ev.Usage(elapsed_ms=-1)


def test_answered_error_includes_falsehood_and_abstention_cannot_collect_credit() -> None:
    task, out = orders.example(events=False)
    fake = replace(out.emissions[0], id="bad", name="fabricated")
    report = grade(task, replace(out, emissions=(*out.emissions, fake)))
    assert report.questions.errors == ratio(1, 1)
    conflicting = replace(out, answers=(replace(out.answers[0], delivery=ev.Delivery.ABSTAINED),))
    contradiction = grade(task, conflicting)
    assert contradiction.questions.wrongful == ratio(1, 1)
    assert not contradiction.complete
    assert any(i.critical and i.error == ev.Error.CONTRADICTION for i in contradiction.issues)


def test_pending_mapping_is_unknown_for_every_measure() -> None:
    task, out = orders.example(events=False)
    assert task.seal
    review = ev.Review(
        id="map",
        observable=None,
        group=None,
        source=out.citations[0].location,
        purpose=ev.Purpose.MAPPING,
    )
    policy = ev.Policy(
        version="full",
        thresholds=[
            ev.Threshold(
                measure=ev.Measure.SLOT_RECALL, kind=dk.DefinitionKind.CONCEPT, minimum_bps=10000
            )
        ],
    )
    for choice in ev.Selection:
        key = task.key.expectations
        new = revised(task, key=replace(key, rubric=replace(key.rubric, selection=choice)))
        assert new.seal
        candidate = replace(
            new, seal=replace(new.seal, reviews=(review,), policy_digest=policy.digest)
        )
        row = ev.score(task=candidate, observation=out, policy=policy)
        assert row.verdict == ev.Verdict.INCOMPLETE
        assert row.supported is None
        assert row.counts(kind=dk.DefinitionKind.CONCEPT).recall.numerator is None
        assert ev.compare_reports(before=row, after=row).agreement.numerator is None


def test_missing_identity_is_a_veto_without_inventing_a_merge_or_split() -> None:
    task, out = orders.example(events=False)
    item = out.emissions[0]
    missing = replace(out, emissions=(replace(item, claims=item.claims[1:]),))
    task = orders.reseal(task=task, observed=missing)
    assert task.seal
    policy = ev.Policy(
        version="half", thresholds=(ev.Threshold(measure=ev.Measure.RECALL, minimum_bps=5000),)
    )
    report = ev.score(
        task=replace(task, seal=replace(task.seal, policy_digest=policy.digest)),
        observation=missing,
        policy=policy,
    )
    assert report.recall == ratio(2, 3)
    assert report.verdict == ev.Verdict.FAIL
    absent = grade(task, replace(out, emissions=()))
    assert not {ev.Error.FALSE_MERGE, ev.Error.FALSE_SPLIT}.intersection(
        i.error for i in absent.issues
    )
    parts = (
        replace(item, id="o1", claims=item.claims[:2]),
        replace(item, id="o2", claims=item.claims[2:]),
    )
    split = grade(task, replace(out, emissions=parts))
    assert split.recall != ratio(3, 3)
    assert any(i.error == ev.Error.FALSE_SPLIT for i in split.issues)


def test_scoped_negative_check_ignores_facts_from_another_question() -> None:
    task, out = orders.example(events=False)
    q = ev.CaseQuestion(id=dk.QuestionId("q2"), text="Who approved it?")
    prepared = ev.PreparedCase(
        case=replace(task.case.case, questions=(*task.case.case.questions, q)),
        input=replace(task.case.input, questions=(*task.case.input.questions, q.text)),
    )
    probe = ev.Probe(
        id=ev.ProbeId("no-approval"),
        question=q.id,
        kind=ev.ProbeKind.FORBID_ASSERTION,
        detail="No approver given",
    )
    key = replace(task.key.expectations, probes=(*task.key.expectations.probes, probe))
    scoped = revised(task, key=key, case=prepared, guide=replace(task.guide, unanswerable=(q.id,)))
    answer = ev.Answer(question=q.id, delivery=ev.Delivery.ABSTAINED)
    result = grade(
        scoped, replace(out, input_digest=prepared.input.digest, answers=(*out.answers, answer))
    )
    assert result.complete
    assert result.questions.appropriate == ratio(1, 1)


def test_extra_links_and_independent_cases_in_one_family() -> None:
    task, out = orders.example(events=True)
    order = out.emissions[0]
    extra = ev.Fact(subject="PO 72", role="arrival", value="11 May")
    passage = task.case.locate(pin=out.citations[1].location.pin, line=2)
    proof = replace(
        task.key.expectations.required[1],
        id=ev.ObservableId("other"),
        meaning="11 May",
        witnesses=(ev.WitnessGroup(id=ev.WitnessGroupId("72"), members=(passage,)),),
    )
    guide = replace(
        task.guide,
        extras=(
            ev.Extra(
                name="other",
                kind=dk.DefinitionKind.RELATIONSHIP,
                part="date",
                fact=extra,
                evidence=proof,
            ),
        ),
    )
    link = ev.Emission(
        id="x",
        name="other",
        kind=dk.DefinitionKind.RELATIONSHIP,
        source="absent",
        target=order.id,
        claims=(
            ev.Claim(
                fact=extra, part="date", citations=(ev.Reference(citation="c", role="received"),)
            ),
        ),
    )
    report = grade(
        revised(task, guide=guide),
        replace(
            out,
            emissions=(*out.emissions, link),
            citations=(*out.citations, ev.Citation(id="c", location=passage)),
        ),
    )
    assert report.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ratio(2, 3)
    assert report.supported is not None
    assert extra not in report.supported
    usage = ev.Usage(review_ms=60000, paused_ms=0)
    first = grade(task, replace(out, usage=usage))
    sibling = replace(task.case.case, id=ev.CaseId("other"), ancestry=(task.case.case.id,))
    second = grade(
        revised(task, case=replace(task.case, case=sibling)),
        replace(out, usage=usage, blind_id="second"),
    )
    totals = ev.summarize(assigned=(first.seal, second.seal), reports=(first, second)).tracks[0]
    assert totals.usable == ratio(1, 1)
    assert totals.reviewer_minutes == ratio(2, 2)
    half = grade(task, replace(out, usage=replace(usage, review_ms=30000)))
    partial = ev.summarize(assigned=(half.seal, second.seal), reports=(half, second)).tracks[0]
    assert (partial.usable_cases, partial.active_ms.total) == (2, 90000)
    assert partial.reviewer_minutes == ratio(3, 4)


def test_profile_excludes_only_citations_exclusive_to_the_outside_unit() -> None:
    task, out = orders.example(events=False)
    bad = ev.Citation(id="absent", location=replace(out.citations[0].location, line=9))
    claim = out.emissions[0].claims[1]
    ref = ev.Reference(citation=bad.id, role="promised")
    extra = replace(
        out.emissions[0],
        name="outside",
        id="x",
        claims=(replace(claim, citations=(*claim.citations, ref)),),
    )
    updated = replace(out, citations=(*out.citations, bad), emissions=(*out.emissions, extra))
    scoped = revised(task, guide=replace(task.guide, out_of_profile=("outside",)))
    measured = grade(scoped, updated).evidence
    assert measured.resolution == ratio(2, 3)
    assert measured.in_scope_resolution == ratio(2, 2)


def test_probe_errors_do_not_depend_on_the_name_of_an_occurrence() -> None:
    task, out = orders.example(events=False)
    check = ev.BoundCheck(probe=ev.ProbeId("limit"), name="order", conforming=1, near_miss=2)
    scoped = revised(task, guide=replace(task.guide, bounds=(check,)))
    for identity in ("o", "limit"):
        observed = replace(out, emissions=(replace(out.emissions[0], id=identity, maximum=2),))
        result = grade(scoped, observed)
        assert result.questions.errors == ratio(1, 1)


def test_shared_emission_preserves_question_per_claim() -> None:
    task, out = orders.example(events=False)
    q = ev.CaseQuestion(id=dk.QuestionId("q2"), text="When did it arrive?")
    prepared = ev.PreparedCase(
        case=replace(task.case.case, questions=(*task.case.case.questions, q)),
        input=replace(task.case.input, questions=(*task.case.input.questions, q.text)),
    )
    probe = ev.Probe(
        id=ev.ProbeId("no-promise"),
        question=q.id,
        kind=ev.ProbeKind.FORBID_ASSERTION,
        detail="Do not assert the promise as arrival",
    )
    key = task.key.expectations
    required = tuple(
        replace(o, question=q.id) if o.id.value == "receipt" else o for o in key.required
    )
    item = out.emissions[0]
    number, promise, receipt = item.claims
    restriction = ev.Prohibition(probe=probe.id, fact=promise.fact)
    scoped = revised(
        task,
        key=replace(key, required=required, probes=(probe,)),
        guide=replace(task.guide, prohibitions=(restriction,)),
        case=prepared,
    )
    current = replace(
        out,
        input_digest=prepared.input.digest,
        answers=(*out.answers, ev.Answer(question=q.id, delivery=ev.Delivery.DELIVERED)),
    )
    assert grade(scoped, current).complete
    wrong = replace(receipt, fact=replace(receipt.fact, value="11 May"))
    error = grade(
        scoped, replace(current, emissions=(replace(item, claims=(number, promise, wrong)),))
    )
    assert error.questions.errors == ratio(1, 2)
    forbidden = replace(receipt, fact=promise.fact)
    veto = grade(
        scoped, replace(current, emissions=(replace(item, claims=(number, promise, forbidden)),))
    )
    assert veto.probes[0].passed is False
    assert veto.questions.errors == ratio(1, 2)


def test_wrong_typed_copy_cannot_replace_the_valid_graph_owner() -> None:
    task, out = orders.example(events=False)
    key = task.key.expectations
    slot = key.alternatives[0].slots[0]
    plain = replace(slot, body=dk.ConceptDefinition())
    detailed = replace(
        slot,
        body=dk.ConceptDefinition(attributes=(dk.AttributeDefinition.string(name="promised"),)),
    )
    for good, bad in ((detailed, plain), (plain, detailed)):
        alt = replace(key.alternatives[0], slots=(good,))
        typed = revised(
            task, key=replace(key, alternatives=(alt,)), guide=replace(task.guide, links=())
        )
        right = replace(out.emissions[0], shape=good)
        wrong = replace(right, id="wrong", shape=bad)
        for items in ((right, wrong), (wrong, right)):
            result = grade(typed, replace(out, emissions=items))
            assert result.recall == ratio(3, 3)
            assert result.counts(kind=dk.DefinitionKind.CONCEPT).precision == ratio(1, 2)
            assert all(i.item == "wrong" for i in result.issues)
            assert ev.Error.DUPLICATE not in {i.error for i in result.issues}


def test_forbidden_receipt_bounds_include_incident_links_in_either_direction() -> None:
    task, out = orders.example(events=True)
    *concepts, promise, receipt = out.emissions
    bounded = replace(receipt, minimum=1, maximum=1)
    inverse = replace(bounded, name="has_receipt", source="o", target="r")
    for link, allowed in ((receipt, True), (bounded, False), (inverse, False)):
        items = (*concepts, replace(promise, minimum=1, maximum=1), link)
        report = grade(task, replace(out, emissions=items))
        assert report.recall == ratio(3, 3)
        assert next(p.passed for p in report.probes if p.probe.value == "limit") is allowed
        assert report.complete is allowed


def test_bounds_use_the_selected_direction_and_every_copy() -> None:
    task, out = orders.example(events=True)
    check = ev.BoundCheck(probe=ev.ProbeId("limit"), name="received_for", conforming=1, near_miss=2)
    task = revised(task, guide=replace(task.guide, bounds=(check,)))
    edge = replace(out.emissions[-1], maximum=1)
    inverse = replace(edge, name="has_receipt", source="o", target="r")
    for links, expected in (
        ((edge,), True),
        ((inverse,), True),
        ((edge, replace(inverse, id="bad", maximum=2)), False),
    ):
        result = grade(task, replace(out, emissions=(*out.emissions[:-1], *links)))
        assert next(p.passed for p in result.probes if p.probe == check.probe) == expected
