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
SCORING = f"domain-kernel {version('domain-kernel')} / evaluation.report.v1 / diagnostic.v6"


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
        cases = {c.name: c.output for c in ctx.report.cases}
        return _table(tuple(cases[key] for key in self.assigned if key in cases))


def _table(rows: tuple[Evidence, ...]) -> TableResult:
    columns = sorted({key for row in rows for key, _ in row.measures})
    return TableResult(
        title=f"Discovery evidence · Pydantic Evals {FRAMEWORK} · {SCORING}",
        columns=["Assignment", "Delivery", "Assessed", *columns],
        rows=[
            [r.identity, r.delivery, r.assessed, *map(dict(r.measures).get, columns)] for r in rows
        ],
    )


class EvaluationError(ValueError):
    """Retain the assigned IDs on any framework error. Never relay an exception payload."""

    def __init__(self, reason: str, assigned: tuple[str, ...]) -> None:
        """Keep the original assignment inventory available for independent recovery."""
        super().__init__(reason)
        self.assigned: tuple[str, ...] = assigned
        self.affected: tuple[str, ...] = assigned


def evaluate(*, assigned: tuple[str, ...], read: Callable[[str], Evidence]) -> TableResult:
    """Expose only the approved native table. Keep case details inside the offline run."""
    if (
        not assigned
        or len(set(assigned)) != len(assigned)
        or not all(re.fullmatch("[0-9a-f]{24}", k) for k in assigned)
    ):
        raise EvaluationError("Invalid assignment roster", ())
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
    return _verify(report, assigned, observed)


def _verify(
    report: EvaluationReport[str, Evidence, None],
    assigned: tuple[str, ...],
    observed: dict[str, Evidence],
) -> TableResult:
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
        or table.model_dump_json() != _table(tuple(observed[k] for k in assigned)).model_dump_json()
    ):
        raise EvaluationError("Changed report schema or evidence", assigned)
    for case in report.cases:
        expected = observed[case.name]
        if (
            case.inputs != case.name
            or case.output != expected
            or case.output.assessed is not expected.assessed
            or any(isinstance(v, bool) for _, v in case.output.measures)
            or case.evaluator_failures
            or case.assertions.keys() != {"assessed"}
            or case.assertions["assessed"].value is not expected.assessed
            or {k: v.value for k, v in case.labels.items()} != {"delivery": expected.delivery}
            or any(isinstance(v.value, bool) for v in case.scores.values())
            or {k: v.value for k, v in case.scores.items()} != dict(expected.measures)
        ):
            error = EvaluationError("Changed identity or failed evidence check", assigned)
            error.affected = (case.name,)
            raise error
    # Detach the approved fields from the mutable report and its internal annotations.
    return TableResult.model_validate_json(table.model_dump_json())
