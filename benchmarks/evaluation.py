"""One Pydantic Evals boundary for sealed discovery evidence. No reader dependencies."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from importlib.metadata import version
from importlib.util import find_spec
from typing import TYPE_CHECKING, Literal, override

from pydantic import InstanceOf

if TYPE_CHECKING:
    from collections.abc import Callable

if find_spec("pydantic_evals") is None:
    raise RuntimeError("Pydantic Evals is required. Install the locked maintainer dependencies.")

from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import (
    Evaluator,
    EvaluatorContext,
    EvaluatorOutput,
    ReportEvaluator,
    ReportEvaluatorContext,
)
from pydantic_evals.reporting import EvaluationReport, TableResult

FRAMEWORK = version("pydantic-evals")
SCORING = f"domain-kernel {version('domain-kernel')} / evaluation.report.v1 / diagnostic.v4"


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    """Only opaque identities, fixed labels and numeric measurements cross this boundary."""

    identity: str
    delivery: Literal["complete", "incomplete", "failed", "blocked", "ineligible", "absent"]
    assessed: bool
    measures: tuple[tuple[str, float], ...]


class Measurements(Evaluator[str, Evidence, None]):
    """Publish recorded values. Undefined measurements stay absent."""

    @override
    def evaluate(self, ctx: EvaluatorContext[str, Evidence, None]) -> EvaluatorOutput:
        return {
            "delivery": ctx.output.delivery,
            "assessed": ctx.output.assessed,
            **dict(ctx.output.measures),
        }


@dataclass
class Inventory(ReportEvaluator[str, Evidence, None]):
    """Keep operational delivery and assessment coverage separate."""

    assigned: tuple[str, ...]

    @override
    def evaluate(self, ctx: ReportEvaluatorContext[str, Evidence, None]) -> TableResult:
        cases = {c.name: c for c in ctx.report.cases}
        columns = sorted({key for c in ctx.report.cases for key in c.scores})
        return TableResult(
            title=f"Discovery evidence · Pydantic Evals {FRAMEWORK} · {SCORING}",
            columns=["Assignment", "Delivery", "Assessed", *columns],
            rows=[
                [
                    c.name,
                    c.output.delivery,
                    c.output.assessed,
                    *(c.scores[k].value if k in c.scores else None for k in columns),
                ]
                for identity in self.assigned
                if (c := cases.get(identity)) is not None
            ],
        )


class EvaluationError(ValueError):
    """Retain the assigned IDs on any framework error. Never relay an exception payload."""

    def __init__(self, reason: str, assigned: tuple[str, ...]) -> None:
        """Keep the original assignment inventory available for independent recovery."""
        super().__init__(reason)
        self.assigned: tuple[str, ...] = assigned
        self.affected: tuple[str, ...] = assigned


def evaluate(
    *, assigned: tuple[str, ...], read: Callable[[str], Evidence]
) -> EvaluationReport[str, Evidence, None]:
    """Run the mandatory checks once per opaque assignment, with no retries or exports."""
    if (
        not assigned
        or len(set(assigned)) != len(assigned)
        or not all(re.fullmatch("[0-9a-f]{24}", k) for k in assigned)
    ):
        raise EvaluationError("Empty or duplicate assignment", assigned)
    if find_spec("logfire") is not None:
        raise EvaluationError("Use the isolated environment without telemetry exporters", assigned)
    observed: dict[str, Evidence] = {}
    started: set[str] = set()

    def inspect_saved(identity: str) -> Evidence:
        if identity not in assigned or identity in started:
            raise ValueError("Unexpected evaluation identity")
        started.add(identity)
        try:
            row = read(identity)
        except Exception:  # noqa: BLE001 -- Never send private error text to tracing or callers.
            raise ValueError("Saved evidence check failed") from None
        if row.identity != identity:
            raise ValueError("Changed evidence identity")
        observed[identity] = row
        return row

    suite = Dataset[str, InstanceOf[Evidence], None](
        name="sealed-discovery",
        cases=[Case(name=k, inputs=k) for k in assigned],
        evaluators=[Measurements()],
        report_evaluators=[Inventory(assigned=assigned)],
    )
    try:
        report = asyncio.run(
            suite.evaluate(
                inspect_saved,
                progress=False,
                max_concurrency=1,
                repeat=1,
                retry_task=None,
                retry_evaluators=None,
            )
        )
    except Exception:  # noqa: BLE001 -- Never send private error text to tracing or callers.
        raise EvaluationError("Framework failed during evaluation", assigned) from None
    _verify(report, assigned, observed)
    return report


def _verify(
    report: EvaluationReport[str, Evidence, None],
    assigned: tuple[str, ...],
    observed: dict[str, Evidence],
) -> None:
    identifiers = [c.name for c in report.cases] + [f.name for f in report.failures]
    if len(identifiers) != len(assigned) or set(identifiers) != set(assigned):
        raise EvaluationError("Missing, duplicate or foreign evaluation result", assigned)
    if report.failures:
        failed = {c.name for c in report.failures if c.name == c.inputs}
        error = EvaluationError("Saved evidence task failed", assigned)
        error.affected = tuple(k for k in assigned if k in failed) or assigned
        raise error
    if report.report_evaluator_failures or len(report.analyses) != 1:
        raise EvaluationError("Missing inventory report", assigned)
    table = report.analyses[0]
    if (
        observed.keys() != set(assigned)
        or not isinstance(table, TableResult)
        or tuple(row[0] for row in table.rows if row) != assigned
    ):
        raise EvaluationError("Unbound or missing report identity", assigned)
    positions = {k: i for i, k in enumerate(assigned)}
    report.cases.sort(key=lambda c: positions[c.name])
    for case in report.cases:
        expected = observed[case.name]
        if (
            case.inputs != case.name
            or case.output != expected
            or case.evaluator_failures
            or {k: v.value for k, v in case.assertions.items()} != {"assessed": expected.assessed}
            or {k: v.value for k, v in case.labels.items()} != {"delivery": expected.delivery}
            or {k: v.value for k, v in case.scores.items()} != dict(expected.measures)
        ):
            error = EvaluationError("Changed identity or failed evidence check", assigned)
            error.affected = (case.name,)
            raise error
