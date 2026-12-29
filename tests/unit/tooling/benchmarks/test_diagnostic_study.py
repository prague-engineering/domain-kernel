"""Reconcile from synthetic permissions and an independent assignment roster."""

import pytest

from benchmarks.diagnostics.grading import Assessment, Clock, Vote
from benchmarks.diagnostics.protocol import Task
from benchmarks.diagnostics.recording import Attempt, Conditions, Specification, Work
from benchmarks.diagnostics.study import Method, Methods, Study, Submission
from benchmarks.diagnostics.trace import Key, Reading, Stage, Trace
from tests.support.diagnostic import PIN, authority, plan, register

SPEC = Specification(stage="draft", instructions=PIN, response_schema=PIN, groups=(PIN,))


def _trace(task: Task) -> Trace:
    key = Key(
        family="mortgage",
        variant="one",
        source=PIN,
        parser=PIN,
        capture=PIN,
        question="question",
        arm=task.arm,
        profile=task.profile,
        run="control",
        observable="holiday",
        origin="synthetic",
    )
    absent = (
        ()
        if task.arm == "open"
        else (Stage.ADMITTED, Stage.RECONCILED, Stage.AUTOMATED, Stage.REPAIR)
    )
    readings = {
        stage: Reading(value=("defer",), evidence="original term", elapsed_ns=1)
        for stage in Stage
        if stage not in absent
    }
    return Trace.collect(key=key, expected=("defer",), readings=readings)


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
                probes=(("question", "holiday", _trace(task).expected_digest()),),
            )
            for task in original.tasks[:2]
        )
    )
    updated = original.model_copy(update={"methods": methods.digest()})
    release = tuple(
        approval.model_copy(update={"plan": updated.digest()}) for approval in host.released
    )
    return Study(
        plan=updated,
        authority=host.model_copy(update={"released": release, "m11_protocol": updated.digest()}),
        approvals=release,
        register=register(),
        methods=methods,
    )


def _submission(task: Task, order: int) -> Submission:
    trace = _trace(task)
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
        request_bytes="request",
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
        cost_micro_usd=0,
        context_tokens=42,
        elapsed_ns=1,
        terminal="complete",
        reason="observed",
    )
    assessment = Assessment(
        omitted=(),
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
        setup_s=0, training_s=0, intervals=(("confirmation", 0, 4),), end="confirmed", stop_s=4
    )
    return Submission(
        blind_id=task.blind_id,
        observed_at=10,
        output_digest=PIN,
        work=work,
        traces=(trace,),
        clock=clock,
        initial=votes,
        resolution=None,
    )


def test_close_ledger_by_profile_and_withhold_incomplete_assignments() -> None:
    study = _study()
    study.preflight(at=4)
    for at in (3, 100):
        with pytest.raises(PermissionError, match="session"):
            study.preflight(at=at)
    submissions = tuple(_submission(task, order) for order, task in enumerate(study.plan.tasks, 1))
    hosted, local = study.reconcile(submissions)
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
        rows = study.reconcile((first.model_copy(update=changes), *others))
        assert rows[0].findings[0].limitations
        assert rows[0].compact.usable == ()
        assert rows[1] == local
    missing, _ = study.reconcile(tuple(others))
    assert missing.compact.missing == (first.blind_id,)
    with pytest.raises(ValueError, match="duplicate"):
        _ = study.reconcile((*submissions, first))
