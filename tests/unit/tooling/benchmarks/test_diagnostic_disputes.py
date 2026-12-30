"""Four independent counterexamples from the previous engineering checkpoint."""

from dataclasses import replace

import pytest

from benchmarks.diagnostics.grading import Assessment, Vote
from benchmarks.diagnostics.observations import inspect_trace, receipts
from benchmarks.diagnostics.study import Submission
from benchmarks.diagnostics.trace import Reading, Stage, Trace
from tests.support.diagnostic_records import observed_witness, simulated_study, simulated_submission


def _seal(row: Submission, *votes: Vote, resolution: Vote | None = None) -> Submission:
    row = row.model_copy(update={"output_digest": row.packet().digest()})
    pin = row.evidence_digest()
    return Submission.model_validate_json(
        row.model_copy(
            update={
                "initial": tuple(v.model_copy(update={"output_digest": pin}) for v in votes),
                "resolution": resolution.model_copy(update={"output_digest": pin})
                if resolution
                else None,
            }
        ).model_dump_json()
    )


def _resolve(vote: Vote, decision: Assessment, *, dispute: str = "holiday exception") -> Vote:
    return vote.model_copy(
        update={
            "reviewer": "arbiter",
            "dispute": ("omitted" if dispute == "holiday exception" else "failed_probes", dispute),
            "reference": simulated_study().register.entries[0].expectations,
            "sealed_at": 28,
            "peer_access_at": 26,
            "assessment": decision,
            "rationale": "The cited source and handoff settle the named item.",
        }
    )


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "allegation", ["critical", "integrity_regression", "unsupported_consequential"]
)
def test_new_veto_outside_the_dispute_is_refused(index: int, allegation: str) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[index], index + 1)
    first, second = row.initial
    second = second.model_copy(
        update={
            "assessment": second.assessment.model_copy(update={"failed_probes": ("minor note",)})
        }
    )
    resolution = _resolve(
        first,
        first.assessment.model_copy(
            update={allegation: ("reversal",) if allegation == "critical" else True}
        ),
        dispute="minor note",
    )
    changed = _seal(row, first, second, resolution=resolution)
    report = study.reconcile((changed,), witnesses=(observed_witness(study, changed),))[0]
    assert not report.findings[index].delivery.grade
    assert not report.direct.vetoed
    assert not report.compact.vetoed
    assert report.findings[index].limitations


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("judgment", ["none", "dispute", "resolved", "independent conflict"])
def test_rank_only_a_confirmed_omission_and_preserve_it_across_unrelated_conflicts(
    index: int, judgment: str
) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[index], index + 1, missing="holiday exception")
    receipt = observed_witness(study, original)
    row = original
    first, second = row.initial
    if judgment == "independent conflict":
        holiday, note = row.traces
        readings = {
            r.stage: r.reading.model_copy(update={"value": ()})
            if r.stage == Stage.REVIEWED
            else r.reading
            for r in note.rows
            if r.reading
        }
        altered = Trace.collect(
            key=note.key, expected=note.expected, grounded_gap=note.grounded_gap, readings=readings
        )
        row = row.model_copy(update={"traces": (holiday, altered)})
        first = first.model_copy(
            update={
                "assessment": first.assessment.model_copy(update={"reviewed_gaps": ("minor note",)})
            }
        )
    second = second.model_copy(
        update={"assessment": first.assessment.model_copy(update={"omitted": ()})}
    )
    resolved = judgment in ("resolved", "independent conflict")
    row = (
        _seal(row)
        if judgment == "none"
        else _seal(
            row, first, second, resolution=_resolve(first, first.assessment) if resolved else None
        )
    )
    host = receipt.model_copy(
        update={
            "decision": row.resolution.digest() if row.resolution else None,
            "submission": row.digest(),
            "packet": row.output_digest,
        }
    )
    report = study.reconcile((row,), witnesses=(host,))[0]
    arm = report.compact if index == 0 else report.direct
    assert bool(arm.vetoed) == resolved
    assert report.ranking() == ((("raw", 1),) if resolved else ())
    if judgment != "resolved":
        assert arm.missing


@pytest.mark.parametrize("receipt", [None, "3/no-such-request"])
@pytest.mark.parametrize("missing", [None, "holiday exception"])
def test_an_absent_repair_cannot_be_a_first_or_later_loss(
    receipt: str | None, missing: str | None
) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1, missing=missing)
    host = observed_witness(study, row)
    trace, other = row.traces
    assert tuple(a.stage for a in row.work.attempts) == ("schema-compact-draft", "whole-graph")
    readings = {r.stage: r.reading for r in trace.rows if r.reading}
    readings[Stage.REPAIR] = Reading(
        value=(),
        evidence="alleged failure",
        failure="failed repair",
        elapsed_ns=None,
        receipt=receipt,
    )
    changed = Trace.collect(
        key=trace.key, expected=trace.expected, grounded_gap=True, readings=readings
    )
    assert all(loss.by != "repair" for loss in changed.defects())
    row = _seal(row.model_copy(update={"traces": (changed, other)}), *row.initial)
    report = study.reconcile(
        (row,), witnesses=(host.model_copy(update={"submission": row.digest()}),)
    )[0]
    assert report.compact.missing
    assert report.ranking() == ((("raw", 1),) if missing else ())
    observation = report.findings[0].diagnostics[0]
    assert Stage.REPAIR in observation.gaps
    assert all(loss.by != "repair" for loss in observation.losses)
    assert bool(report.compact.vetoed) == bool(missing)


@pytest.mark.parametrize(
    "status", ["truncated", "resource limit", "retryable denial", "failed", "returned"]
)
def test_failed_repair_requires_the_actual_dispatched_exchange(status: str) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1, targeted=True)
    sends = receipts(row.work)
    repair = sends[Stage.REPAIR]
    trace = row.traces[0]
    readings = {r.stage: r.reading for r in trace.rows if r.reading}
    readings[Stage.REPAIR] = Reading(
        value=(), evidence="attempt", failure="unusable", elapsed_ns=1, receipt=repair.identity
    )
    changed = Trace.collect(
        key=trace.key, expected=trace.expected, grounded_gap=True, readings=readings
    )
    if status == "truncated":
        sends[Stage.REPAIR] = repair.model_copy(update={"status": status, "raw": "{"})
    elif status != "returned":
        sends[Stage.REPAIR] = repair.model_copy(
            update={
                "status": status,
                "raw": None,
                "model": None,
                "endpoint_digest": None,
                "provider_receipt": None,
                "input_tokens": None,
                "output_tokens": None,
            }
        )
    result = inspect_trace(
        changed,
        sends=sends,
        edits=observed_witness(study, row).edits,
        duration_ns=10,
    )
    assert (Stage.REPAIR in result.gaps) == (
        status in {"returned", "resource limit", "retryable denial"}
    )
    assert all(d.by != "repair" for d in result.losses)
    assert any(r.stage == Stage.REPAIR and r.state == "failed" for r in changed.rows)
    wrong = inspect_trace(
        changed,
        sends={**sends, Stage.REPAIR: sends[Stage.AUTOMATED]},
        edits=(),
        duration_ns=10,
    )
    assert Stage.REPAIR in wrong.gaps
    assert all(d.by != "repair" for d in wrong.losses)


def test_custody_is_compatible_with_maintainer_decision_but_authorship_is_not() -> None:
    base = simulated_study()
    row = simulated_submission(base.plan.tasks[0], 1, missing="holiday exception")
    first, second = row.initial
    second = second.model_copy(
        update={"assessment": second.assessment.model_copy(update={"omitted": ()})}
    )
    row = _seal(row, first, second, resolution=_resolve(first, first.assessment))
    for role in ("author", "custodian"):
        fixture = base.register.entries[0].model_copy(update={role: "arbiter"})
        register = base.register.model_copy(update={"entries": (fixture,)})
        plan = base.plan.model_copy(update={"register_digest": register.plan_digest()})
        grant = base.approvals[0].model_copy(update={"plan": plan.digest()})
        authority = base.authority.model_copy(
            update={
                "m06_register": register.digest(),
                "m11_protocol": plan.digest(),
                "released": (grant,),
            }
        )
        study = replace(base, register=register, plan=plan, authority=authority, approvals=(grant,))
        report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
        assert bool(report.compact.vetoed) == (role == "custodian")
