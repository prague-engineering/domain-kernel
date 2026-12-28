"""Offline comparisons of two immutable grades. Does not select, run or replay a reader."""

from dataclasses import dataclass, field
from typing import Literal

from domain_kernel._evaluation.application.scoring import Report
from domain_kernel._evaluation.application.tasks import Seal
from domain_kernel._evaluation.domain.codec import Artifact
from domain_kernel._evaluation.domain.identifiers import ObservableId
from domain_kernel._evaluation.domain.results import Ratio, ScoringIssue, unknown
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
    added = tuple(i for i in after.issues if i not in before.issues)
    removed = tuple(i for i in before.issues if i not in after.issues)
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
