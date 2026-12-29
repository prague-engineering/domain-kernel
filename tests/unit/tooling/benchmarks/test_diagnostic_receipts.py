"""Cross-check synthetic independent receipts against the sealed work and decisions."""

import pytest

from benchmarks.diagnostics.grading import Interval
from benchmarks.diagnostics.study import Submission, Witness
from benchmarks.diagnostics.trace import Stage, Trace
from tests.support.diagnostic_records import observed_witness, simulated_study, simulated_submission


def _sealed(submission: Submission) -> Submission:
    """Reissue fictitious seals including all proposed changes."""
    row = submission.model_copy(update={"output_digest": submission.packet().digest()})
    return Submission.model_validate_json(
        row.model_copy(
            update={
                "initial": tuple(
                    vote.model_copy(update={"output_digest": row.evidence_digest()})
                    for vote in row.initial
                )
            }
        ).model_dump_json()
    )


def _change(trace: Trace, stage: Stage, **updates: object) -> Trace:
    return Trace.collect(
        key=trace.key,
        expected=trace.expected,
        grounded_gap=trace.grounded_gap,
        readings={
            r.stage: r.reading.model_copy(update=updates) if r.stage == stage else r.reading
            for r in trace.rows
            if r.reading
        },
    )


@pytest.mark.parametrize(
    ("index", "stage"),
    [(0, "other"), (1, "other"), (0, "procurement_direct"), (1, "schema-compact-draft")],
)
def test_conflicting_stage_stays_in_its_own_assignment(index: int, stage: str) -> None:
    study = simulated_study()
    rows = [simulated_submission(t, i) for i, t in enumerate(study.plan.tasks, 1)]
    sealed = tuple(observed_witness(study, r) for r in rows)
    subject = rows[index]
    work = subject.work
    first, *others = work.attempts
    send = first.model_copy(update={"spec": first.spec.model_copy(update={"stage": stage})})
    rows[index] = _sealed(
        subject.model_copy(update={"work": work.model_copy(update={"attempts": (send, *others)})})
    )
    for witnesses in (sealed, tuple(observed_witness(study, r) for r in rows)):
        hosted, local = study.reconcile(tuple(rows), witnesses=witnesses)
        assert hosted.compact.assigned == hosted.direct.assigned == 1
        assert "changed request or model" in hosted.findings[index].limitations
        assert not hosted.findings[index].delivery.complete
        assert hosted.findings[1 - index].delivery.complete
        assert local.direct.usable == local.compact.usable == ("mortgage",)


@pytest.mark.parametrize("stage", [Stage.AUTOMATED, Stage.REPAIR])
def test_empty_edit_cannot_create_a_new_exact_loss(stage: Stage) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, targeted=stage == Stage.REPAIR)
    first, second = original.traces
    changed = _change(first, stage, value=())
    assert changed.defects()[0].exact
    row = _sealed(original.model_copy(update={"traces": (changed, second)}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert not report.compact.usable
    assert "missing installed path or unmatched repair" in report.findings[0].limitations
    checked = report.findings[0].diagnostics[0]
    assert stage in checked.gaps
    assert not checked.losses
    assert report.ranking() == ()


@pytest.mark.parametrize(
    ("stage", "elapsed_ns"),
    [
        (Stage.RAW, 2),
        (Stage.REPAIR, 0),
        (Stage.NORMALIZED, 3_600_000_000_000),
        (Stage.REVIEWED, 4_000_000_001),
    ],
)
def test_impossible_stage_measurement_withholds_utility(stage: Stage, elapsed_ns: int) -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, targeted=True)
    first, second = original.traces
    changed = _change(first, stage, elapsed_ns=elapsed_ns)
    row = _sealed(original.model_copy(update={"traces": (changed, second)}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert not report.compact.usable
    assert report.compact.missing == (row.blind_id,)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    ("intervals", "handoff_ns", "allowed"),
    [
        ((("correction", 0, 1), ("waiting", 1, 3), ("confirmation", 3, 4)), 3_000_000_000, False),
        ((("omission", 0, 1), ("correction", 1, 3), ("confirmation", 3, 4)), 1_000_000_000, False),
        ((("inspection", 0, 1), ("correction", 1, 3), ("confirmation", 3, 4)), 1_000_000_000, True),
        ((("search", 0, 1), ("correction", 1, 3), ("confirmation", 3, 4)), 1_000_000_001, False),
        ((("waiting", 0, 1), ("correction", 1, 3), ("confirmation", 3, 4)), None, False),
        ((("waiting", 0, 1), ("correction", 1, 3), ("confirmation", 3, 4)), 999_999_999, False),
        ((("waiting", 0, 3), ("confirmation", 3, 4)), 3_000_000_000, True),
        ((("waiting", 0, 3), ("confirmation", 3, 4)), 3_000_000_001, False),
        ((("waiting", 0, 3), ("confirmation", 3, 4)), 4_000_000_001, False),
    ],
)
def test_handoff_precedes_answer_dependent_work(
    index: int, intervals: tuple[Interval, ...], handoff_ns: int | None, *, allowed: bool
) -> None:
    study = simulated_study()
    edit = any(a == "correction" for a, _, _ in intervals)
    original = simulated_submission(
        study.plan.tasks[index], index + 1, missing="minor note" if edit else None
    )
    assert original.clock
    # The first response arrives after one or three seconds. The host independently
    # records when the complete answer actually became available to the reviewer.
    elapsed = 3_000_000_000 if intervals[0][0] == "correction" else 1_000_000_000
    sends = original.work.attempts
    first = sends[0].model_copy(update={"elapsed_ns": elapsed - len(sends) + 1})
    work = original.work.model_copy(update={"elapsed_ns": elapsed, "attempts": (first, *sends[1:])})
    traces = tuple(_change(t, Stage.RAW, elapsed_ns=first.elapsed_ns) for t in original.traces)
    clock = original.clock.model_copy(update={"intervals": intervals})
    row = _sealed(original.model_copy(update={"work": work, "clock": clock, "traces": traces}))
    receipt = observed_witness(study, row).model_copy(update={"handoff_ns": handoff_ns})
    host = Witness.model_validate_json(receipt.model_dump_json())
    report = study.reconcile((row,), witnesses=(host,))[0]
    arm = report.direct if index else report.compact
    assert bool(arm.usable) == allowed
    assert bool(arm.missing) != allowed


def test_missing_handoff_time_does_not_clear_a_witnessed_omission() -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    receipt = observed_witness(study, row).model_copy(update={"handoff_ns": None})
    report = study.reconcile((row,), witnesses=(receipt,))[0]
    assert report.compact.vetoed == report.compact.missing == (row.blind_id,)


@pytest.mark.parametrize(
    "label", ["omitted", "critical", "integrity_regression", "unsupported_consequential"]
)
@pytest.mark.parametrize("resolution", ["pending", "retracted", "preserved"])
def test_disagreement_on_a_minor_probe_cannot_clear_unanimous_harm(
    label: str, resolution: str
) -> None:
    study = simulated_study()
    original = simulated_submission(
        study.plan.tasks[0], 1, missing="holiday exception" if label == "omitted" else None
    )
    a, b = original.initial
    harm = a.assessment
    if label != "omitted":
        harm = harm.model_copy(update={label: ("reversal",) if label == "critical" else True})
    initial = (
        a.model_copy(update={"assessment": harm}),
        b.model_copy(
            update={"assessment": harm.model_copy(update={"failed_probes": ("minor note",)})}
        ),
    )
    arbiter = (
        None
        if resolution == "pending"
        else b.model_copy(
            update={
                "assessment": harm
                if resolution == "preserved"
                else harm.model_copy(
                    update={label: () if label in ("omitted", "critical") else False}
                ),
                "reviewer": "arbiter",
                "peer_access_at": 26,
                "sealed_at": 27,
                "rationale": "Minor probe was supported",
            }
        )
    )
    row = _sealed(original.model_copy(update={"initial": initial, "resolution": arbiter}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert report.compact.vetoed == (row.blind_id,)
    assert report.compact.minimum_met is False
    assert not report.compact.usable
    assert bool(report.compact.missing) == (resolution != "preserved")
    assert (report.findings[0].delivery.grade is not None) == (resolution == "preserved")


@pytest.mark.parametrize("screened_at", [None, 9, 10, 25])
def test_unwitnessed_or_mistimed_blinding_screen_cannot_supply_a_grade(
    screened_at: int | None,
) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1)
    host = observed_witness(study, row).model_copy(update={"screened_at": screened_at})
    report = study.reconcile((row,), witnesses=(host,))[0]
    assert not report.compact.usable
    assert report.findings[0].delivery.grade is None


@pytest.mark.parametrize("match", [None, False])
@pytest.mark.parametrize("missing", ["holiday exception", "minor note"])
def test_hidden_quote_conflict_withholds_utility_but_preserves_a_confirmed_veto(
    missing: str, *, match: bool | None
) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1, missing=missing)
    host = observed_witness(study, row).model_copy(update={"quotations_match": match})
    report = study.reconcile((row,), witnesses=(host,))[0]
    assert not report.compact.usable
    assert report.compact.missing == (row.blind_id,)
    assert bool(report.compact.vetoed) == (missing == "holiday exception")


@pytest.mark.parametrize("invalid", ['"1"', "true", "1.0"])
def test_raw_direct_citation_is_strict_without_changing_the_reader(invalid: str) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[1], 2)
    send = row.work.attempts[0]
    assert send.raw is not None
    changed = send.raw.replace('"citation": 1', f'"citation": {invalid}')
    assert changed != send.raw
    assert not send.model_copy(update={"raw": changed}).structured()


def test_late_adjudication_invalidates_only_the_disputed_finding() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[1], 2, missing="holiday exception")
    first, other = original.initial
    second = other.model_copy(
        update={
            "assessment": other.assessment.model_copy(update={"failed_probes": ("minor note",)})
        }
    )
    late = first.model_copy(
        update={
            "reviewer": "arbiter",
            "peer_access_at": 26,
            "sealed_at": study.authority.expires_at,
        }
    )
    row = _sealed(original.model_copy(update={"initial": (first, second), "resolution": late}))
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert report.direct.vetoed == report.direct.missing == (row.blind_id,)
    assert report.findings[1].delivery.grade is None


def test_conflicting_mark_on_a_different_fact_does_not_clear_a_confirmed_omission() -> None:
    study = simulated_study()
    original = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception")
    host = observed_witness(study, original)
    holiday, minor = original.traces
    changed = _change(minor, Stage.RECONCILED, value=())
    row = _sealed(original.model_copy(update={"traces": (holiday, changed)}))
    receipt = host.model_copy(update={"submission": row.digest(), "packet": row.output_digest})
    report = study.reconcile((row,), witnesses=(receipt,))[0]
    assert report.compact.vetoed == report.compact.missing == (row.blind_id,)
    assert report.findings[0].delivery.grade is None


def test_rank_only_agreed_edits_bound_to_actual_work() -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1, missing="holiday exception", targeted=True)
    host = observed_witness(study, row)
    initial = study.reconcile((row,), witnesses=(host,))[0]
    assert initial.ranking() == (("raw", 1),)
    assert not initial.findings[0].diagnostics[0].gaps
    first, *other = host.edits
    for marks in (
        tuple(other),
        (first, first, *other),
        (first.model_copy(update={"exchange": "4" * 64}), *other),
        (first.model_copy(update={"before": ("unrelated",)}), *other),
        (first.model_copy(update={"proposed": ("invented",)}), *other),
    ):
        altered = host.model_copy(update={"edits": marks})
        report = study.reconcile((row,), witnesses=(altered,))[0]
        assert report.compact.missing == report.compact.vetoed == (row.blind_id,)
        assert Stage.AUTOMATED in report.findings[0].diagnostics[0].gaps
        assert report.ranking() == (("raw", 1),)
