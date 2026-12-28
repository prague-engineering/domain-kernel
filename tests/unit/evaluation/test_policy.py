"""Independently digest policies and apply hand-calculated decision boundaries."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

import domain_kernel as dk
from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.evaluation import digest
from tests.support.scoring import revised


def authorized(task: ev.ScoringTask, policy: ev.Policy) -> ev.ScoringTask:
    assert task.seal
    return replace(task, seal=replace(task.seal, policy_digest=policy.digest))


def test_policy_is_exact_frozen_and_linked() -> None:
    assert hasattr(ev, "Policy")
    task, out = orders.example(events=True)
    observed = replace(out, emissions=(*out.emissions, replace(out.emissions[2], id="duplicate")))
    assigned = orders.reseal(task=task, observed=observed)
    checks = [
        ev.Threshold(
            measure=ev.Measure.PRECISION,
            kind=dk.DefinitionKind.CONCEPT,
            minimum_bps=7510,
            tolerance_bps=10,
        )
    ]
    vetoes = [ev.Error.WRONG_JOIN]
    policy = ev.Policy(version="first", thresholds=checks, vetoes=vetoes)
    expected = digest(
        json.dumps(
            {
                "format": "evaluation.policy.v1",
                "version": "first",
                "thresholds": [
                    {
                        "measure": "precision",
                        "kind": "concept",
                        "minimum_bps": 7510,
                        "tolerance_bps": 10,
                    }
                ],
                "vetoes": ["wrong_join"],
                "required_probes": [],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    )
    before = ev.score(task=authorized(assigned, policy), observation=observed, policy=policy)
    assert before.verdict == ev.Verdict.PASS
    assert before.seal.policy_digest == expected
    saved = before.serialize()
    checks[0] = replace(checks[0], minimum_bps=7511)
    vetoes.append(ev.Error.DUPLICATE)
    assert digest(policy.serialize()) == expected
    assert before.serialize() == saved
    assert ev.Report.deserialize(payload=saved).policy == policy
    changed = replace(policy, version="next", thresholds=checks)
    with pytest.raises(ValueError, match="policy"):
        _ = ev.score(task=authorized(assigned, policy), observation=observed, policy=changed)
    next_task = authorized(assigned, changed)
    after = ev.score(task=next_task, observation=observed, policy=changed, previous=before)
    assert after.verdict == ev.Verdict.FAIL
    assert after.previous == before.digest
    assert (
        ev.score(task=next_task, observation=observed, policy=changed, previous=before).serialize()
        == after.serialize()
    )
    assert (
        ev.score(task=authorized(assigned, policy), observation=observed, policy=policy).serialize()
        == saved
    )
    with pytest.raises(ValueError, match="policy"):
        _ = replace(before, policy=changed)
    protected = revised(
        assigned, case=replace(task.case, case=replace(task.case.case, split=ev.Split.PROTECTED))
    )
    study = ev.score(task=authorized(protected, policy), observation=observed, policy=policy)
    assert study.verdict == ev.Verdict.INCOMPLETE
    with pytest.raises(ValueError, match="protected"):
        _ = ev.score(
            task=authorized(protected, changed),
            observation=observed,
            policy=changed,
            previous=study,
        )


def test_policy_known_failure_wins_and_no_threshold_is_measurement_only() -> None:
    task, out = orders.example(events=True)
    assert task.seal
    review = ev.Review(
        id="date",
        observable=ev.ObservableId("receipt"),
        group=ev.WitnessGroupId("support-receipt"),
        source=out.citations[1].location,
        purpose=ev.Purpose.CONSEQUENTIAL,
    )
    task = replace(task, seal=replace(task.seal, reviews=(review,)))
    policy = ev.Policy(
        version="study",
        thresholds=(ev.Threshold(measure=ev.Measure.RECALL, minimum_bps=1),),
        required_probes=(ev.ProbeId("join"),),
    )
    bad = replace(out, emissions=(*out.emissions[:-1], replace(out.emissions[-1], target="72")))
    for observed, status in ((out, ev.Verdict.INCOMPLETE), (bad, ev.Verdict.FAIL)):
        assigned = orders.reseal(task=task, observed=observed)
        report = ev.score(task=authorized(assigned, policy), observation=observed, policy=policy)
        assert report.verdict == status
        for advice in ("pass", "fail"):
            external = {"advice": advice, "custom_metric": 1, "grade": report}
            assert external["grade"] == report
            assert (
                ev.score(task=authorized(assigned, policy), observation=observed, policy=policy)
                == report
            )
        assert ev.score(task=assigned, observation=observed).verdict is None
        empty = replace(policy, thresholds=())
        assert (
            ev.score(task=authorized(assigned, empty), observation=observed, policy=empty).verdict
            is None
        )
    assert not hasattr(ev, "register_metric")
    assert not hasattr(ev.Report, "quality_score")
