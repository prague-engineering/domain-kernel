"""Separate explicit uncertainty, conflict evidence and conditional answer error."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel._evaluation.domain.alternatives import Delivery
from domain_kernel._evaluation.domain.results import (
    Error,
    IssueOrigin,
    Ratio,
    ScoringIssue,
    unknown,
)

if TYPE_CHECKING:
    from domain_kernel._evaluation.domain.alignment import Alignment
    from domain_kernel._evaluation.domain.grading import Conflict
    from domain_kernel._evaluation.domain.observations import Alert, Observation
    from domain_kernel.discovery.domain.identifiers.question_id import QuestionId


@dataclass(frozen=True, slots=True, kw_only=True)
class Questions:
    """Different eligibility sets for each question-level measurement."""

    appropriate: Ratio
    wrongful: Ratio
    detection: Ratio
    alerts: Ratio
    errors: Ratio


def _correct(*, conflict: Conflict, alert: Alert, alignment: Alignment) -> bool:
    found = {alignment.proof.resolved.get(c) for c in alert.citations}
    both = {conflict.first, conflict.second}
    return found.issuperset(both) or (
        bool(found.intersection(both))
        and alert.precedence is not None
        and conflict.precedence == alert.precedence
    )


def assign_questions(
    *, alignment: Alignment, output: Observation, assigned: set[QuestionId]
) -> None:
    """Bind unmapped claims to their stated question, or the sole question in scope."""
    withheld = {a.question for a in output.answers if a.delivery != Delivery.DELIVERED}
    for item in output.emissions:
        if item.id in alignment.excluded:
            continue
        affected = alignment.questions.get(item.id, set())
        if item.question is not None:
            if item.question not in assigned or (affected and affected != {item.question}):
                raise ValueError("Incompatible emission question")
            affected = {item.question}
        if not affected:
            if len(assigned) != 1:
                raise ValueError("Supply the question for unmapped emissions")
            affected = assigned
        for question in sorted(affected & withheld, key=lambda q: q.value):
            alignment.issues.append(
                ScoringIssue(
                    item=item.id, question=question, error=Error.CONTRADICTION, critical=True
                )
            )
        alignment.questions[item.id] = affected


def questions(
    *, alignment: Alignment, output: Observation, assigned: set[QuestionId], measured: bool
) -> Questions:
    """Do not infer an abstention from a missed answer."""
    if not measured:
        missing = unknown(reason="unavailable stage or mapping")
        return Questions(
            appropriate=missing, wrongful=missing, detection=missing, alerts=missing, errors=missing
        )
    guide = alignment.guide
    negative = set(guide.unanswerable) if alignment.required else assigned
    positive = assigned - negative
    abstained = {a.question for a in output.answers if a.delivery == Delivery.ABSTAINED}
    if output.delivery == Delivery.ABSTAINED:
        abstained = assigned
    answered = {a.question for a in output.answers if a.delivery == Delivery.DELIVERED}
    for questions_for_item in alignment.questions.values():
        answered.update(questions_for_item - abstained)
    recovered = alignment.recovered()
    errors = negative | {o.question for o in alignment.required if o.id not in recovered}
    for issue in alignment.issues:
        if issue.question is not None:
            errors.add(issue.question)
        elif issue.origin == IssueOrigin.EMISSION:
            errors.update(alignment.questions.get(issue.item, ()))
    conflicts = {(c.question, c.id): c for c in guide.conflicts}
    alerts = [(answer.question, a) for answer in output.answers for a in answer.alerts]
    correct = [
        a.conflict
        for q, a in alerts
        if (c := conflicts.get((q, a.conflict)))
        and _correct(conflict=c, alert=a, alignment=alignment)
    ]
    return Questions(
        appropriate=Ratio(numerator=len(abstained & negative), denominator=len(negative)),
        wrongful=Ratio(numerator=len(abstained & positive), denominator=len(positive)),
        errors=Ratio(numerator=len(answered & errors), denominator=len(answered)),
        detection=Ratio(numerator=len(set(correct)), denominator=len(conflicts)),
        alerts=Ratio(numerator=len(correct), denominator=len(alerts)),
    )
