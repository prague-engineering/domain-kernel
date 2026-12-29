"""Independent expected task times and harm classifications."""

import pytest

from benchmarks.diagnostics.grading import (
    Assessment,
    Clock,
    Delivery,
    Interval,
    Panel,
    Summary,
    Vote,
    active_seconds,
    paired_interval,
)
from benchmarks.diagnostics.study import Criteria, Finding
from tests.support.diagnostic import PIN, plan, rule

INTERVALS: tuple[Interval, ...] = (
    ("search", 0, 180),
    ("waiting", 180, 360),
    ("correction", 360, 540),
    ("confirmation", 540, 600),
)
CONFIRMED = Clock(setup_s=80, training_s=90, intervals=INTERVALS, end="confirmed", stop_s=600)
ORDINARY = Assessment(
    omitted=("optional note",),
    critical=(),
    integrity_regression=False,
    unsupported_consequential=False,
    reviewed_gaps=(),
    failed_probes=(),
    unsupported=(),
)
CRITICAL = ORDINARY.model_copy(update={"omitted": ("holiday exception",)})


def test_clocks() -> None:
    assert active_seconds(INTERVALS) == 7 * 60
    assert (CONFIRMED.completion_s, CONFIRMED.waiting_s) == (600, 180)
    assert CONFIRMED.within(rule())
    for end in ("abandoned", "timeout", "failed", "censored"):
        clock = Clock(
            setup_s=0, training_s=0, intervals=(("inspection", 0, 240),), end=end, stop_s=240
        )
        assert not clock.within(rule())
        assert clock.completion_s is None
        assert clock.stop_s == 4 * 60
    for start in (179, 181):
        with pytest.raises(ValueError, match="overlap"):
            _ = active_seconds((("search", 0, 180), ("waiting", start, 360)))
    with pytest.raises(ValueError, match="confirmation"):
        _ = Clock(setup_s=0, training_s=0, intervals=(), end="confirmed", stop_s=0)


def test_qualified_blind_grading_and_adjudication() -> None:
    panel = Panel(
        blind_id="0" * 24,
        output_digest=PIN,
        authors=("author",),
        qualified=("A", "B", "C", "author", " a "),
        ambiguous=False,
        consequential=False,
    )
    first = Vote(
        reviewer="A",
        blind_id="0" * 24,
        output_digest=PIN,
        sealed_at=2,
        arm_access_at=None,
        peer_access_at=None,
        assessment=ORDINARY,
        rationale="Only a note",
    )
    second = first.model_copy(update={"reviewer": "B", "assessment": CRITICAL})
    assert panel.resolve(initial=(first,)) == ORDINARY
    for change in (
        {"reviewer": "author"},
        {"blind_id": "1" * 24},
        {"reviewer": "unqualified"},
        {"arm_access_at": 1},
        {"peer_access_at": 2},
    ):
        with pytest.raises(ValueError, match=r"independent|Prior access"):
            _ = panel.resolve(initial=(first.model_copy(update=change),))
    for strict in (
        panel.model_copy(update={"ambiguous": True}),
        panel.model_copy(update={"consequential": True}),
    ):
        final = second.model_copy(
            update={
                "reviewer": "C",
                "sealed_at": 4,
                "peer_access_at": 3,
                "rationale": "Exception absent at handoff",
            }
        )
        with pytest.raises(ValueError, match="Incomplete"):
            _ = strict.resolve(initial=(first,))
        for resolution in (
            None,
            first,
            final.model_copy(update={"reviewer": " a "}),
            final.model_copy(update={"peer_access_at": 1}),
        ):
            with pytest.raises(ValueError, match=r"independent|adjudication"):
                _ = strict.resolve(initial=(first, second), resolution=resolution)
        exposed = first.model_copy(update={"arm_access_at": 3})
        with pytest.raises(ValueError, match="independent"):
            _ = strict.resolve(initial=(exposed, second), resolution=final)
        assert strict.resolve(initial=(first, second), resolution=final) == CRITICAL
        assert first.assessment == ORDINARY


def test_both_arms_veto_even_after_fast_successful_correction() -> None:
    for arm in ("open", "direct"):
        corrected = Delivery(
            blind_id=arm,
            family="holiday",
            grade=CRITICAL,
            clock=CONFIRMED,
            complete=True,
            cost_micro_usd=0,
        )
        assigned = {arm: "holiday"}
        veto = Summary.measure(rule=rule(), assigned=assigned, results=(corrected,))
        assert veto.minimum_met is False
        assert veto.vetoed == (arm,)
        ordinary = corrected.model_copy(update={"grade": ORDINARY})
        assert Summary.measure(rule=rule(), assigned=assigned, results=(ordinary,)).minimum_met
        for field in ("cost_micro_usd", "clock", "grade"):
            incomplete = ordinary.model_copy(update={field: None})
            assert (
                Summary.measure(rule=rule(), assigned=assigned, results=(incomplete,)).minimum_met
                is None
            )
        incomplete = Summary.measure(
            rule=rule(),
            assigned={**assigned, "failure": "other", "variant": "holiday"},
            results=(ordinary,),
        )
        assert (incomplete.assigned, incomplete.usable, incomplete.missing) == (
            2,
            (),
            ("failure", "variant"),
        )
    assert paired_interval(differences=(0,) * 6, rule=rule()) is None
    precise = paired_interval(differences=(0,) * 4000, rule=rule())
    assert precise is not None
    assert -rule().half_width < precise[0] < precise[1] < rule().half_width


def test_a_missing_required_observation_cannot_be_outvoted_by_successes() -> None:
    rows = tuple(
        Delivery(
            blind_id=str(i),
            family=str(i),
            grade=ORDINARY,
            clock=CONFIRMED,
            complete=i > 0,
            cost_micro_usd=0,
        )
        for i in range(6)
    )
    result = Summary.measure(
        rule=rule(), assigned={row.blind_id: row.family for row in rows}, results=rows
    )
    assert result.missing == ("0",)
    assert result.minimum_met is None
    late = ORDINARY.model_copy(update={"reviewed_gaps": ("Holiday Exception ",)})
    assert not late.veto(rule())
    both = rule().model_copy(update={"critical_reviewed_gaps": ("holiday exception",)})
    assert late.veto(both)
    assert CRITICAL.veto(both)
    assert not rows[1].model_copy(update={"grade": late}).usable(rule())


def test_measure_resource_increases_and_require_the_full_band() -> None:

    rows = tuple(
        (
            task,
            Finding(
                terminal="complete",
                reason="observed",
                delivery=Delivery(
                    blind_id=task.blind_id,
                    family="test",
                    grade=ORDINARY,
                    clock=CONFIRMED,
                    complete=True,
                    cost_micro_usd=50001 if task.arm == "direct" else 0,
                ),
                limitations=(),
            ),
        )
        for task in plan().tasks[:2]
    )
    signed = rule()
    result = Criteria.compare(rows=rows, rule=signed, interval=(-0.05, 0.06))
    assert result.extra_cost_micro_usd == signed.cost_delta_micro_usd + 1
    assert not result.resources_within_rule
    assert result.noninferior
    assert not result.equivalent
    assert not result.meaningful
    assert Criteria.compare(rows=rows, rule=signed, interval=(-0.05, 0.05)).equivalent
    assert Criteria.compare(rows=rows, rule=signed, interval=(0.10, 0.20)).meaningful


def test_adjacent_edits_count_as_one_episode() -> None:
    clock = Clock(
        setup_s=0,
        training_s=0,
        intervals=(("correction", 0, 10), ("correction", 10, 20), ("confirmation", 20, 21)),
        end="confirmed",
        stop_s=21,
    )
    assert clock.within(rule().model_copy(update={"max_corrections": 1}))
    assert not clock.within(rule().model_copy(update={"max_corrections": 0}))
