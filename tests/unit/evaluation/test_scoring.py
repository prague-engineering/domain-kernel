"""Hand counts from the orders-07 sources and private key."""

from dataclasses import replace

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

import domain_kernel as dk
from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev
from tests.support.evaluation import digest


def test_scoring_is_available_and_requires_the_sealed_observation() -> None:
    assert hasattr(ev, "score")
    task, observed = orders.example(events=False)
    report = ev.score(task=task, observation=observed)
    assert report.recall == ev.Ratio(numerator=3, denominator=3)
    assert report.seal.output_digest == digest(observed.serialize())
    with pytest.raises(ValueError, match="seal"):
        _ = ev.score(task=replace(task, seal=None), observation=observed)
    with pytest.raises(ValueError, match="seal"):
        _ = ev.score(task=task, observation=replace(observed, emissions=()))
    with pytest.raises(ValueError, match="guide"):
        _ = ev.score(
            task=replace(task, guide=replace(task.guide, meanings=())), observation=observed
        )
    assert ev.score(task=task, observation=observed).serialize() == report.serialize()


@pytest.mark.parametrize("events", [False, True])
def test_scoring_uses_one_alternative(*, events: bool) -> None:
    task, observed = orders.example(events=events)
    report = ev.score(task=task, observation=observed)
    assert report.complete
    assert not report.issues
    assert report.seal.alternative == ev.AlternativeId("events" if events else "attributes")
    assert report.recall == ev.Ratio(numerator=3, denominator=3)
    assert len(report.probes) == len(task.key.expectations.probes)
    assert all(row.passed for row in report.probes)
    for kind, n in (
        (dk.DefinitionKind.CONCEPT, 3 if events else 1),
        (dk.DefinitionKind.RELATIONSHIP, 2 if events else 0),
    ):
        row = report.counts(kind=kind)
        assert row.precision == row.recall == ev.Ratio(numerator=n, denominator=n)
        assert (row.precision.reason is None) == bool(n)
    assert ev.Report.deserialize(payload=report.serialize(), expected_hash=report.digest) == report


@pytest.fixture(scope="module")
def scoring_inputs() -> tuple[ev.ScoringTask, ev.Observation, ev.Report]:
    """Prepare the frozen inputs once. Each example builds and seals its own observation."""
    task, observed = orders.example(events=True)
    other, attributes = orders.example(events=False)
    return task, observed, ev.score(task=other, observation=attributes)


@example(permutation=[2, 0, 3, 1, 4], copies=0, inverse=True)
@given(
    permutation=st.permutations((0, 1, 2, 3, 4)),
    copies=st.integers(min_value=0, max_value=5),
    inverse=st.booleans(),
)
def test_scoring_order_duplicate_and_approved_inverse(
    scoring_inputs: tuple[ev.ScoringTask, ev.Observation, ev.Report],
    *,
    permutation: list[int],
    copies: int,
    inverse: bool,
) -> None:
    task, observed, reference = scoring_inputs
    items = list(observed.emissions)
    if inverse:
        items[-1] = replace(items[-1], name="has_receipt", source="o", target="r")
    emitted = tuple(items[i] for i in permutation) + tuple(
        replace(items[2], id=f"copy{i}") for i in range(copies)
    )
    changed = replace(observed, emissions=emitted)
    sealed = orders.reseal(task=task, observed=changed)
    report = ev.score(task=sealed, observation=changed)
    restored = ev.Observation.deserialize(payload=changed.serialize(), expected_hash=changed.digest)
    assert ev.score(task=sealed, observation=restored).serialize() == report.serialize()
    assert ev.compare_reports(before=reference, after=report).agreement == ev.Ratio(
        numerator=3, denominator=3
    )
    assert report.recall == ev.Ratio(numerator=3, denominator=3)
    assert report.counts(kind=dk.DefinitionKind.CONCEPT).precision == ev.Ratio(
        numerator=3, denominator=3 + copies
    )
    assert report.counts(kind=dk.DefinitionKind.RELATIONSHIP).precision == ev.Ratio(
        numerator=2, denominator=2
    )
    assert sum(i.error == ev.Error.DUPLICATE for i in report.issues) == copies


def test_empty_delivery_has_no_precision_and_zero_required_recovery() -> None:
    task, observed = orders.example(events=False)
    empty = replace(observed, emissions=(), citations=())
    report = ev.score(task=orders.reseal(task=task, observed=empty), observation=empty)
    precision = report.counts(kind=dk.DefinitionKind.CONCEPT).precision
    assert precision == ev.Ratio(numerator=0, denominator=0)
    assert precision.reason == "empty denominator"
    assert report.recall == ev.Ratio(numerator=0, denominator=3)
