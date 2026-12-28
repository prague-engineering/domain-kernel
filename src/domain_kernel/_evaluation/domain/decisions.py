"""Private decision identities, first judgments and exact dispute references."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from domain_kernel._evaluation.domain.codec import Artifact, check
from domain_kernel._evaluation.domain.identifiers import ObservableId, WitnessGroupId
from domain_kernel._evaluation.domain.observations import labels
from domain_kernel._evaluation.domain.sources import Locator
from domain_kernel.shared.identifiers.content_hash import ContentHash


class Purpose(StrEnum):
    """The custodian must identify consequential labels before grading."""

    ROUTINE = "routine"
    CONSEQUENTIAL = "consequential"
    AMBIGUOUS = "ambiguous"
    THRESHOLD = "threshold"
    MAPPING = "mapping"


class ReviewerRole(StrEnum):
    """An asserted role requires independent host confirmation."""

    GRADER = "grader"
    ADJUDICATOR = "adjudicator"


class Finding(StrEnum):
    """A human judgment can withhold credit but cannot bypass a deterministic failure."""

    ACCEPT = "accept"
    REJECT = "reject"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True, kw_only=True)
class Review:
    """One required decision with its exact private evidence reference."""

    id: str
    observable: ObservableId | None
    group: WitnessGroupId | None
    source: Locator
    purpose: Purpose

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.id)


@dataclass(frozen=True, slots=True, kw_only=True)
class Vote(Artifact):
    """The assignment digest covers the complete target, blind output and selected form."""

    assignment: ContentHash
    target: str
    reviewer: str
    role: ReviewerRole
    verdict: Finding
    rationale: str
    disputes: Sequence[ContentHash] = ()
    format: Literal["evaluation.vote.v1"] = field(default="evaluation.vote.v1", init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "disputes", tuple(self.disputes))
        _ = check(record=self)
        labels(self.target, self.reviewer, self.rationale)


def resolve_votes(*, review: Review, votes: Sequence[Vote]) -> Finding:
    """Refuse extra decisions as well as insufficient review."""
    first = [v for v in votes if v.role == ReviewerRole.GRADER]
    third = [v for v in votes if v.role == ReviewerRole.ADJUDICATOR]
    expected = 1 if review.purpose == Purpose.ROUTINE else 2
    if (
        len(first) != expected
        or any(v.disputes for v in first)
        or len({v.reviewer for v in votes}) != len(votes)
    ):
        raise ValueError("Missing or repeated first judgment")
    disagreement = len({v.verdict for v in first}) > 1
    if disagreement or review.purpose == Purpose.MAPPING:
        if (
            len(third) != 1
            or len(third[0].disputes) != expected
            or set(third[0].disputes) != {v.digest for v in first}
        ):
            raise ValueError("Require one independent adjudication of the exact decisions")
        return third[0].verdict
    if third:
        raise ValueError("Unexpected adjudication")
    return first[0].verdict
