"""Only facts checked against the sealed key can affect the technical result."""

import pytest
from pydantic import ValidationError

from benchmarks.diagnostics.grading import Clock, Vote
from tests.support.diagnostic_records import observed_witness, simulated_study, simulated_submission


def test_measure_setup_and_wait_without_credit_for_early_stop() -> None:
    clock = Clock(setup_s=80, waiting_s=180, end="complete", stop_s=600)
    assert clock.completion_s == clock.stop_s
    for end in ("timeout", "failed", "cancelled", "abandoned", "ineligible"):
        stopped = Clock(setup_s=80, waiting_s=10, end=end, stop_s=240)
        assert stopped.stop_s == 4 * 60
        assert stopped.completion_s is None
    with pytest.raises(ValidationError, match="Waiting"):
        _ = Clock(setup_s=80, waiting_s=241, end="timeout", stop_s=240)


@pytest.mark.parametrize(
    "change",
    [
        {"reviewer": "reader"},
        {"reviewer": "author"},
        {"reviewer": "judge2"},
        {"reviewer": "unassigned"},
        {"blind_id": "0" * 24},
        {"output_digest": "a" * 64},
        {"arm_access_at": 1},
        {"peer_access_at": 25},
        {"sealed_at": 19},
        {"sealed_at": 100},
    ],
)
def test_preassigned_checks_must_remain_independent(change: dict[str, object]) -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[0], 1)
    first, second = row.initial
    altered = Vote.model_validate({**first.model_dump(), **change})
    row = row.model_copy(update={"initial": (altered, second)})
    report = study.reconcile((row,), witnesses=(observed_witness(study, row),))[0]
    assert report.compact.missing
    assert not report.findings[0].delivery.grade


def test_two_advisory_readings_cannot_replace_the_source_check() -> None:
    study = simulated_study()
    row = simulated_submission(study.plan.tasks[1], 2, missing="holiday exception")
    for approved in (None,):
        host = observed_witness(study, row).model_copy(update={"checked": approved})
        report = study.reconcile((row,), witnesses=(host,))[0]
        assert report.direct.missing
        assert not report.direct.vetoed
        assert not report.ranking()
    false = tuple(
        v.model_copy(
            update={"assessment": v.assessment.model_copy(update={"critical": ("reversal",)})}
        )
        for v in row.initial
    )
    changed = row.model_copy(update={"initial": false})
    report = study.reconcile((changed,), witnesses=(observed_witness(study, changed),))[0]
    assert report.direct.missing
    assert report.direct.vetoed == (row.blind_id,)
    assert report.findings[1].delivery.grade is None
