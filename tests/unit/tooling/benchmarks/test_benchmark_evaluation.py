"""Contract checks at the actual Pydantic Evals boundary, without any model or reader."""

from dataclasses import replace
from typing import Never

import pytest
from pydantic_evals.evaluators import EvaluatorContext, ReportEvaluatorContext
from pydantic_evals.reporting import TableResult

from benchmarks.evaluation import EvaluationError, Evidence, Inventory, Measurements, evaluate

ASSIGNED = ("1" * 24, "2" * 24, "3" * 24)
PRIVATE = "private-witness-quote"


def _saved(identity: str) -> Evidence:
    return Evidence(
        identity=identity,
        delivery="failed" if identity == ASSIGNED[0] else "absent",
        assessed=False,
        measures=(("calls", 1.0),) if identity == ASSIGNED[0] else (),
    )


def test_native_dataset_keeps_execution_failures_in_the_frozen_roster() -> None:
    table = evaluate(assigned=ASSIGNED, read=_saved)
    assert table.columns == ["Assignment", "Delivery", "Assessed", "calls"]
    assert table.rows == [
        [ASSIGNED[0], "failed", False, 1],
        [ASSIGNED[1], "absent", False, None],
        [ASSIGNED[2], "absent", False, None],
    ]
    assert "Pydantic Evals" in table.title
    assert "evaluation.report.v1" in table.title


def _damage(ctx: ReportEvaluatorContext[str, Evidence, None], failure: str) -> None:
    cases = ctx.report.cases
    if failure == "report":
        raise ValueError(PRIVATE)
    if failure == "missing":
        _ = cases.pop()
    if failure == "check":
        cases[0].scores.clear()
    if failure == "duplicate":
        cases[1] = cases[0]
    if failure == "foreign":
        cases[0].inputs = PRIVATE
    if failure == "altered":
        cases[0].output = replace(cases[0].output, identity=ASSIGNED[2])


@pytest.mark.parametrize(
    "failure",
    ["task", "evaluator", "report", "check", "missing", "duplicate", "altered", "foreign"],
)
def test_failed_framework_cannot_pass_or_reenter_capture(
    failure: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    visits: list[str] = []
    calls: list[str] = []

    def damaged(identity: str) -> Evidence:
        visits.append(identity)
        if failure == "task" and identity == ASSIGNED[1]:
            raise RuntimeError(PRIVATE)
        return _saved(identity)

    def rejected(_self: Measurements, ctx: EvaluatorContext[str, Evidence, None]) -> Never:
        calls.append(ctx.inputs)
        raise RuntimeError(PRIVATE)

    inventory = Inventory.evaluate

    def corrupt(self: Inventory, ctx: ReportEvaluatorContext[str, Evidence, None]) -> TableResult:
        _damage(ctx, failure)
        return inventory(self, ctx)

    if failure == "evaluator":
        monkeypatch.setattr(Measurements, "evaluate", rejected)
    monkeypatch.setattr(Inventory, "evaluate", corrupt)
    with pytest.raises(EvaluationError) as caught:
        _ = evaluate(assigned=ASSIGNED, read=damaged)
    assert tuple(visits) == ASSIGNED
    if failure == "evaluator":
        assert tuple(calls) == ASSIGNED
    assert caught.value.assigned == ASSIGNED
    if failure == "task":
        assert caught.value.affected == (ASSIGNED[1],)
    assert PRIVATE not in str(caught.value) + repr(capsys.readouterr())


def test_no_arbitrary_case_names_or_duplicate_inputs() -> None:
    for inventory in ((PRIVATE,), (*ASSIGNED, ASSIGNED[0])):
        with pytest.raises(EvaluationError):
            _ = evaluate(assigned=inventory, read=_saved)


def test_join_uses_opaque_identity_even_if_cases_finish_out_of_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inventory = Inventory.evaluate

    def reversed_results(
        self: Inventory, ctx: ReportEvaluatorContext[str, Evidence, None]
    ) -> TableResult:
        ctx.report.cases.reverse()
        return inventory(self, ctx)

    monkeypatch.setattr(Inventory, "evaluate", reversed_results)
    table = evaluate(assigned=ASSIGNED, read=_saved)
    assert tuple(r[0] for r in table.rows) == ASSIGNED


@pytest.mark.parametrize(
    "damage", ["veto", "marker", "bool", "missing", "extra", "header", "title"]
)
def test_table_is_verified_in_full_before_export(
    monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    render = Inventory.evaluate

    def alter(self: Inventory, ctx: ReportEvaluatorContext[str, Evidence, None]) -> TableResult:
        table = render(self, ctx)
        match damage:
            case "veto":
                table.rows[0][-1] = 0
            case "marker":
                table.rows[0][1] = PRIVATE
            case "bool":
                table.rows[0][2] = 0
            case "missing":
                _ = table.rows[0].pop()
            case "extra":
                table.rows[0].append(PRIVATE)
            case "header":
                table.columns[-1] = PRIVATE
            case "title":
                table.title = PRIVATE
            case _:
                pytest.fail(damage)
        return table

    def known(identity: str) -> Evidence:
        return replace(_saved(identity), measures=(("veto", 1.0),))

    monkeypatch.setattr(Inventory, "evaluate", alter)
    with pytest.raises(EvaluationError) as caught:
        _ = evaluate(assigned=ASSIGNED, read=known)
    assert PRIVATE not in str(caught.value)
    assert caught.value.assigned == ASSIGNED


@pytest.mark.parametrize("damage", ["metadata", "expected", "reason", "label"])
def test_only_the_validated_native_table_can_escape(
    monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    render = Inventory.evaluate
    untouched = evaluate(assigned=ASSIGNED, read=_saved)

    def inject(self: Inventory, ctx: ReportEvaluatorContext[str, Evidence, None]) -> TableResult:
        table = render(self, ctx)
        first = ctx.report.cases[0]
        if damage == "metadata":
            object.__setattr__(first, "metadata", PRIVATE)
        elif damage == "expected":
            object.__setattr__(first, "expected_output", PRIVATE)
        elif damage == "reason":
            first.scores["calls"].reason = PRIVATE
        else:
            first.labels["delivery"].reason = PRIVATE
        return table

    with monkeypatch.context() as patch:
        patch.setattr(Inventory, "evaluate", inject)
        result = evaluate(assigned=ASSIGNED, read=_saved)
        assert PRIVATE not in repr(result)
        assert type(result) is TableResult
        assert result == untouched
    assert evaluate(assigned=ASSIGNED, read=_saved) == untouched


@pytest.mark.parametrize("field", ["score", "assertion", "output"])
def test_equal_values_with_wrong_case_types_do_not_confirm_evidence(
    monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    render = Inventory.evaluate

    def inject(self: Inventory, ctx: ReportEvaluatorContext[str, Evidence, None]) -> TableResult:
        table = render(self, ctx)
        first = ctx.report.cases[0]
        if field == "score":
            object.__setattr__(first.scores["calls"], "value", True)
        elif field == "assertion":
            object.__setattr__(first.assertions["assessed"], "value", 0)
        else:
            first.output = replace(first.output, assessed=0)
        return table

    monkeypatch.setattr(Inventory, "evaluate", inject)
    with pytest.raises(EvaluationError) as error:
        _ = evaluate(assigned=ASSIGNED, read=_saved)
    assert error.value.affected == (ASSIGNED[0],)
