"""Offline comparisons of two immutable grades. Does not select, run or replay a reader."""

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Literal

from domain_kernel._evaluation.application.scoring import Report
from domain_kernel._evaluation.application.tasks import Seal
from domain_kernel._evaluation.domain.codec import Artifact
from domain_kernel._evaluation.domain.identifiers import ObservableId
from domain_kernel._evaluation.domain.observations import Fact, Kind
from domain_kernel._evaluation.domain.results import IssueOrigin, Ratio, ScoringIssue, unknown
from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class Comparison(Artifact):
    """Keep provenance, semantic overlap, damage and integrity changes independent."""

    before: Seal
    after: Seal
    before_report: ContentHash
    after_report: ContentHash
    agreement: Ratio
    gained: tuple[ObservableId, ...] | None
    lost: tuple[ObservableId, ...] | None
    critical_gained: tuple[ObservableId, ...] | None
    critical_lost: tuple[ObservableId, ...] | None
    added: tuple[ScoringIssue, ...]
    removed: tuple[ScoringIssue, ...]
    critical_added: tuple[ScoringIssue, ...]
    critical_removed: tuple[ScoringIssue, ...]
    format: Literal["evaluation.comparison.v1"] = field(
        default="evaluation.comparison.v1", init=False
    )


def _eligible(*, left: Seal, right: Seal) -> bool:
    return (
        left.manifest == right.manifest
        and left.guide_digest == right.guide_digest
        and left.family == right.family
        and left.track == right.track
        and left.split == right.split
        and left.scope.profile == right.scope.profile
        and left.scope.allowance == right.scope.allowance
        and left.policy_digest == right.policy_digest
    )


type _IssueKey = tuple[Kind | None, ScoringIssue, frozenset[Fact]]
type _Occurrences = Counter[tuple[_IssueKey, ScoringIssue]]


def _occurrences(*, report: Report) -> _Occurrences:
    """Keep local IDs for attribution, but compare errors by slot and affected assertion."""
    items = {item.id: item for item in report.observation.emissions}
    parts: dict[tuple[str, str], set[Fact]] = {}
    for item in items.values():
        for claim in item.claims:
            parts.setdefault((item.id, claim.part), set()).add(claim.fact)
    assertions = {part: frozenset(facts) for part, facts in parts.items()}
    occurrences: _Occurrences = Counter()
    for issue in report.issues:
        key: _IssueKey = (None, issue, frozenset())
        if issue.origin == IssueOrigin.EMISSION:
            item = items[issue.item]
            location = replace(issue, item=item.name, question=issue.question or item.question)
            affected = assertions[item.id, issue.part] if issue.part else frozenset[Fact]()
            key = (item.kind, location, affected)
        occurrences[key, issue] += 1
    return occurrences


def _difference(*, current: _Occurrences, prior: _Occurrences) -> tuple[ScoringIssue, ...]:
    """Cancel exact occurrences first so a surviving ID never hides a new duplicate."""
    renamed = Counter(key for key, _ in (prior - current).elements())
    changes: list[ScoringIssue] = []
    for key, issue in (current - prior).elements():
        if renamed[key]:
            renamed[key] -= 1
        else:
            changes.append(issue)
    return tuple(changes)


def compare_reports(*, before: Report, after: Report) -> Comparison:
    """Compute Jaccard similarity over independently supported meanings only."""
    if before.question_ids != after.question_ids or not _eligible(
        left=before.seal, right=after.seal
    ):
        raise ValueError("Incompatible assignments")
    gained = lost = None
    if before.supported is None or after.supported is None:
        agreement = unknown(reason="missing observation or unresolved mapping")
    else:
        left, right = set(before.supported), set(after.supported)
        agreement = Ratio(numerator=len(left & right), denominator=len(left | right))
        gained = tuple(o for o in after.recovered if o not in before.recovered)
        lost = tuple(o for o in before.recovered if o not in after.recovered)
    earlier = _occurrences(report=before)
    later = _occurrences(report=after)
    added = _difference(current=later, prior=earlier)
    removed = _difference(current=earlier, prior=later)
    return Comparison(
        before=before.seal,
        after=after.seal,
        before_report=before.digest,
        after_report=after.digest,
        agreement=agreement,
        gained=gained,
        lost=lost,
        critical_gained=tuple(o for o in gained if o in before.critical_missed)
        if gained is not None
        else None,
        critical_lost=tuple(o for o in lost if o in after.critical_missed)
        if lost is not None
        else None,
        added=added,
        removed=removed,
        critical_added=tuple(i for i in added if i.critical),
        critical_removed=tuple(i for i in removed if i.critical),
    )
