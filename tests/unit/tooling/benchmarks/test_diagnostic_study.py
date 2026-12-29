"""Reconcile from synthetic permissions and an independent assignment roster."""

import json

import pytest

from benchmarks.diagnostics.grading import Assessment, Clock, Vote
from benchmarks.diagnostics.parity import Material, Passage, Question, Role
from benchmarks.diagnostics.protocol import Task
from benchmarks.diagnostics.recording import Attempt, Conditions, Specification, Work
from benchmarks.diagnostics.study import Method, Methods, Study, Submission, Witness
from benchmarks.diagnostics.trace import Key, Reading, Stage, Trace, fingerprint
from tests.support.diagnostic import PIN, authority, plan, register

DRAFT = "schema-compact-draft"
DIRECT = "procurement_direct"
MATERIAL = Material(
    variant="one",
    purpose="check charges",
    as_of="2026-01-01",
    questions=(Question(id="question", text="When is the amount due?"),),
    roles=(
        Role(
            role="observed_practice",
            publisher="store",
            effective_from=None,
            effective_until=None,
            supersedes=None,
        ),
    ),
    passages=(
        Passage(
            parsed=fingerprint(b"due by Friday"),
            issued=fingerprint(b"[E1.1] due by Friday"),
            citations=fingerprint(b'{"evidence": [{"locator": "cell A1"}], "is_table": false}'),
        ),
    ),
)


def _send(stage: str, position: int) -> Attempt:
    repair = stage in ("whole-graph", "targeted")
    direct = stage == DIRECT
    context: dict[str, object] = {
        "purpose": "check charges",
        "as_of": "2026-01-01",
        "source_context": [{"role": "observed_practice", "publisher": "store"}],
    }
    if not direct:
        context.update({"attempt": 1, "question_scope": {"question": "When is the amount due?"}})
    if not repair:
        context["competency_questions"] = [{"id": "question", "text": "When is the amount due?"}]
    else:
        context["review_pass"] = stage
        context["question_targets"] = [
            {"facet_id": 1, "question_id": "question", "text": "When is the amount due?"}
        ]
    if stage == "targeted":
        context["grounded_gaps"] = [{"question_id": "question"}]
    if stage == DRAFT:
        context["original_passages"] = [1]
    payload = json.dumps(
        {
            "request_id": stage,
            "provider_stage": "schema-compact-repair" if repair else stage,
            "context_json": json.dumps(context),
            "timeout_seconds": 600.0,
            "response_schema_json": "{}",
            "instructions": "answer",
            "discovery_output_bytes": None if direct else 524288,
            "inputs": [
                {
                    "evidence": [{"locator": "cell A1"}],
                    "is_table": False,
                    "text": "due by Friday" if direct else "[E1.1] due by Friday",
                }
            ],
        }
    )
    raw = '{"concepts":[],"relationships":[],"questions":[],"unresolved_facets":[]}'
    if repair:
        raw = (
            '{"drop":[],"upsert":{"concepts":[],"relationships":[],"questions":[]},'
            '"checks":[],"label_edits":[],"label_flags":[]}'
        )
    elif direct:
        raw = '{"proposals":[],"clarifications":[]}'
    return Attempt(
        sequence=position,
        request_id=stage,
        sdk_attempt=None if direct else 1,
        request_bytes=payload,
        spec=Specification.from_payload(payload),
        stage=stage,
        elapsed_ns=1,
        status="returned",
        raw=raw,
        model="model/a",
        provider_receipt=stage,
        input_tokens=0,
        output_tokens=0,
    )


def _sends(task: Task, *, targeted: bool) -> tuple[Attempt, ...]:
    if task.arm == "direct":
        return (_send(DIRECT, 1),)
    ordinary = (_send(DRAFT, 1), _send("whole-graph", 2))
    return (*ordinary, _send("targeted", 3)) if targeted else ordinary


def _trace(
    task: Task,
    observable: str = "holiday exception",
    *,
    missing: str | None = None,
    targeted: bool = False,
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
    absent: tuple[Stage, ...] = (
        (Stage.REPAIR,)
        if task.arm == "open"
        else (Stage.ADMITTED, Stage.RECONCILED, Stage.AUTOMATED, Stage.REPAIR)
    )
    sends = _sends(task, targeted=targeted)
    receipts = {
        stage: send.identity
        for stage, send in zip((Stage.RAW, Stage.AUTOMATED, Stage.REPAIR), sends, strict=False)
    }
    if targeted and task.arm == "open":
        absent = ()
    readings = {
        stage: Reading(
            value=("defer",), evidence="original term", elapsed_ns=1, receipt=receipts.get(stage)
        )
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
        grounded_gap=targeted if task.arm == "open" else None,
    )


def _study() -> Study:
    host = authority()
    original = plan()
    methods = Methods(
        materials=(MATERIAL,),
        items=tuple(
            Method(
                variant="one",
                arm=task.arm,
                stages=tuple(send.spec for send in _sends(task, targeted=True)),
                required=tuple(send.stage for send in _sends(task, targeted=False)),
                negative_probes=PIN,
                probes=tuple(
                    ("question", name, _trace(task, name).expected_digest())
                    for name in ("holiday exception", "minor note")
                ),
            )
            for task in original.tasks[:2]
        ),
    )
    fixture = (
        register()
        .entries[0]
        .model_copy(
            update={
                "expectations": methods.items[0].expectation_pin(),
                "questions": MATERIAL.question_pin(),
                "inputs": MATERIAL.digest(),
            }
        )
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


def _submission(
    task: Task, order: int, *, missing: str | None = None, targeted: bool = False
) -> Submission:
    traces = tuple(
        _trace(task, name, missing=missing, targeted=targeted)
        for name in ("holiday exception", "minor note")
    )
    profile = next(profile for profile in plan().profiles if profile.name == task.profile)
    observed = Conditions(
        profile=profile,
        evidence=PIN,
        questions=MATERIAL.question_pin(),
        schema_meaning=PIN,
        retrieval=PIN,
        order=order,
        work="cold",
    )
    sends = _sends(task, targeted=targeted)
    work = Work(
        arm=task.arm,
        conditions=observed,
        attempts=sends,
        transport_identities=tuple(send.identity for send in sends),
        effective_output_limits=(8192,) * len(sends),
        cost_micro_usd=0,
        context_tokens=42,
        elapsed_ns=len(sends),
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
            sealed_at=25,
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
        observed_at=4 * order + 6,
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
        started_at=4 * row.work.conditions.order,
        stopped_at=4 * row.work.conditions.order + 4,
        effective_limits=row.work.conditions.profile.limits,
        task_and_tools=PIN,
        packet=row.packet().digest(),
        subject=PIN,
        build=PIN,
        inputs=MATERIAL.digest(),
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
    assert hosted.origin == local.origin == "synthetic"
    assert hosted.protocol == local.protocol == study.plan.digest()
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
        {"observed_at": 25},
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
        materials=(MATERIAL,),
        items=(left, right.model_copy(update={"probes": (("other", "holiday exception", PIN),)})),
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


def _regrade(row: Submission) -> Submission:
    """Issue fresh fictitious votes, deliberately excluding stale-seal failures."""
    changed = row.model_copy(update={"output_digest": row.packet().digest()})
    return changed.model_copy(
        update={
            "initial": tuple(
                v.model_copy(update={"output_digest": changed.evidence_digest()})
                for v in row.initial
            )
        }
    )


@pytest.mark.parametrize("defect", ["elapsed", "correction", "family", "arm"])
def test_corrupt_fresh_record_cannot_grant_credit_or_misattribute_veto(defect: str) -> None:
    study = _study()
    original = _submission(
        study.plan.tasks[0],
        1,
        missing="minor note" if defect in ("elapsed", "correction") else "holiday exception",
    )
    w = original.work
    call = w.attempts[0]
    if defect == "elapsed":
        duration = 5_000_000_000
        row = original.model_copy(
            update={
                "work": w.model_copy(
                    update={
                        "elapsed_ns": duration,
                        "attempts": (
                            call.model_copy(update={"elapsed_ns": duration}),
                            *w.attempts[1:],
                        ),
                    }
                )
            }
        )
    elif defect == "correction":
        assert original.clock is not None
        row = original.model_copy(
            update={
                "clock": original.clock.model_copy(update={"intervals": (("confirmation", 0, 4),)})
            }
        )
    elif defect == "family":
        row = original.model_copy(
            update={
                "traces": tuple(
                    t.model_copy(update={"key": t.key.model_copy(update={"family": "elsewhere"})})
                    for t in original.traces
                )
            }
        )
    else:
        row = original.model_copy(update={"work": w.model_copy(update={"arm": "direct"})})
    fresh = Submission.model_validate_json(_regrade(row).model_dump_json())
    report = study.reconcile((fresh,), witnesses=(_witness(study, fresh),))[0]
    assert report.compact.minimum_met is None
    assert not report.compact.vetoed
    assert not report.compact.usable
    assert report.findings[0].limitations


@pytest.mark.parametrize("stage", ["whole-graph", "targeted"])
@pytest.mark.parametrize("status", ["truncated", "failed"])
def test_failed_final_pass_cannot_hide_behind_a_shared_provider_stage(
    stage: str, status: str
) -> None:
    study = _study()
    original = _submission(study.plan.tasks[0], 1, targeted=True)
    valid = study.reconcile((original,), witnesses=(_witness(study, original),))[0]
    assert valid.compact.usable == ("mortgage",)
    calls = tuple(
        call.model_copy(update={"status": status, "raw": "{"}) if call.stage == stage else call
        for call in original.work.attempts
    )
    work = original.work.model_copy(update={"attempts": calls})
    row = _regrade(original.model_copy(update={"work": work}))
    report = study.reconcile((row,), witnesses=(_witness(study, row),))[0]
    assert not report.compact.usable
    assert "missing installed path or unmatched repair" in report.findings[0].limitations
    assert "incomplete assignment" in report.findings[0].limitations
    assert report.criteria is None


def test_conditional_repair_requires_its_own_receipt_and_positive_trigger() -> None:
    study = _study()
    task = study.plan.tasks[0]
    with_gap = _submission(task, 1, targeted=True)
    without = _submission(task, 1)
    for left, right in ((with_gap, without), (without, with_gap)):
        row = _regrade(left.model_copy(update={"work": right.work}))
        report = study.reconcile((row,), witnesses=(_witness(study, row),))[0]
        assert "missing installed path or unmatched repair" in report.findings[0].limitations
        assert not report.compact.usable
    original = with_gap.traces[0]
    wrong = original.model_copy(
        update={
            "rows": tuple(
                r.model_copy(
                    update={
                        "reading": r.reading.model_copy(
                            update={"receipt": with_gap.work.attempts[1].identity}
                        )
                    }
                )
                if r.stage == Stage.REPAIR and r.reading
                else r
                for r in original.rows
            )
        }
    )
    row = _regrade(with_gap.model_copy(update={"traces": (wrong, *with_gap.traces[1:])}))
    assert not study.reconcile((row,), witnesses=(_witness(study, row),))[0].compact.usable


@pytest.mark.parametrize("start", [5, 4])
def test_host_times_must_confirm_signed_serial_order(start: int) -> None:
    study = _study()
    first, second = (_submission(task, i) for i, task in enumerate(study.plan.tasks[:2], 1))
    first_receipt = _witness(study, first)
    second_receipt = _witness(study, second)
    if start == first_receipt.started_at:
        first = _regrade(first.model_copy(update={"observed_at": 13}))
        first_receipt = _witness(study, first).model_copy(
            update={"started_at": 8, "stopped_at": 12}
        )
    second_receipt = second_receipt.model_copy(
        update={"started_at": start, "stopped_at": start + 4}
    )
    rows = study.reconcile((first, second), witnesses=(first_receipt, second_receipt))[0]
    assert rows.criteria is None
    assert all(f.limitations == ("out of order or overlapping assignments",) for f in rows.findings)


def test_confirmed_critical_veto_survives_unknown_cost() -> None:
    study = _study()
    original = _submission(study.plan.tasks[0], 1, missing="holiday exception")
    row = _regrade(
        original.model_copy(
            update={"work": original.work.model_copy(update={"cost_micro_usd": None})}
        )
    )
    report = study.reconcile((row,), witnesses=(_witness(study, row),))[0]
    assert report.compact.vetoed == (row.blind_id,)
    assert report.compact.minimum_met is False
    assert report.compact.missing == (row.blind_id,)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("due by Friday", "pay on Monday"),
        ("When is the amount due?", "Where is the store?"),
        ("observed_practice", "definitive_policy"),
        ("cell A1", "cell B1"),
        ("check charges", "follow another contract"),
    ],
)
def test_common_inputs_prevent_independently_resealed_method_drift(before: str, after: str) -> None:
    study = _study()
    for order, task in enumerate(study.plan.tasks[:2], 1):
        work = _submission(task, order).work
        for i, send in enumerate(work.attempts):
            payload = send.request_bytes.replace(before, after)
            assert payload != send.request_bytes
            altered = send.model_copy(
                update={"request_bytes": payload, "spec": Specification.from_payload(payload)}
            )
            calls = (*work.attempts[:i], altered, *work.attempts[i + 1 :])
            changed = work.model_copy(
                update={"attempts": calls, "transport_identities": tuple(c.identity for c in calls)}
            )
            assert not changed.binding_issues(
                expected=work.conditions, stages=tuple(c.spec for c in calls), extraction_only=True
            )
            assert not MATERIAL.matches(changed, extraction_only=True)
            assert not MATERIAL.matches(changed, extraction_only=False)


@pytest.mark.parametrize(("before", "after"), [("600.0", "0.1"), ("524288", "8")])
def test_small_observed_usage_does_not_certify_effective_deadlines_or_bytes(
    before: str, after: str
) -> None:
    study = _study()
    row = _submission(study.plan.tasks[0], 1)
    work = row.work
    first, review = work.attempts
    payload = review.request_bytes.replace(before, after)
    assert payload != review.request_bytes
    altered = review.model_copy(
        update={"request_bytes": payload, "spec": Specification.from_payload(payload)}
    )
    changed = work.model_copy(
        update={
            "attempts": (first, altered),
            "transport_identities": (first.identity, altered.identity),
        }
    )
    issues = changed.audit(
        expected=work.conditions, stages=(first.spec, altered.spec), extraction_only=True
    )
    assert issues == ("unverified or conflicting per-send allowance",)
    receipt = _witness(study, row)
    mismatch = receipt.model_copy(
        update={"effective_limits": receipt.effective_limits.model_copy(update={"output_bytes": 8})}
    )
    assert not study.reconcile((row,), witnesses=(mismatch,))[0].compact.usable


@pytest.mark.parametrize("stage", [DRAFT, "whole-graph", "targeted", DIRECT])
def test_valid_json_with_no_required_fields_cannot_override_a_failed_response(stage: str) -> None:
    study = _study()
    index = int(stage == DIRECT)
    row = _submission(study.plan.tasks[index], index + 1, targeted=True)
    calls = tuple(
        call.model_copy(update={"raw": "{}"}) if call.stage == stage else call
        for call in row.work.attempts
    )
    work = row.work.model_copy(update={"attempts": calls})
    fresh = _regrade(row.model_copy(update={"work": work}))
    report = study.reconcile((fresh,), witnesses=(_witness(study, fresh),))[0]
    assert not report.findings[index].delivery.complete
    assert not report.findings[index].delivery.grade
    assert report.findings[index].delivery.failed
