"""Hold the source and key fixed and vary a single observation or missing window."""

from __future__ import annotations

import pytest

from benchmarks.diagnostics.controls import EXPECTED, control, controls
from benchmarks.diagnostics.trace import Bundle, Defect, Stage, Trace, losses

PIN = "01fbb79a9e3121a7b268b9afd99e2d8467848af97cce3206eeb9ef8a3dd9ca07"


def test_missing_selection_bounds_loss_and_keeps_adjacent_damage() -> None:
    stages = (
        ("parsed", "ok"),
        ("selected", None),
        ("issued", "omitted"),
        ("raw", "reversed"),
        ("reviewed", "ok"),
    )
    assert losses(stages=stages) == (("parsed", "issued"), ("issued", "raw"))
    fixed = {trace.key.variant: trace for trace in controls().traces}
    assert fixed["gap"].defects() == (Defect(after="parsed", by="issued", exact=False),)
    assert fixed["adjacent"].defects() == (
        Defect(after="parsed", by="selected", exact=True),
        Defect(after="selected", by="issued", exact=True),
    )


def test_sealed_positive_and_adverse_replay() -> None:
    source = controls()
    payload = source.model_dump_json().encode()
    reopened = Bundle.replay(payload=payload, expected_digest=PIN)
    assert reopened == source
    baseline, *changes = reopened.traces
    assert not baseline.defects()
    assert baseline.expected == (
        "quote:80",
        "invoice:95",
        "except holiday",
        "no levy",
        "carrier unknown",
    )
    assert [trace.defects()[0].by for trace in changes] == [
        "parsed",
        "selected",
        "issued",
        "raw",
        "normalized",
        "admitted",
        "reconciled",
        "repair",
        "reviewed",
        "reviewed",
        "selected",
        "issued",
    ]
    assert len({trace.key.family for trace in reopened.traces}) == 1
    with pytest.raises(ValueError, match="Changed"):
        _ = Bundle.replay(payload=payload + b" ", expected_digest=PIN)


def test_terminal_results_cannot_be_relabelled_as_first() -> None:
    trace = controls().traces[0]
    text = trace.model_dump_json()
    assert text.count('"phase":"terminal"') == len((Stage.ADMITTED, Stage.RECONCILED))
    with pytest.raises(ValueError, match="inventory"):
        _ = Trace.model_validate_json(text.replace('"phase":"terminal"', '"phase":"first"', 1))


def test_missing_first_pass_cannot_be_exempted() -> None:
    trace = control(variant="undocumented", changes={Stage.RAW: None})
    assert next(row.state for row in trace.rows if row.stage == Stage.RAW) == "unobserved"
    changed = trace.model_dump_json().replace("unobserved", "not applicable")
    with pytest.raises(ValueError, match="inventory"):
        _ = Trace.model_validate_json(changed)
    with pytest.raises(ValueError, match="branch"):
        _ = Trace.collect(key=trace.key, expected=EXPECTED, readings={}, grounded_gap=False)
    with pytest.raises(ValueError, match="inventory"):
        _ = Trace.model_validate_json(
            trace.model_copy(update={"rows": trace.rows[1:]}).model_dump_json()
        )


def test_partial_recovery_is_not_new_damage_but_a_relapse_is() -> None:
    recovered = control(
        variant="partial",
        changes={Stage.RAW: (), Stage.CITED: EXPECTED[1:], Stage.BINDING: EXPECTED[2:]},
    )
    assert [defect.by for defect in recovered.defects()] == ["raw", "binding"]
    with pytest.raises(ValueError, match="grounded gap"):
        _ = Trace.model_validate_json(
            recovered.model_copy(update={"grounded_gap": None}).model_dump_json()
        )


def test_failure_cannot_create_a_second_semantic_loss_or_prove_a_cause() -> None:
    prior = EXPECTED[1:]
    same = control(
        variant="persistent",
        changes={Stage.RAW: prior, Stage.BINDING: prior},
        failure=Stage.CITED,
    )
    assert [loss.by for loss in same.defects()] == ["raw"]
    assert any(r.stage == Stage.CITED and r.state == "failed" for r in same.rows)
    later = control(
        variant="later",
        changes={Stage.RAW: prior, Stage.BINDING: EXPECTED[2:]},
        failure=Stage.CITED,
    )
    assert later.defects()[-1] == Defect(after="raw", by="binding", exact=False)


def test_reversed_surviving_roles_are_independent_of_an_omission() -> None:
    original = EXPECTED[:2]
    reversed_pair = tuple(reversed(original))
    trace = control(
        variant="mixed",
        changes={
            Stage.SELECTED: original,
            Stage.ISSUED: reversed_pair,
            Stage.RAW: (*reversed_pair, *EXPECTED[2:]),
        },
    )
    assert trace.defects() == (
        Defect(after="parsed", by="selected", exact=True),
        Defect(after="selected", by="issued", exact=True),
    )
    hidden = control(
        variant="mixed-gap",
        changes={
            Stage.SELECTED: original,
            Stage.ISSUED: None,
            Stage.RAW: (*reversed_pair, "new"),
        },
    )
    assert hidden.defects()[-1] == Defect(after="selected", by="raw", exact=False)


def test_new_reversals_are_recorded_even_during_partial_recovery() -> None:
    a, b, c, *rest = EXPECTED
    trace = control(
        variant="two-orderings",
        changes={
            Stage.SELECTED: (b, a, c, *rest),
            Stage.ISSUED: (c, b, a, *rest),
            Stage.RAW: (c, a, b, *rest),
            Stage.CITED: (a, c, b, *rest),
        },
    )
    assert [loss.by for loss in trace.defects()] == ["selected", "issued"]


def test_an_extra_duplicate_does_not_invent_an_order_change() -> None:
    first, second, *rest = EXPECTED
    row = control(
        variant="double",
        changes={
            Stage.SELECTED: (first, first, second, *rest),
            Stage.ISSUED: (first, second, first, *rest),
            Stage.RAW: (second, first, first, *rest),
        },
    )
    assert [loss.by for loss in row.defects()] == ["selected", "raw"]
