"""Independently counted stage, effort, uncertainty, and agreement controls."""

import json
from dataclasses import replace

import pytest

import domain_kernel as dk
from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.scoring import empty, grade, ratio, revised


def test_comparison_of_approved_alternatives_and_supported_extras() -> None:
    assert hasattr(ev, "compare_reports")
    task, out = orders.example(events=True)
    other, attrs = orders.example(events=False)
    passage = task.case.locate(pin=out.citations[1].location.pin, line=2)
    extra = ev.Fact(subject="PO 72", role="arrival", value="11 May")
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
                name="other", kind=ev.DetailKind.CLAUSE, part="date", fact=extra, evidence=proof
            ),
        ),
        out_of_profile=("outside",),
    )
    baseline = grade(revised(other, guide=guide), attrs)
    current = revised(task, guide=guide)
    unit = ev.Emission(
        id="x",
        name="other",
        kind=ev.DetailKind.CLAUSE,
        claims=(
            ev.Claim(
                fact=extra, part="date", citations=(ev.Reference(citation="c", role="received"),)
            ),
        ),
    )
    outside = replace(unit, id="outside", name="outside")
    for copies in (1, 2):
        inverse = replace(out.emissions[-1], name="has_receipt", source="o", target="r")
        emissions = (
            *out.emissions[:-1],
            inverse,
            outside,
            *(replace(unit, id=str(i)) for i in range(copies)),
        )
        observation = replace(
            out,
            emissions=emissions,
            citations=(*out.citations, ev.Citation(id="c", location=passage)),
        )
        after = grade(current, observation)
        assert after.recall == baseline.recall == ratio(3, 3)
        assert after.counts(kind=ev.DetailKind.CLAUSE).precision == ratio(1, copies)
        assert after.counts(kind=ev.DetailKind.CONSTRAINT).precision == ratio(0, 0)
        assert after.excluded == ("outside",)
        pair = ev.compare_reports(before=baseline, after=after)
        assert pair.agreement == ratio(3, 4)
        assert json.loads(pair.serialize())["agreement"] == {
            "numerator": 3,
            "denominator": 4,
            "reason": None,
        }
        assert ev.Comparison.deserialize(payload=pair.serialize()) == pair


def test_comparison_retains_failed_drafts_damage_unobserved_stages_and_critical_changes() -> None:
    task, out = orders.example(events=False)
    assert task.seal
    order = out.emissions[0]
    invalid = replace(order, id="junk", name="fiction")
    draft = grade(task, replace(out, emissions=(order, invalid)))
    admitted = grade(task, replace(out, stage=ev.Stage.ADMITTED))
    assert draft.counts(kind=dk.DefinitionKind.CONCEPT).precision == ratio(1, 2)
    assert any(i.error == ev.Error.FABRICATION for i in draft.issues)
    assert ev.compare_reports(before=draft, after=admitted).removed
    harmed = replace(
        out, stage=ev.Stage.REPAIRED, emissions=(replace(order, claims=order.claims[:2]),)
    )
    repair = grade(task, harmed)
    change = ev.compare_reports(before=admitted, after=repair)
    assert change.lost == (ev.ObservableId("receipt"),)
    assert change.critical_added
    review = grade(task, replace(out, stage=ev.Stage.REVIEWED))
    assert ev.compare_reports(before=repair, after=review).gained == change.lost
    reopen = grade(task, replace(harmed, stage=ev.Stage.REOPENED))
    assert ev.compare_reports(before=review, after=reopen).lost == change.lost
    nothing = grade(task, replace(out, emissions=()))
    assert ev.compare_reports(before=nothing, after=nothing).agreement == ratio(0, 0)
    assert ev.compare_reports(before=nothing, after=review).agreement == ratio(0, 3)
    missing = replace(out, delivery=ev.Delivery.MISSING, emissions=(), answers=(), citations=())
    failed = grade(task, missing)
    assert failed.recall == ratio(0, 3)
    assert set(failed.missed) == set(review.recovered)
    assert failed.counts(kind=dk.DefinitionKind.CONCEPT).precision.numerator is None
    optional = replace(
        task, seal=replace(task.seal, scope=replace(task.seal.scope, required=False))
    )
    unavailable = grade(optional, replace(missing, stage=ev.Stage.PENDING))
    assert unavailable.recall.denominator is None
    novel = grade(replace(task, seal=replace(task.seal, alternative=None)), out)
    for row in (failed, unavailable, novel):
        pair = ev.compare_reports(before=row, after=review)
        assert pair.agreement.numerator is None
        assert pair.agreement.denominator is None
        assert pair.gained is None
    for scope in (
        replace(task.seal.scope, profile="new"),
        replace(task.seal.scope, allowance="new"),
    ):
        other = grade(replace(task, seal=replace(task.seal, scope=scope)), out)
        with pytest.raises(ValueError, match="Incompatible"):
            _ = ev.compare_reports(before=review, after=other)


def test_stage_error_deltas_ignore_local_ids_but_preserve_occurrences() -> None:
    task, out = orders.example(events=False)
    order = out.emissions[0]
    number, promise, receipt = order.claims
    wrong = replace(receipt, fact=replace(receipt.fact, value="16 May"))
    original = replace(order, claims=(number, promise, wrong))
    renamed = replace(original, id="alternate")
    draft = grade(task, replace(out, emissions=(original,)))
    repaired = replace(out, stage=ev.Stage.REPAIRED)
    same = grade(task, replace(repaired, emissions=(renamed,)))
    unchanged = ev.compare_reports(before=draft, after=same)
    assert unchanged.added == unchanged.removed == ()
    assert unchanged.critical_added == unchanged.critical_removed == ()
    duplicate = replace(renamed, id="a-copy")
    doubled = grade(task, replace(repaired, emissions=(renamed, duplicate)))
    added = ev.compare_reports(before=same, after=doubled)
    assert not added.removed
    assert tuple(issue.error for issue in added.critical_added) == (
        ev.Error.CONTRADICTION,
        ev.Error.UNSUPPORTED,
        ev.Error.WRONG_DATE,
    )
    assert {issue.item for issue in added.critical_added} == {duplicate.id}
    fixed = ev.compare_reports(before=same, after=grade(task, repaired))
    assert {i.item for i in fixed.critical_removed if i.origin == ev.IssueOrigin.EMISSION} == {
        renamed.id
    }
    changed = replace(wrong, fact=replace(wrong.fact, value="17 May"))
    reused = replace(original, claims=(number, promise, changed))
    different = grade(task, replace(repaired, emissions=(reused,)))
    delta = ev.compare_reports(before=draft, after=different)
    assert delta.critical_added
    assert delta.critical_removed


def test_comparison_agreement_is_independent_of_correctness() -> None:
    task, out = orders.example(events=False)
    key = task.key.expectations
    arm = key.alternatives[0]
    key = replace(
        key,
        required=key.required[:2],
        alternatives=(
            replace(
                arm,
                assignments=tuple(a for a in arm.assignments if a.observable.value != "same-order"),
            ),
        ),
    )
    task = revised(task, key=key, guide=ev.Guide(meanings=task.guide.meanings[:2]))
    item = out.emissions[0]
    partial = replace(item, claims=(item.claims[1],))
    for units in ((partial,), (partial, replace(partial, id="other", name="fabrication"))):
        a, b = (
            grade(task, replace(out, emissions=units, blind_id=blind))
            for blind in ("first", "second")
        )
        assert a.recall == b.recall == ratio(1, 2)
        assert ev.compare_reports(before=a, after=b).agreement == ratio(1, 1)
        if len(units) > 1:
            assert all(any(i.error == ev.Error.UNSUPPORTED for i in r.issues) for r in (a, b))


def test_comparison_negative_key() -> None:
    task, out = orders.example(events=False)
    report = grade(
        empty(task),
        replace(out, delivery=ev.Delivery.ABSTAINED, emissions=(), answers=(), citations=()),
    )
    assert report.recall == ratio(0, 0)
    assert report.questions.appropriate == ratio(1, 1)
    assert report.questions.wrongful == ratio(0, 0)
    assert report.questions.errors == ratio(0, 0)


def test_comparison_uncertainty_and_conflict_references() -> None:
    task, out = orders.example(events=False)
    inputs = task.case.input
    qs = (
        task.case.case.questions[0],
        *(ev.CaseQuestion(id=dk.QuestionId(f"q{i}"), text=f"Question {i}") for i in range(2, 6)),
    )
    prepared = ev.PreparedCase(
        case=replace(task.case.case, questions=qs),
        input=replace(inputs, questions=tuple(q.text for q in qs)),
    )
    a, b = out.citations
    conflicts = tuple(
        ev.Conflict(
            id=name,
            question=orders.QUESTION,
            first=a.location,
            second=b.location,
            precedence="newer source",
        )
        for name in ("known", "missed")
    )
    task = revised(
        task,
        case=prepared,
        guide=replace(task.guide, unanswerable=(qs[3].id, qs[4].id), conflicts=conflicts),
    )
    good = ev.Alert(conflict="known", citations=("a", "b"))
    bad = ev.Alert(conflict="missed", citations=("a",), precedence="guess")
    answers = tuple(
        ev.Answer(
            question=q.id,
            delivery=ev.Delivery.ABSTAINED if i in (2, 3) else ev.Delivery.DELIVERED,
            alerts=(good, bad) if i == 0 else (),
        )
        for i, q in enumerate(qs)
    )
    observation = replace(out, input_digest=prepared.input.digest, answers=answers)
    row = grade(task, observation).questions
    assert (row.appropriate, row.wrongful, row.errors) == (ratio(1, 2), ratio(1, 3), ratio(1, 3))
    assert row.detection == row.alerts == ratio(1, 2)
    fixed = replace(answers[0], alerts=(good, replace(bad, precedence="newer source")))
    assert grade(
        task, replace(observation, answers=(fixed, *answers[1:]))
    ).questions.detection == ratio(2, 2)


def test_comparison_assignment_coverage_usage_failures_and_replay() -> None:
    task, out = orders.example(events=False)
    assert task.seal
    usage = ev.Usage(
        elapsed_ms=480000,
        review_ms=480000,
        paused_ms=180000,
        tokens=50,
        cached_tokens=4,
        cost_micros=100,
        currency="EUR",
    )
    ok = grade(task, replace(out, usage=usage))
    fail = replace(
        out,
        blind_id="failed",
        emissions=(),
        answers=(),
        citations=(),
        delivery=ev.Delivery.MISSING,
        usage=ev.Usage(
            failure="timeout", review_ms=60000, paused_ms=0, cost_micros=7, currency="EUR"
        ),
        unsupported=(dk.DefinitionKind.PROCESS,),
    )
    second = revised(
        task, case=replace(task.case, case=replace(task.case.case, family=ev.FamilyId("family-2")))
    )
    failed = grade(second, fail)
    scope = replace(task.seal.scope, replay_of=task.seal.scope.trial, trial="replay")
    replay = grade(
        replace(task, seal=replace(task.seal, scope=scope)), replace(out, blind_id="replayed")
    )
    specialist = grade(
        revised(
            task, case=replace(task.case, case=replace(task.case.case, track=ev.Track.SPECIALIST))
        ),
        out,
    )
    for reports in ((ok, failed), (ok, failed, replay, specialist)):
        summary = ev.summarize(assigned=tuple(r.seal for r in reports), reports=reports)
        row = next(t for t in summary.tracks if t.track == ev.Track.COMMON)
        assert row.usable == row.coverage == ratio(1, 2)
        assert row.trials == 1
        assert row.reviewer_minutes == ratio(6, 1)
        assert row.elapsed_ms.total == usage.elapsed_ms
        assert row.tokens.total == usage.tokens
        assert row.cached_tokens.total == usage.cached_tokens
        assert row.tokens.missing == ("failed",)
        assert [(m.currency, m.cost_micros, m.failed_micros) for m in row.costs] == [
            ("EUR", 107, 7)
        ]
        assert row.failed == ("failed",)
        assert ev.Summary.deserialize(payload=summary.serialize()) == summary
    with pytest.raises(ValueError, match="assignment"):
        _ = ev.summarize(assigned=(ok.seal, failed.seal), reports=(ok,))


def test_comparison_never_pools_ineligible_cases_and_retains_question_scope() -> None:
    task, out = orders.example(events=False)
    assert task.seal
    original = grade(task, out)
    assert original.question_ids == (orders.QUESTION,)
    for case in (
        replace(task.case.case, family=ev.FamilyId("unrelated")),
        replace(task.case.case, track=ev.Track.SPECIALIST),
    ):
        other = grade(revised(task, case=replace(task.case, case=case)), out)
        with pytest.raises(ValueError, match="Incompatible"):
            _ = ev.compare_reports(before=original, after=other)
    blank = grade(task, replace(out, emissions=()))
    pair = ev.compare_reports(before=original, after=blank)
    assert pair.critical_lost == original.recovered
    assert pair.critical_gained == ()
    assert blank.questions.errors == ratio(1, 1)
    assert blank.questions.wrongful == ratio(0, 1)
