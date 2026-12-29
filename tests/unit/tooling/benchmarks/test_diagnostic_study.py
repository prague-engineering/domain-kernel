"""Reconcile from synthetic permissions and an independent assignment roster."""

import pytest

from benchmarks.diagnostics.grading import Assessment, Clock, Vote
from benchmarks.diagnostics.protocol import Task
from benchmarks.diagnostics.recording import Attempt, Conditions, Specification, Work
from benchmarks.diagnostics.study import Method, Methods, Study, Submission, Witness
from benchmarks.diagnostics.trace import Key, Reading, Stage, Trace
from tests.support.diagnostic import PIN, authority, plan, register, request_payload

SPEC = Specification.from_payload(request_payload("draft"))


def _trace(
    task: Task, observable: str = "holiday exception", *, missing: str | None = None
) -> Trace:
    key = Key(
        family="mortgage",
        variant="one",
        source=PIN,
        parser=PIN,
        capture=PIN,
        question="question",
        arm=task.arm,
        profile=task.profile,
        run=task.blind_id,
        observable=observable,
        origin="synthetic",
    )
    absent = (
        (Stage.REPAIR,)
        if task.arm == "open"
        else (Stage.ADMITTED, Stage.RECONCILED, Stage.AUTOMATED, Stage.REPAIR)
    )
    readings = {
        stage: Reading(value=("defer",), evidence="original term", elapsed_ns=1)
        for stage in Stage
        if stage not in absent
    }
    if missing == observable:
        checkpoint = Stage.RECONCILED if task.arm == "open" else Stage.NORMALIZED
        readings[checkpoint] = Reading(
            value=(), evidence="absent in automated output", elapsed_ns=1
        )
    return Trace.collect(
        key=key,
        expected=("defer",),
        readings=readings,
        grounded_gap=False if task.arm == "open" else None,
    )


def _study() -> Study:
    host = authority()
    original = plan()
    methods = Methods(
        items=tuple(
            Method(
                variant="one",
                arm=task.arm,
                stages=(SPEC,),
                required=("draft",),
                negative_probes=PIN,
                probes=tuple(
                    ("question", name, _trace(task, name).expected_digest())
                    for name in ("holiday exception", "minor note")
                ),
            )
            for task in original.tasks[:2]
        )
    )
    fixture = (
        register()
        .entries[0]
        .model_copy(update={"expectations": methods.items[0].expectation_pin()})
    )
    current = register().model_copy(update={"entries": (fixture,)})
    updated = original.model_copy(
        update={"methods": methods.digest(), "register_digest": current.digest()}
    )
    release = tuple(
        approval.model_copy(update={"plan": updated.digest()}) for approval in host.released
    )
    return Study(
        plan=updated,
        authority=host.model_copy(
            update={
                "released": release,
                "m11_protocol": updated.digest(),
                "m06_register": current.digest(),
            }
        ),
        approvals=release,
        register=current,
        methods=methods,
    )


def _submission(task: Task, order: int, *, missing: str | None = None) -> Submission:
    traces = tuple(
        _trace(task, name, missing=missing) for name in ("holiday exception", "minor note")
    )
    profile = next(profile for profile in plan().profiles if profile.name == task.profile)
    observed = Conditions(
        profile=profile,
        evidence=PIN,
        questions=PIN,
        schema_meaning=PIN,
        retrieval=PIN,
        order=order,
        work="cold",
    )
    send = Attempt(
        sequence=1,
        request_id="draft",
        sdk_attempt=1,
        request_bytes=request_payload("draft"),
        spec=SPEC,
        stage="draft",
        elapsed_ns=1,
        status="returned",
        raw="raw",
        model="model/a",
        provider_receipt="one",
        input_tokens=0,
        output_tokens=0,
    )
    work = Work(
        arm=task.arm,
        conditions=observed,
        attempts=(send,),
        transport_identities=(send.identity,),
        effective_output_limits=(8192,),
        cost_micro_usd=0,
        context_tokens=42,
        elapsed_ns=1,
        terminal="complete",
        reason="observed",
    )
    assessment = Assessment(
        omitted=(missing,) if missing else (),
        critical=(),
        integrity_regression=False,
        unsupported_consequential=False,
        reviewed_gaps=(),
        failed_probes=(),
        unsupported=(),
    )
    votes = tuple(
        Vote(
            reviewer=name,
            blind_id=task.blind_id,
            output_digest=PIN,
            sealed_at=15,
            arm_access_at=None,
            peer_access_at=None,
            assessment=assessment,
            rationale="supported",
        )
        for name in ("judge1", "judge2")
    )
    clock = Clock(
        setup_s=0,
        training_s=0,
        intervals=(("correction", 0, 3), ("confirmation", 3, 4)),
        end="confirmed",
        stop_s=4,
    )
    row = Submission(
        blind_id=task.blind_id,
        observed_at=10,
        output_digest=PIN,
        work=work,
        traces=traces,
        clock=clock,
        initial=(),
        resolution=None,
    )
    row = row.model_copy(update={"output_digest": row.packet().digest()})
    return row.model_copy(
        update={
            "initial": tuple(
                v.model_copy(update={"output_digest": row.evidence_digest()}) for v in votes
            )
        }
    )


def _witness(study: Study, row: Submission) -> Witness:
    return Witness(
        blind_id=row.blind_id,
        plan=study.plan.digest(),
        started_at=4,
        stopped_at=8,
        task_and_tools=PIN,
        packet=row.packet().digest(),
        subject=PIN,
        build=PIN,
        inputs=PIN,
        negative_probes=PIN,
        submission=row.digest(),
    )


def test_close_ledger_by_profile_and_withhold_incomplete_assignments() -> None:
    study = _study()
    study.preflight(at=4)
    for at in (3, 100):
        with pytest.raises(PermissionError, match="session"):
            study.preflight(at=at)
    submissions = tuple(_submission(task, order) for order, task in enumerate(study.plan.tasks, 1))
    witnesses = tuple(_witness(study, row) for row in submissions)
    hosted, local = study.reconcile(submissions, witnesses=witnesses)
    assert hosted.criteria is not None
    assert hosted.criteria.resources_within_rule
    assert hosted.criteria.meaningful is None
    assert study.reconcile(submissions)[0].compact.minimum_met is None
    assert hosted.direct.usable == local.compact.usable == ("mortgage",)
    assert hosted.interval is local.interval is None
    first, *others = submissions
    for changes in (
        {"traces": ()},
        {"initial": first.initial[:1]},
        {"observed_at": 15},
        {"clock": None},
        {"work": first.work.model_copy(update={"arm": "direct"})},
    ):
        rows = study.reconcile((first.model_copy(update=changes), *others), witnesses=witnesses)
        assert rows[0].findings[0].limitations
        assert rows[0].compact.usable == ()
        assert rows[1] == local
    missing, _ = study.reconcile(tuple(others), witnesses=witnesses)
    assert missing.compact.missing == (first.blind_id,)
    with pytest.raises(ValueError, match="duplicate"):
        _ = study.reconcile((*submissions, first))


def test_stale_evidence_and_unmatched_receipts_withhold_credit() -> None:
    study = _study()
    original = _submission(study.plan.tasks[0], 1)
    receipt = _witness(study, original)
    for change in (
        {"subject": "2" * 64},
        {"build": "2" * 64},
        {"negative_probes": "2" * 64},
        {"inputs": "2" * 64},
        {"task_and_tools": "2" * 64},
        {"packet": "2" * 64},
        {"stopped_at": 9},
        {"started_at": 9},
    ):
        rows = study.reconcile((original,), witnesses=(receipt.model_copy(update=change),))
        assert rows[0].compact.missing
    first = original.work.attempts[0]
    key = original.traces[0].key
    for changes in (
        {
            "work": original.work.model_copy(
                update={"attempts": (first.model_copy(update={"raw": "different"}),)}
            )
        },
        {
            "traces": (
                original.traces[0].model_copy(
                    update={"key": key.model_copy(update={"run": "other"})}
                ),
            )
        },
        {"output_digest": "4" * 64},
    ):
        changed = original.model_copy(update=changes)
        rows = study.reconcile((changed,), witnesses=(_witness(study, changed),))
        assert rows[0].findings[0].delivery.grade is None
        assert rows[0].compact.minimum_met is None


def test_a_sealed_method_cannot_change_independent_questions() -> None:
    study = _study()
    left, right = study.methods.items
    methods = Methods(
        items=(left, right.model_copy(update={"probes": (("other", "holiday exception", PIN),)}))
    )
    updated = study.plan.model_copy(update={"methods": methods.digest()})
    release = tuple(
        approval.model_copy(update={"plan": updated.digest()})
        for approval in study.authority.released
    )
    unmatched = Study(
        plan=updated,
        authority=study.authority.model_copy(
            update={"released": release, "m11_protocol": updated.digest()}
        ),
        approvals=release,
        register=study.register,
        methods=methods,
    )
    with pytest.raises(ValueError, match="methods"):
        unmatched.preflight(at=4)


@pytest.mark.parametrize("missing", ["holiday exception", "minor note"])
def test_corrected_omission_in_both_profiles_uses_the_precommitted_veto(missing: str) -> None:
    study = _study()
    cases = tuple(
        _submission(task, order, missing=missing) for order, task in enumerate(study.plan.tasks, 1)
    )
    independent = tuple(_witness(study, row) for row in cases)
    for result in study.reconcile(cases, witnesses=independent):
        for arm in (result.direct, result.compact):
            assert bool(arm.vetoed) == (missing == "holiday exception")
            assert arm.minimum_met == (missing == "minor note")
        assert "insufficient precision" in result.limitations
    for row in cases:
        packet = row.packet()
        assert "profile" not in packet.model_dump_json()
        assert "arm" not in packet.model_dump_json()
        omitted = next(a for a in packet.answers if a.observable == missing)
        assert omitted.handoff == ()
        assert omitted.reviewed == omitted.reopened == ("defer",)
        assert {vote.reviewer for vote in row.initial} == {"judge1", "judge2"}


def test_contradictory_votes_even_with_new_seals_are_unresolved() -> None:
    study = _study()
    row = _submission(study.plan.tasks[0], 1, missing="holiday exception")
    for labels in ((), ("Holiday exception ",), ("minor note",)):
        initial = tuple(
            v.model_copy(update={"assessment": v.assessment.model_copy(update={"omitted": labels})})
            for v in row.initial
        )
        changed = row.model_copy(update={"initial": initial})
        report = study.reconcile((changed,), witnesses=(_witness(study, changed),))[0]
        assert report.compact.minimum_met is None
        assert report.findings[0].delivery.grade is None
