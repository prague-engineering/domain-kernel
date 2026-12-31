"""Compare restart and clock ordering with a separate bounded integer model."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

import domain_kernel as dk
from domain_kernel.discovery.domain.value_objects.execution_budget import ExecutionBudget


@given(
    st.lists(
        st.tuples(st.integers(0, 30), st.integers(0, 30), st.booleans()), min_size=1, max_size=20
    )
)
def test_deadlines_never_replenish(steps: list[tuple[int, int, bool]]) -> None:
    limits = (
        dk.Client(
            config=dk.ClientConfiguration(
                inference=dk.InferencePolicy(run_timeout_seconds=120, stage_timeout_seconds=60)
            )
        )
        .inspect_configuration()
        .limits
    )
    now = datetime(2026, 1, 1, tzinfo=UTC)
    budget = ExecutionBudget.start(limits=limits, now=now).begin(
        key="reader", name="draft", limits=limits
    )
    original = budget.stages[0].expires
    spent = 0
    for wall, elapsed, restart in steps:
        now += timedelta(seconds=wall)
        local = 0 if restart else elapsed
        spent += max(wall, local)
        budget = budget.observe(now=now, elapsed=local, limits=limits)
        assert budget.verified
        assert budget.run.remaining == max(0, 120 - spent)
        assert budget.stages[0].remaining == max(0, 60 - spent)
        assert budget.begin(key="reader", name="draft", limits=limits) is budget
        assert budget.stages[0].expires == original


def test_unverifiable_time_stays_unavailable() -> None:
    limits = dk.Client().inspect_configuration().limits
    now = datetime(2026, 1, 1, tzinfo=UTC)
    budget = ExecutionBudget.start(limits=limits, now=now)
    earlier = replace(budget, run=replace(budget.run, expires=now + timedelta(seconds=1)))
    assert earlier.observe(now=now, elapsed=0, limits=limits).run.remaining == 1
    for invalid in (
        budget.observe(now=now - timedelta(seconds=1), elapsed=1, limits=limits),
        budget.observe(now=None, elapsed=1, limits=limits),
        replace(budget, run=replace(budget.run, expires=None)),
        replace(budget, run=replace(budget.run, remaining=None)),
    ):
        assert not invalid.observe(now=now, elapsed=1, limits=limits).verified
