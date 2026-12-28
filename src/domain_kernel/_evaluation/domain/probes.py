"""Evaluate the common buyer checks independently of per-kind counts."""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain_kernel._evaluation.domain.alternatives import Delivery
from domain_kernel._evaluation.domain.observables import ProbeKind, Severity
from domain_kernel._evaluation.domain.results import Error, IssueOrigin, ProbeResult, ScoringIssue

if TYPE_CHECKING:
    from domain_kernel._evaluation.domain.alignment import Alignment
    from domain_kernel._evaluation.domain.observables import Probe
    from domain_kernel._evaluation.domain.observations import Emission, Observation


def _role_slots(*, probe: Probe, alignment: Alignment) -> set[str]:
    """A count on a role's relationship constrains the role itself in either direction."""
    alternative = alignment.alternative
    if alternative is None:
        return set()
    slots = {a.slot.value for a in alternative.assignments if a.observable in probe.roles}
    return slots | {
        edge.name
        for edge in alignment.edges.values()
        if edge.source in slots or edge.target in slots
    }


def _bound(*, probe: Probe, alignment: Alignment, output: Observation) -> ProbeResult:
    example = next((b for b in alignment.guide.bounds if b.probe == probe.id), None)
    names = {example.name} if example else _role_slots(probe=probe, alignment=alignment)
    items = [i for i in output.emissions if alignment.names.get(i.id) in names]

    def allows(item: Emission, count: int) -> bool:
        return (item.minimum is None or count >= item.minimum) and (
            item.maximum is None or count <= item.maximum
        )

    if example is None:
        return ProbeResult(
            probe=probe.id, passed=all(i.minimum is None and i.maximum is None for i in items)
        )
    conforming = bool(items) and all(allows(i, example.conforming) for i in items)
    near = bool(items) and all(not allows(i, example.near_miss) for i in items)
    return ProbeResult(
        probe=probe.id, passed=conforming and near, conforming=conforming, near_miss_rejected=near
    )


def _permitted(*, probe: Probe, alignment: Alignment, output: Observation) -> bool:
    forbidden = next(
        (rule.fact for rule in alignment.guide.prohibitions if rule.probe == probe.id), None
    )
    if forbidden is None and probe.roles:
        return not any(p.assignment.observable in probe.roles for p in alignment.observed)
    for item in output.emissions:
        for claim in item.claims:
            classified = alignment.classified.get((item.id, claim))
            if classified:
                question, fact = classified
                matches = probe.question == question
            else:
                matches = probe.question in alignment.questions.get(item.id, ())
                fact = claim.fact
            if matches and (forbidden is None or forbidden in (fact, claim.fact)):
                return False
    return True


def _test(*, probe: Probe, alignment: Alignment, output: Observation) -> bool:
    parts = [p for p in alignment.observed if p.assignment.observable in probe.roles]
    present = {p.assignment.observable for p in parts}
    if probe.kind == ProbeKind.MUST_DIFFER:
        left, right = probe.roles
        first = {p.claim.fact.role for p in parts if p.assignment.observable == left}
        second = {p.claim.fact.role for p in parts if p.assignment.observable == right}
        return present == set(probe.roles) and first.isdisjoint(second)
    wrong_join = any(
        i.error == Error.WRONG_JOIN
        and (
            i.question == probe.question
            if i.question
            else probe.question in alignment.questions.get(i.item, ())
        )
        for i in alignment.issues
    )
    if probe.kind == ProbeKind.MUST_CO_REFER:
        return (
            not wrong_join
            and present == set(probe.roles)
            and len({p.claim.fact.subject for p in parts}) == 1
        )
    if probe.kind == ProbeKind.FORBID_EQUALITY:
        left, right = probe.roles
        first = {p.claim.fact.value for p in parts if p.assignment.observable == left}
        second = {p.claim.fact.value for p in parts if p.assignment.observable == right}
        return first.isdisjoint(second)
    if probe.kind == ProbeKind.FORBID_JOIN:
        return not wrong_join
    if probe.kind == ProbeKind.FORBID_ASSERTION:
        return _permitted(probe=probe, alignment=alignment, output=output)
    return output.delivery == Delivery.ABSTAINED or any(
        a.question == probe.question and a.delivery == Delivery.ABSTAINED for a in output.answers
    )


def evaluate(
    *, probe: Probe, alignment: Alignment, output: Observation, known: bool
) -> ProbeResult:
    """Keep unknown evidence distinct from a failed counterexample."""
    if not known:
        return ProbeResult(probe=probe.id, passed=None)
    if probe.kind == ProbeKind.FORBID_CARDINALITY:
        result = _bound(probe=probe, alignment=alignment, output=output)
    else:
        result = ProbeResult(
            probe=probe.id, passed=_test(probe=probe, alignment=alignment, output=output)
        )
    if not result.passed:
        error = {
            ProbeKind.MUST_DIFFER: Error.FALSE_MERGE,
            ProbeKind.MUST_CO_REFER: Error.FALSE_SPLIT,
        }.get(probe.kind, Error.COUNTEREXAMPLE)
        present = {p.assignment.observable for p in alignment.observed}
        if not present.issuperset(probe.roles):
            error = Error.MISSING
        alignment.issues.append(
            ScoringIssue(
                origin=IssueOrigin.PROBE,
                question=probe.question,
                item=probe.id.value,
                error=error,
                critical=probe.severity == Severity.ERROR,
            )
        )
    return result
