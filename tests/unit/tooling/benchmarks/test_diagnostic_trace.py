"""Hold the source and key fixed and vary a single observation or missing window."""

from __future__ import annotations

import pytest

from benchmarks.diagnostics.controls import EXPECTED, control, controls
from benchmarks.diagnostics.trace import Bundle, Defect, Stage, Trace, losses

PIN = "89a38ef3518be56a891434c74791d736b41647a739d3c699ea6bee6e3a822d87"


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
    assert {count for _, count in reopened.ranking()} == {1}
    with pytest.raises(ValueError, match="Changed"):
        _ = Bundle.replay(payload=payload + b" ", expected_digest=PIN)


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
        changes={Stage.RAW: (), Stage.NORMALIZED: EXPECTED[1:], Stage.CITED: EXPECTED[2:]},
    )
    assert [defect.by for defect in recovered.defects()] == ["raw", "cited"]
    with pytest.raises(ValueError, match="grounded gap"):
        _ = Trace.model_validate_json(
            recovered.model_copy(update={"grounded_gap": None}).model_dump_json()
        )


def test_failure_cannot_create_a_second_semantic_loss_or_prove_a_cause() -> None:
    prior = EXPECTED[1:]
    same = control(
        variant="persistent",
        changes={Stage.RAW: prior, Stage.CITED: prior},
        failure=Stage.NORMALIZED,
    )
    assert [loss.by for loss in same.defects()] == ["raw", "normalized"]
    later = control(
        variant="later",
        changes={Stage.RAW: prior, Stage.CITED: EXPECTED[2:]},
        failure=Stage.NORMALIZED,
    )
    assert later.defects()[-1] == Defect(after="raw", by="cited", exact=False)
