"""Synthetic custodian helpers. Reissue seals after legitimate input changes only."""

from dataclasses import replace

from development.public_api.consumers import evaluation as orders
from domain_kernel import evaluation as ev


def revised(
    task: ev.ScoringTask,
    *,
    key: ev.Expectations | None = None,
    guide: ev.Guide | None = None,
    case: ev.PreparedCase | None = None,
    alternative: str | None = None,
) -> ev.ScoringTask:
    if task.seal is None:
        raise ValueError("Missing seal")
    prepared = case or task.case
    bound = (key or task.key.expectations).bind(case=prepared)
    guide = guide or task.guide
    selected = ev.AlternativeId(alternative) if alternative else task.seal.alternative
    seal = replace(
        task.seal,
        manifest=bound.manifest(case=prepared),
        family=prepared.case.family,
        track=prepared.case.track,
        split=prepared.case.split,
        alternative=selected if bound.expectations.required else None,
        guide_digest=guide.digest,
    )
    return ev.ScoringTask(case=prepared, key=bound, guide=guide, seal=seal)


def grade(task: ev.ScoringTask, observed: ev.Observation) -> ev.Report:
    return ev.score(task=orders.reseal(task=task, observed=observed), observation=observed)


def ratio(n: int, d: int) -> ev.Ratio:
    return ev.Ratio(numerator=n, denominator=d)


def empty(task: ev.ScoringTask) -> ev.ScoringTask:
    return revised(
        task,
        key=ev.Expectations(
            required=(),
            alternatives=(),
            probes=(),
            rubric=task.key.expectations.rubric,
            outcome=ev.Outcome.ABSTENTION,
        ),
        guide=ev.Guide(meanings=(), unanswerable=(orders.QUESTION,)),
    )
