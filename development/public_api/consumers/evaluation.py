"""Prepare the synthetic orders-07 case in the provider-free core installation."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from hashlib import sha256
from typing import assert_type

import domain_kernel as dk
from domain_kernel import evaluation

PROMISE = b"PO 27 promises delivery on 12 May."
RECEIPTS = b"PO 27 arrived on 15 May.\nPO 72 arrived on 11 May."
QUESTION = dk.QuestionId(value="q1")


def source(*, name: str, content: bytes, license_name: str) -> evaluation.CaseSource:
    """Name an author-owned revision and record its descriptive permissions."""
    return evaluation.CaseSource(
        pin=evaluation.SourcePin(
            source=dk.SourceId(value=name),
            revision=dk.SourceRevisionId(value="sha256:" + sha256(content).hexdigest()),
        ),
        rights="synthetic " + name,
        license=license_name,
        permissions=("read", "cite"),
    )


def order_case() -> evaluation.EvaluationCase:
    """Keep provenance outside the request."""
    return evaluation.EvaluationCase(
        id=evaluation.CaseId(value="delivery-dates"),
        family=evaluation.FamilyId(value="orders-07"),
        ancestry=(),
        split=evaluation.Split.DEVELOPMENT,
        track=evaluation.Track.COMMON,
        sources=(
            source(name="a", content=PROMISE, license_name="CC0"),
            source(name="b", content=RECEIPTS, license_name="CC-BY"),
        ),
        parser=evaluation.Parser(),
        questions=(
            evaluation.CaseQuestion(
                id=QUESTION, text="Which dates can a buyer compare for one order?"
            ),
        ),
        context=("PO means purchase order.",),
    )


def alternative(
    *,
    name: str,
    concepts: tuple[str, ...],
    relationships: tuple[str, ...],
    parts: tuple[tuple[str, str, str], ...],
) -> evaluation.Alternative:
    """Assign the same facts to the complete set of parts in one representation."""
    return evaluation.Alternative(
        id=evaluation.AlternativeId(value=name),
        slots=tuple(
            evaluation.EmissionSlot(id=evaluation.SlotId(value=part), kind=kind)
            for kind, names in (
                (dk.DefinitionKind.CONCEPT, concepts),
                (dk.DefinitionKind.RELATIONSHIP, relationships),
            )
            for part in names
        ),
        assignments=tuple(
            evaluation.Assignment(
                observable=evaluation.ObservableId(value=fact),
                slot=evaluation.SlotId(value=part),
                role=role,
            )
            for fact, part, role in parts
        ),
    )


def answers(*, prepared: evaluation.PreparedCase) -> evaluation.Expectations:
    """Declare one inventory, common checks and two complete alternatives."""
    a, b = prepared.case.sources
    promise = prepared.locate(pin=a.pin, line=1)
    receipt = prepared.locate(pin=b.pin, line=1)
    facts = (
        ("promise", "12 May", "promised", "commitment", (promise,)),
        ("receipt", "15 May", "received", "arrival", (receipt,)),
        ("same-order", "PO 27", "order number", "identity", (promise, receipt)),
    )
    pair = (evaluation.ObservableId(value="promise"), evaluation.ObservableId(value="receipt"))
    checks = (
        (
            "different",
            evaluation.ProbeKind.MUST_DIFFER,
            "Promise and arrival have distinct meanings.",
            pair,
        ),
        ("same", evaluation.ProbeKind.MUST_CO_REFER, "Both concern PO 27.", pair),
        ("join", evaluation.ProbeKind.FORBID_JOIN, "Do not associate PO 72 with PO 27.", pair),
        ("equal", evaluation.ProbeKind.FORBID_EQUALITY, "Do not equate the dates.", pair),
        (
            "limit",
            evaluation.ProbeKind.FORBID_CARDINALITY,
            "Do not require exactly one receipt.",
            (pair[1],),
        ),
    )
    return evaluation.Expectations(
        required=tuple(
            evaluation.Observable(
                id=evaluation.ObservableId(value=name),
                question=QUESTION,
                meaning=meaning,
                source_role=source_role,
                model_role=model_role,
                witnesses=(
                    evaluation.WitnessGroup(
                        id=evaluation.WitnessGroupId(value="support-" + name), members=passages
                    ),
                ),
            )
            for name, meaning, source_role, model_role, passages in facts
        ),
        alternatives=(
            alternative(
                name="attributes",
                concepts=("order",),
                relationships=(),
                parts=(
                    ("promise", "order", "promised_date"),
                    ("receipt", "order", "received_date"),
                    ("same-order", "order", "number"),
                ),
            ),
            alternative(
                name="events",
                concepts=("order", "promise", "receipt"),
                relationships=("promised_for", "received_for"),
                parts=(
                    ("promise", "promise", "date"),
                    ("receipt", "receipt", "date"),
                    ("same-order", "order", "number"),
                    ("same-order", "promised_for", "order target"),
                    ("same-order", "received_for", "order target"),
                ),
            ),
        ),
        probes=tuple(
            evaluation.Probe(
                id=evaluation.ProbeId(value=name),
                kind=kind,
                question=QUESTION,
                detail=detail,
                roles=roles,
            )
            for name, kind, detail, roles in checks
        ),
        rubric=evaluation.Rubric(
            id=evaluation.RubricId(value="orders-v1"),
            description="Require both dates for one order.",
        ),
    )


async def cases() -> None:
    """Verify the public reader and private identities against separately retained bytes."""
    case: evaluation.EvaluationCase = order_case()
    a, b = case.sources
    prepared = await case.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS})
    _ = assert_type(prepared, evaluation.PreparedCase)
    key = answers(prepared=prepared)
    private = key.bind(case=prepared)
    manifest = private.manifest(case=prepared)
    reopened = evaluation.EvaluationCase.deserialize(
        payload=case.serialize(), expected_hash=case.digest
    )
    reader = evaluation.ExecutionInput.deserialize(
        payload=prepared.input.serialize(), expected_hash=manifest.input_digest
    )
    grading = evaluation.BoundExpectations.deserialize(
        payload=private.serialize(), expected_hash=manifest.expectation_digest
    )
    if (
        reopened != case
        or reader.sources != (PROMISE.decode(), RECEIPTS.decode())
        or grading != private
    ):
        raise RuntimeError("The installed case lost a source or expectation")
    if grading.manifest(case=prepared) != manifest or b"orders-v1" in reader.serialize():
        raise RuntimeError("The grading manifest or reader projection changed")


def reseal(
    *, task: evaluation.ScoringTask, observed: evaluation.Observation
) -> evaluation.ScoringTask:
    """Represent a custodian saving an independently captured synthetic output."""
    if task.seal is None:
        raise ValueError("Missing assignment")
    return replace(
        task,
        seal=replace(
            task.seal,
            stage=observed.stage,
            blind_id=observed.blind_id,
            output_digest=observed.digest,
        ),
    )


def _guide() -> evaluation.Guide:
    links = tuple(
        evaluation.Link(
            alternative=evaluation.AlternativeId("events"),
            slot=evaluation.SlotId(name),
            source=evaluation.SlotId(event),
            target=evaluation.SlotId("order"),
            inverse=inverse,
        )
        for name, event, inverse in (
            ("promised_for", "promise", "has_promise"),
            ("received_for", "receipt", "has_receipt"),
        )
    )
    return evaluation.Guide(
        links=links,
        meanings=tuple(
            evaluation.Meaning(
                observable=evaluation.ObservableId(name),
                fact=evaluation.Fact(subject="PO 27", role=role, value=value),
                date=name != "same-order",
            )
            for name, role, value in (
                ("promise", "commitment", "12 May"),
                ("receipt", "arrival", "15 May"),
                ("same-order", "identity", "PO 27"),
            )
        ),
    )


def _units(*, events: bool) -> tuple[evaluation.Emission, ...]:
    promise = evaluation.Claim(
        part="date" if events else "promised_date",
        fact=evaluation.Fact(subject="PO 27", role="commitment", value="12 May"),
        citations=(evaluation.Reference(citation="a", role="promised"),),
    )
    receipt = evaluation.Claim(
        part="date" if events else "received_date",
        fact=evaluation.Fact(subject="PO 27", role="arrival", value="15 May"),
        citations=(evaluation.Reference(citation="b", role="received"),),
    )
    number = evaluation.Claim(
        part="number",
        fact=evaluation.Fact(subject="PO 27", role="identity", value="PO 27"),
        citations=tuple(evaluation.Reference(citation=c, role="order number") for c in ("a", "b")),
    )
    order = evaluation.Emission(
        id="o",
        name="order",
        kind=dk.DefinitionKind.CONCEPT,
        claims=(number,) if events else (number, promise, receipt),
    )
    if not events:
        return (order,)
    target = replace(number, part="order target")
    return (
        order,
        evaluation.Emission(
            id="p", name="promise", kind=dk.DefinitionKind.CONCEPT, claims=(promise,)
        ),
        evaluation.Emission(
            id="r", name="receipt", kind=dk.DefinitionKind.CONCEPT, claims=(receipt,)
        ),
        evaluation.Emission(
            id="p-o",
            name="promised_for",
            kind=dk.DefinitionKind.RELATIONSHIP,
            claims=(target,),
            source="p",
            target="o",
        ),
        evaluation.Emission(
            id="r-o",
            name="received_for",
            kind=dk.DefinitionKind.RELATIONSHIP,
            claims=(target,),
            source="r",
            target="o",
        ),
    )


def example(*, events: bool) -> tuple[evaluation.ScoringTask, evaluation.Observation]:
    """Build two independently recorded descriptions of the same delivered order."""
    case = order_case()
    a, b = case.sources
    prepared = asyncio.run(case.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS}))
    key = answers(prepared=prepared).bind(case=prepared)
    guide = _guide()
    observed = evaluation.Observation(
        blind_id="b2" if events else "b1",
        input_digest=prepared.input.digest,
        stage=evaluation.Stage.DRAFT,
        delivery=evaluation.Delivery.DELIVERED,
        emissions=_units(events=events),
        citations=(
            evaluation.Citation(id="a", location=prepared.locate(pin=a.pin, line=1)),
            evaluation.Citation(id="b", location=prepared.locate(pin=b.pin, line=1)),
        ),
        answers=(evaluation.Answer(question=QUESTION, delivery=evaluation.Delivery.DELIVERED),),
    )
    seal = evaluation.Seal(
        manifest=key.manifest(case=prepared),
        family=case.family,
        track=case.track,
        split=case.split,
        scope=evaluation.Scope(profile="common", allowance="one pass", trial=observed.blind_id),
        stage=observed.stage,
        blind_id=observed.blind_id,
        output_digest=observed.digest,
        guide_digest=guide.digest,
        alternative=evaluation.AlternativeId("events" if events else "attributes"),
    )
    return evaluation.ScoringTask(case=prepared, key=key, guide=guide, seal=seal), observed


def score() -> None:
    """Verify offline semantic equivalence, missingness and JSON through public types."""
    task, out = example(events=False)
    other, events = example(events=True)
    before = evaluation.score(task=task, observation=out)
    _ = assert_type(before, evaluation.Report)
    after = evaluation.score(task=other, observation=events)
    pair = evaluation.compare_reports(before=before, after=after)
    full = evaluation.Ratio(numerator=3, denominator=3)
    if before.recall != full or after.recall != full or pair.agreement != full:
        raise RuntimeError("Equivalent forms disagree")
    if (
        evaluation.Comparison.deserialize(payload=pair.serialize(), expected_hash=pair.digest)
        != pair
    ):
        raise RuntimeError("Comparison changed on read")
    if (
        evaluation.Report.deserialize(payload=before.serialize(), expected_hash=before.digest)
        != before
    ):
        raise RuntimeError("Report changed on read")
    empty = replace(out, emissions=())
    absent = replace(empty, delivery=evaluation.Delivery.MISSING, answers=(), citations=())
    blank = evaluation.score(task=reseal(task=task, observed=empty), observation=empty)
    missing = evaluation.score(task=reseal(task=task, observed=absent), observation=absent)
    for result, denominator in ((blank, 0), (missing, None)):
        comparison = evaluation.compare_reports(before=result, after=result)
        if comparison.agreement.denominator != denominator or not comparison.agreement.reason:
            raise RuntimeError("Missing or undefined observations lost")
        if evaluation.Comparison.deserialize(payload=comparison.serialize()) != comparison:
            raise RuntimeError("Missing comparison changed")
    if not evaluation.compare_reports(before=before, after=blank).critical_added:
        raise RuntimeError("Critical changes lost")
    if evaluation.score(task=task, observation=out).serialize() != before.serialize():
        raise RuntimeError("Replay changed the report")


if __name__ == "__main__":
    asyncio.run(cases())

    score()
