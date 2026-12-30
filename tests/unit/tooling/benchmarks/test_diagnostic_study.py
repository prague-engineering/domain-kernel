"""Reconcile from synthetic permissions and an independent assignment roster."""

import json

import pytest
from pydantic import JsonValue, TypeAdapter

from benchmarks.diagnostics.recording import Specification
from benchmarks.diagnostics.study import Methods, Study, Submission, Witness
from benchmarks.diagnostics.trace import INVENTORY, Stage, Trace
from benchmarks.diagnostics.views import View
from benchmarks.procurement_run import DirectDraft
from benchmarks.procurement_score import Blind
from domain_kernel.discovery.application.schemas.compact.span_draft import _SpanDraft
from tests.support.diagnostic import PIN
from tests.support.diagnostic_records import (
    DIRECT,
    DRAFT,
    FACTS,
    MATERIAL,
    observed_witness,
    scripted_attempt,
    simulated_study,
    simulated_submission,
)


def test_close_ledger_by_profile_and_withhold_incomplete_assignments() -> None:
    study = simulated_study()
    study.preflight(at=4)
    for at in (3, 100):
        with pytest.raises(PermissionError, match="session"):
            study.preflight(at=at)
    submissions = tuple(
        simulated_submission(task, order) for order, task in enumerate(study.plan.tasks, 1)
    )
    witnesses = tuple(observed_witness(study, row) for row in submissions)
    hosted, local = study.reconcile(submissions, witnesses=witnesses)
    assert hosted.origin == local.origin == "synthetic"
    assert hosted.protocol == local.protocol == study.plan.digest()
    assert not hosted.limitations
    assert study.reconcile(submissions)[0].compact.all_successful is None
    assert hosted.direct.usable == local.compact.usable == ("mortgage",)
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
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1)
    receipt = observed_witness(study, original)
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
        rows = study.reconcile((changed,), witnesses=(observed_witness(study, changed),))
        assert rows[0].findings[0].delivery.grade is None
        assert rows[0].compact.all_successful is None


def test_a_sealed_method_cannot_change_independent_questions() -> None:
    study = simulated_study()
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
    study = simulated_study()
    cases = tuple(
        simulated_submission(task, order, missing=missing)
        for order, task in enumerate(study.plan.tasks, 1)
    )
    independent = tuple(observed_witness(study, row) for row in cases)
    for result in study.reconcile(cases, witnesses=independent):
        for arm in (result.direct, result.compact):
            assert bool(arm.vetoed) == (missing == "holiday exception")
            assert arm.all_successful is False
        assert ("critical veto" in result.limitations) == (missing == "holiday exception")
    for row in cases:
        packet = row.packet()
        assert "profile" not in packet.model_dump_json()
        assert "arm" not in packet.model_dump_json()
        omitted = next(a for a in packet.answers if a.observable == missing)
        assert omitted.handoff == ()
        assert omitted.reviewed == omitted.reopened == (FACTS[missing],)
        assert {vote.reviewer for vote in row.initial} == {"judge1", "judge2"}


def test_contradictory_votes_even_with_new_seals_are_unresolved() -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    for labels in ((), ("Holiday exception ",), ("minor note",)):
        initial = tuple(
            v.model_copy(update={"assessment": v.assessment.model_copy(update={"omitted": labels})})
            for v in row.initial
        )
        changed = row.model_copy(update={"initial": initial})
        report = study.reconcile((changed,), witnesses=(observed_witness(study, changed),))[0]
        assert report.compact.all_successful is None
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


@pytest.mark.parametrize("defect", ["elapsed", "duration", "family", "arm"])
def test_corrupt_fresh_record_cannot_grant_credit_or_misattribute_veto(defect: str) -> None:
    study = simulated_study()
    original = simulated_submission(
        study.plan.tasks[0],
        1,
        missing="minor note" if defect in ("elapsed", "duration") else "holiday exception",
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
    elif defect == "duration":
        assert original.clock is not None
        row = original.model_copy(update={"clock": original.clock.model_copy(update={"stop_s": 5})})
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
    report = study.reconcile((fresh,), witnesses=(observed_witness(study, fresh),))[0]
    # Invalid telemetry cannot clear a separately checked required omission.
    expected = False if defect in ("duration", "elapsed") else None
    assert report.compact.all_successful is expected
    assert not report.compact.vetoed
    assert not report.compact.usable
    assert report.findings[0].limitations


@pytest.mark.parametrize("stage", ["whole-graph", "targeted"])
@pytest.mark.parametrize("status", ["truncated", "failed"])
def test_failed_final_pass_cannot_hide_behind_a_shared_provider_stage(
    stage: str, status: str
) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, targeted=True)
    valid = study.reconcile((original,), witnesses=(observed_witness(study, original),))[0]
    assert valid.compact.usable == ("mortgage",)
    calls = tuple(
        call.model_copy(update={"status": status, "raw": "{"}) if call.stage == stage else call
        for call in original.work.attempts
    )
    work = original.work.model_copy(update={"attempts": calls})
    row = _regrade(original.model_copy(update={"work": work}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert not report.compact.usable
    assert "missing installed path or unmatched repair" in report.findings[0].limitations
    assert "incomplete assignment" in report.findings[0].limitations
    assert "incomplete pairs" in report.limitations


def test_conditional_repair_requires_its_own_receipt_and_positive_trigger() -> None:
    study = simulated_study()
    task = study.plan.tasks[0]
    with_gap = simulated_submission(task, 1, targeted=True)
    without = simulated_submission(task, 1)
    for left, right in ((with_gap, without), (without, with_gap)):
        row = _regrade(left.model_copy(update={"work": right.work}))
        report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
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
    assert not study.reconcile((row,), witnesses=(observed_witness(study, row),))[0].compact.usable


@pytest.mark.parametrize("start", [5, 4])
def test_host_times_must_confirm_signed_serial_order(start: int) -> None:
    study = simulated_study()
    first, second = (
        simulated_submission(task, i) for i, task in enumerate(study.plan.tasks[:2], 1)
    )
    first_receipt = observed_witness(study, first)
    second_receipt = observed_witness(study, second)
    if start == first_receipt.started_at:
        first = _regrade(first.model_copy(update={"observed_at": 13}))
        first_receipt = observed_witness(study, first).model_copy(
            update={"started_at": 8, "stopped_at": 12}
        )
    second_receipt = second_receipt.model_copy(
        update={"started_at": start, "stopped_at": start + 4}
    )
    rows = study.reconcile((first, second), witnesses=(first_receipt, second_receipt))[0]
    assert "incomplete pairs" in rows.limitations
    assert all(f.limitations == ("out of order or overlapping assignments",) for f in rows.findings)


def test_confirmed_critical_veto_survives_unknown_cost() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    row = _regrade(
        original.model_copy(
            update={"work": original.work.model_copy(update={"cost_micro_usd": None})}
        )
    )
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert report.compact.vetoed == (row.blind_id,)
    assert report.compact.all_successful is False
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
    study = simulated_study()
    for order, task in enumerate(study.plan.tasks[:2], 1):
        row = simulated_submission(task, order)
        work = row.work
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
            assert "missing or different SDK reconstruction" in changed.binding_issues(
                expected=work.conditions,
                stages=tuple(c.spec for c in calls),
                extraction_only=True,
                reconstruction=observed_witness(study, row).reconstruction,
            )
            assert not MATERIAL.matches(changed, extraction_only=True)
            assert not MATERIAL.matches(changed, extraction_only=False)


@pytest.mark.parametrize(("before", "after"), [("600.0", "0.1"), ("524288", "8")])
def test_small_observed_usage_does_not_certify_effective_deadlines_or_bytes(
    before: str, after: str
) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1)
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
        expected=work.conditions,
        stages=(first.spec, altered.spec),
        extraction_only=True,
        reconstruction=observed_witness(study, row).reconstruction,
    )
    assert issues == (
        "missing or different SDK reconstruction",
        "unverified or conflicting per-send allowance",
    )
    receipt = observed_witness(study, row)
    mismatch = receipt.model_copy(
        update={"effective_limits": receipt.effective_limits.model_copy(update={"output_bytes": 8})}
    )
    assert not study.reconcile((row,), witnesses=(mismatch,))[0].compact.usable


@pytest.mark.parametrize("stage", [DRAFT, "whole-graph", "targeted", DIRECT])
def test_valid_json_with_no_required_fields_cannot_override_a_failed_response(stage: str) -> None:
    study = simulated_study()
    index = int(stage == DIRECT)
    row = simulated_submission(study.plan.tasks[index], index + 1, targeted=True)
    calls = tuple(
        call.model_copy(update={"raw": "{}"}) if call.stage == stage else call
        for call in row.work.attempts
    )
    work = row.work.model_copy(update={"attempts": calls})
    fresh = _regrade(row.model_copy(update={"work": work}))
    report = study.reconcile((fresh,), witnesses=(observed_witness(study, fresh),))[0]
    assert not report.findings[index].delivery.complete
    assert not report.findings[index].delivery.grade
    assert report.findings[index].delivery.failed


@pytest.mark.parametrize("stage", [Stage.REVIEWED, Stage.REOPENED])
def test_unresolved_final_discrepancy_cannot_be_graded_usable(stage: Stage) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[1], 2)
    first, second = original.traces
    changed = Trace.collect(
        key=first.key,
        expected=first.expected,
        readings={
            r.stage: r.reading.model_copy(update={"value": ("collect immediately",)})
            if r.stage == stage
            else r.reading
            for r in first.rows
            if r.reading
        },
    )
    row = _regrade(original.model_copy(update={"traces": (changed, second)}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert not report.direct.usable
    assert report.direct.all_successful is not True


def test_incomplete_execution_preserves_a_witnessed_veto() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    row = _regrade(
        original.model_copy(
            update={"work": original.work.model_copy(update={"terminal": "incomplete"})}
        )
    )
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert report.compact.vetoed == (row.blind_id,)
    assert report.compact.all_successful is False
    assert not report.compact.usable


def test_installed_review_has_no_retry_even_when_measured() -> None:
    study = simulated_study()
    work = simulated_submission(study.plan.tasks[0], 1).work
    first, second = work.attempts
    payload = second.request_bytes.replace('attempt\\": 1', 'attempt\\": 2')
    assert payload != second.request_bytes
    retry = second.model_copy(update={"request_bytes": payload, "sdk_attempt": 2, "sequence": 3})
    calls = (first, second, retry)
    revised = work.model_copy(
        update={
            "attempts": calls,
            "transport_identities": tuple(c.identity for c in calls),
            "elapsed_ns": 3,
            "effective_output_limits": (8192,) * 3,
        }
    )
    assert "missing or reordered attempt" in revised.binding_issues(
        expected=work.conditions, stages=study.methods.items[0].stages, extraction_only=True
    )


@pytest.mark.parametrize("index", [0, 1])
def test_empty_provider_graph_cannot_supply_a_positive_observation(index: int) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[index], index + 1)
    work = original.work
    first = work.attempts[0]
    empty = (
        '{"proposals":[],"clarifications":[]}'
        if index
        else '{"concepts":[],"relationships":[],"questions":[],"unresolved_facets":[]}'
    )
    calls = (first.model_copy(update={"raw": empty}), *work.attempts[1:])
    row = _regrade(
        original.model_copy(update={"work": work.model_copy(update={"attempts": calls})})
    )
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert not report.findings[index].delivery.complete
    assert not report.findings[index].delivery.grade


def test_full_reconstruction_detects_changes_to_dynamic_review_fields() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, targeted=True)
    receipt = observed_witness(study, original)
    proof = receipt.reconstruction
    assert proof is not None
    work = original.work
    for i, change in ((1, "draft"), (2, "draft"), (2, "grounded_gaps")):
        attempt = work.attempts[i]
        # An alternative projection is never submitted to a model.
        packet = TypeAdapter(dict[str, JsonValue]).validate_json(attempt.request_bytes)
        context = packet["context_json"]
        assert isinstance(context, str)
        frame = TypeAdapter(dict[str, JsonValue]).validate_json(context)
        frame[change] = [{"unexpected": "unrelated book"}]
        packet["context_json"] = json.dumps(frame)
        payload = json.dumps(packet)
        assert Specification.from_payload(payload) == attempt.spec
        changed = attempt.model_copy(update={"request_bytes": payload})
        calls = (*work.attempts[:i], changed, *work.attempts[i + 1 :])
        revised = work.model_copy(
            update={"attempts": calls, "transport_identities": tuple(c.identity for c in calls)}
        )
        assert not proof.matches(revised)
        assert "missing or different SDK reconstruction" in revised.binding_issues(
            expected=work.conditions,
            stages=study.methods.items[0].stages,
            extraction_only=True,
            reconstruction=proof,
        )
        row = _regrade(original.model_copy(update={"work": revised}))
        report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
        assert report.findings[0].delivery.grade is None
        assert report.compact.all_successful is None


def test_independent_links_require_both_returns_and_terminal_support() -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1)
    original = observed_witness(study, row)
    proof = original.reconstruction
    assert proof is not None
    empty = proof.model_copy(update={"terminal": Blind(id=row.blind_id)})
    for change in (
        {"reconstruction": None},
        {"reconstruction": empty},
        {"links": ()},
        {
            "links": (
                original.links[0].model_copy(update={"quote": "not in this answer"}),
                *original.links[1:],
            )
        },
    ):
        updated = original.model_copy(update=change)
        report = study.reconcile((row,), witnesses=(updated,))[0]
        assert report.findings[0].delivery.grade is None
        assert report.compact.all_successful is None


def test_unchanged_direct_contract_refuses_duplicate_proposals_and_total_over_128() -> None:
    raw = scripted_attempt(DIRECT, 1)
    assert raw.raw is not None
    original = DirectDraft.model_validate_json(raw.raw)
    assert len(original.proposals) == len(FACTS)
    for extra, accepted in ((126, True), (127, False)):
        payload = original.model_copy(update={"clarifications": ("unsure",) * extra})
        assert raw.model_copy(update={"raw": payload.model_dump_json()}).structured() is accepted
    duplicate = original.model_copy(
        update={"proposals": (*original.proposals, original.proposals[0])}
    )
    assert not raw.model_copy(update={"raw": duplicate.model_dump_json()}).structured()


def test_compact_validation_rejects_duplicate_proposal_names_and_unresolved_facets() -> None:
    raw = scripted_attempt(DRAFT, 1)
    assert raw.raw is not None
    original = _SpanDraft.model_validate_json(raw.raw)
    for change in ({"unresolved_facets": [1]}, {"concepts": original.concepts * 2}):
        changed = original.model_copy(update=change)
        assert not raw.model_copy(update={"raw": changed.model_dump_json()}).structured()


@pytest.mark.parametrize("index", [0, 1])
def test_missing_detailed_clock_cannot_erase_confirmed_harm(index: int) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[index], index + 1, missing="holiday exception")
    row = _regrade(original.model_copy(update={"clock": None}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    arm = report.compact if index == 0 else report.direct
    assert arm.all_successful is False
    assert arm.vetoed == (row.blind_id,)
    assert arm.missing == (row.blind_id,)
    assert not arm.usable
    assert "incomplete pairs" in report.limitations


def test_late_human_omission_is_a_failed_delivery_not_a_handoff_veto() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[1], 2)
    first, second = original.traces
    changed = Trace.collect(
        key=first.key,
        expected=first.expected,
        readings={
            r.stage: r.reading.model_copy(update={"value": ()})
            if r.stage in (Stage.REVIEWED, Stage.REOPENED)
            else r.reading
            for r in first.rows
            if r.reading
        },
    )
    marks = tuple(
        v.model_copy(
            update={
                "assessment": v.assessment.model_copy(
                    update={"reviewed_gaps": ("holiday exception",)}
                )
            }
        )
        for v in original.initial
    )
    remaining = simulated_submission(
        study.plan.tasks[1], 2, missing="holiday exception"
    ).outputs.handoff
    outputs = original.outputs.model_copy(update={"reviewed": remaining, "reopened": remaining})
    row = _regrade(
        original.model_copy(
            update={"traces": (changed, second), "initial": marks, "outputs": outputs}
        )
    )
    host = observed_witness(study, row)
    assert host.checked is not None
    checked = host.checked.model_copy(update={"reviewed_gaps": ("holiday exception",)})
    report = study.reconcile((row,), witnesses=(host.model_copy(update={"checked": checked}),))[0]
    assert not report.direct.usable
    assert report.direct.all_successful is False
    assert not report.direct.vetoed
    assert report.findings[1].delivery.grade is not None


@pytest.mark.parametrize("status", ["returned", "truncated"])
def test_a_failed_edit_can_still_leave_a_confirmed_critical_omission(status: str) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    draft, edit = original.work.attempts
    calls = (draft, edit.model_copy(update={"raw": "{", "status": status}))
    work = original.work.model_copy(update={"attempts": calls, "terminal": "incomplete"})
    traces = tuple(
        Trace.collect(
            key=trace.key,
            expected=trace.expected,
            grounded_gap=None,
            readings={
                r.stage: r.reading.model_copy(update={"failure": "invalid edit"})
                if r.stage == Stage.AUTOMATED
                else r.reading
                for r in trace.rows
                if r.reading
            },
        )
        for trace in original.traces
    )
    row = _regrade(original.model_copy(update={"work": work, "traces": traces}))
    host = observed_witness(study, row)
    assert host.reconstruction is not None
    rebuilt = host.reconstruction.model_copy(
        update={"complete": False, "exchanges": tuple(c.exchange() for c in calls)}
    )
    witness = host.model_copy(update={"reconstruction": rebuilt})
    report = study.reconcile((row,), witnesses=(witness,))[0]
    assert not report.compact.usable
    assert report.compact.failures == report.compact.missing == (row.blind_id,)
    assert report.compact.vetoed == (row.blind_id,)
    assert report.compact.all_successful is False
    assert "incomplete pairs" in report.limitations


@pytest.mark.parametrize(
    ("index", "checkpoint"),
    [(0, stage) for stage in Stage]
    + [(1, stage) for stage in Stage if stage not in INVENTORY.direct_absent],
)
def test_losing_another_observation_never_clears_a_verified_handoff_veto(
    index: int, checkpoint: Stage
) -> None:
    study = simulated_study()
    task = study.plan.tasks[index]
    targeted = task.arm == "open" and checkpoint == Stage.REPAIR
    original = simulated_submission(task, index + 1, missing="holiday exception", targeted=targeted)
    first, other = original.traces
    handoff = Stage.RECONCILED if task.arm == "open" else Stage.NORMALIZED
    row = next(r for r in first.rows if r.stage == checkpoint)
    assert row.state == "observed"
    reduced = Trace.collect(
        key=first.key,
        expected=first.expected,
        grounded_gap=None if checkpoint == Stage.AUTOMATED else first.grounded_gap,
        readings={r.stage: r.reading for r in first.rows if r.reading and r.stage != checkpoint},
    )
    changed = _regrade(original.model_copy(update={"traces": (reduced, other)}))
    submission = Submission.model_validate_json(changed.model_dump_json())
    host = observed_witness(study, submission)
    result = study.reconcile((submission,), witnesses=(host,))[0]
    arm = result.direct if task.arm == "direct" else result.compact
    assert arm.missing == (submission.blind_id,)
    assert not arm.usable
    assert "incomplete pairs" in result.limitations
    if checkpoint == handoff:
        assert not arm.vetoed
        assert arm.all_successful is None
    else:
        assert arm.vetoed == (submission.blind_id,)
        assert arm.all_successful is False


def test_a_refused_window_and_a_parser_failure_survive_the_ledger_join() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[1], 2)
    reports: list[str] = []
    for terminal, reason in (
        ("ineligible", "window refused before dispatch"),
        ("failed", "input could not be parsed"),
        ("blocked", "release unavailable"),
    ):
        stopped = original.work.model_copy(
            update={
                "attempts": (),
                "transport_identities": (),
                "transport_endpoints": (),
                "effective_output_limits": (),
                "context_tokens": None,
                "terminal": terminal,
                "reason": reason,
            }
        )
        row = original.model_copy(
            update={"work": stopped, "clock": None, "traces": (), "initial": ()}
        )
        report = study.reconcile((row,))[0]
        assert report.direct.missing == (row.blind_id,)
        assert not report.direct.usable
        assert "incomplete pairs" in report.limitations
        finding = report.findings[1]
        assert finding.terminal == terminal
        assert finding.reason == reason
        assert "unknown context" in finding.limitations
        assert ("ineligible window" in finding.limitations) == (terminal == "ineligible")
        assert report.findings[0].terminal is None
        reports.append(finding.model_dump_json())
    assert len(set(reports)) == len(reports)


def test_arm_access_during_the_grading_window_invalidates_an_earlier_seal() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1)
    first, other = original.initial
    exposed = first.model_copy(update={"arm_access_at": first.sealed_at + 1})
    fresh = original.model_copy(update={"initial": (exposed, other)})
    result = study.reconcile((fresh,), witnesses=(observed_witness(study, fresh),))[0]
    assert not result.compact.usable
    assert "unresolved judgment" in result.findings[0].limitations


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("linked", [True, False])
def test_an_absent_second_probe_does_not_exonerate_a_confirmed_omission(
    index: int, *, linked: bool
) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[index], index + 1, missing="holiday exception")
    partial = _regrade(row.model_copy(update={"traces": row.traces[:1]}))
    witness = observed_witness(study, partial)
    if not linked:
        witness = witness.model_copy(update={"links": ()})
    result = study.reconcile((partial,), witnesses=(witness,))[0]
    arm = result.direct if index else result.compact
    assert arm.missing == (row.blind_id,)
    assert arm.vetoed == (row.blind_id,)
    assert arm.all_successful is False
    assert not arm.usable
    assert "incomplete pairs" in result.limitations


@pytest.mark.parametrize("variant", ["extra", "stripped", "questions"])
def test_a_hidden_unsigned_or_unsupported_proposal_cannot_collect_a_positive_grade(
    variant: str,
) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[1], 2)
    witness = observed_witness(study, row)
    proof = witness.reconstruction
    assert proof
    first, second = proof.terminal.proposals
    if variant == "extra":
        addition = first.model_copy(
            update={"id": "bad", "meaning": "Charge USD 600 on holidays", "evidence": ()}
        )
        changed = proof.terminal.model_copy(update={"proposals": (first, second, addition)})
    elif variant == "stripped":
        changed = proof.terminal.model_copy(
            update={"proposals": (first.model_copy(update={"evidence": ()}), second)}
        )
    else:
        changed = Blind(id=row.blind_id, clarifications=(first.meaning, second.meaning))
    changed_proof = proof.model_copy(update={"terminal": changed})
    conflict = witness.model_copy(update={"reconstruction": changed_proof})
    result = study.reconcile((row,), witnesses=(conflict,))[0]
    assert not result.direct.usable
    assert result.direct.all_successful is None

    # Supply the altered output itself and two fresh judgments. A new seal
    # cannot authorize unexamined additions or turn questions into assertions.
    handoff = View.from_blind(changed)
    edited = _regrade(
        row.model_copy(update={"outputs": row.outputs.model_copy(update={"handoff": handoff})})
    )
    assert edited.output_digest != row.output_digest
    updated = observed_witness(study, edited).model_copy(update={"reconstruction": changed_proof})
    if variant == "questions":
        updated = updated.model_copy(
            update={
                "links": tuple(
                    link.model_copy(update={"kind": "clarification"})
                    if link.stage == Stage.NORMALIZED
                    else link
                    for link in updated.links
                )
            }
        )
    report = study.reconcile((edited,), witnesses=(updated,))[0]
    assert "unverified or uncovered model output" in report.findings[1].limitations
    assert not report.direct.usable
    assert report.direct.all_successful is None

    # A separately judged harmful assertion must survive its subsequent removal.
    if variant == "extra":
        votes = tuple(
            v.model_copy(
                update={
                    "assessment": v.assessment.model_copy(
                        update={"unsupported_consequential": True}
                    )
                }
            )
            for v in edited.initial
        )
        sealed = edited.model_copy(update={"initial": votes})
        receipt = updated.model_copy(
            update={"submission": sealed.digest(), "checked": votes[0].assessment}
        )
        failed = study.reconcile((sealed,), witnesses=(receipt,))[0]
        assert failed.direct.vetoed == (row.blind_id,)
        assert failed.direct.all_successful is False
        assert not failed.direct.usable


def _missing_value(trace: Trace, checkpoint: Stage) -> Trace:
    return Trace.collect(
        key=trace.key,
        expected=trace.expected,
        grounded_gap=trace.grounded_gap,
        readings={
            r.stage: r.reading.model_copy(update={"value": ()})
            if r.stage == checkpoint
            else r.reading
            for r in trace.rows
            if r.reading
        },
    )


@pytest.mark.parametrize("index", [0, 1])
def test_an_empty_observation_cannot_hide_actual_first_answers(index: int) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[index], index + 1)
    traces = tuple(_missing_value(t, Stage.RAW) for t in original.traces)
    row = Submission.model_validate_json(
        _regrade(original.model_copy(update={"traces": traces})).model_dump_json()
    )
    witness = Witness.model_validate_json(observed_witness(study, row).model_dump_json())
    result = study.reconcile((row,), witnesses=(witness,))[0]
    arm = result.direct if index else result.compact
    assert not arm.usable
    assert arm.all_successful is None
    assert "unverified or uncovered model output" in result.findings[index].limitations


@pytest.mark.parametrize("index", [0, 1])
def test_positive_mark_for_the_same_fact_conflicts_with_a_claimed_omission(index: int) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[index], index + 1)
    record = observed_witness(study, original)
    handoff = Stage.NORMALIZED if index else Stage.RECONCILED
    first, other = original.traces
    assert any(
        link.stage == handoff and link.observable == first.key.observable for link in record.links
    )
    votes = tuple(
        v.model_copy(
            update={
                "assessment": v.assessment.model_copy(update={"omitted": (first.key.observable,)})
            }
        )
        for v in original.initial
    )
    row = _regrade(
        original.model_copy(
            update={"traces": (_missing_value(first, handoff), other), "initial": votes}
        )
    )
    witness = record.model_copy(update={"submission": row.digest(), "packet": row.output_digest})
    report = study.reconcile(
        (Submission.model_validate_json(row.model_dump_json()),),
        witnesses=(Witness.model_validate_json(witness.model_dump_json()),),
    )[0]
    arm = report.direct if index else report.compact
    assert not arm.usable
    assert not arm.vetoed
    assert arm.all_successful is None
    assert "unresolved judgment" in report.findings[index].limitations
