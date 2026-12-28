"""Validate complete private decisions under a trusted, current host authorization."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol

from domain_kernel._evaluation.application.tasks import Seal
from domain_kernel._evaluation.domain.codec import Artifact, check
from domain_kernel._evaluation.domain.decisions import Finding, ReviewerRole, Vote, resolve_votes
from domain_kernel._evaluation.domain.observations import labels
from domain_kernel.shared.identifiers.content_hash import ContentHash


class Action(StrEnum):
    """Host grants distinguish reading from publication."""

    READ = "read"
    WRITE = "write"


@dataclass(frozen=True, slots=True, kw_only=True)
class Grant:
    """Canonical identity supplied by the host for an exact decision."""

    vote: ContentHash
    principal: str
    role: ReviewerRole
    blinded: bool
    independent: bool
    qualified: bool

    def __post_init__(self) -> None:
        _ = check(record=self)
        labels(self.principal)


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionSet(Artifact):
    """Full immutable history entry, including both first votes and any adjudication."""

    seal: Seal
    votes: Sequence[Vote]
    parent_digest: ContentHash | None = None
    format: Literal["evaluation.judgments.v1"] = field(
        default="evaluation.judgments.v1", init=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "votes", tuple(self.votes))
        _ = self.serialize()

    def findings(self) -> dict[str, Finding]:
        """Resolve only a complete set under its precise sealed review requirements."""
        expected = self.seal.digest
        if not self.votes or any(v.assignment != expected for v in self.votes):
            raise ValueError("Missing or stale judgment")
        if {v.target for v in self.votes} != {r.id for r in self.seal.reviews}:
            raise ValueError("Missing or extra decision target")
        return {
            r.id: resolve_votes(review=r, votes=[v for v in self.votes if v.target == r.id])
            for r in self.seal.reviews
        }


class Authority(Protocol):
    """The host checks the actor, action, assignment, decision sources and qualifications."""

    def authorize(self, *, record: DecisionSet, action: Action) -> Sequence[Grant]:
        """Resolve each vote to its independently verified, arm-blind principal."""
        ...


def authorize(*, record: DecisionSet, action: Action, authority: Authority) -> None:
    """Check all roles and independence at the same host checkpoint."""
    grants = tuple(authority.authorize(record=record, action=action))
    by_vote = {g.vote: g for g in grants}
    if len(grants) != len(record.votes) or len(by_vote) != len(grants):
        raise PermissionError("Incomplete grant")
    used: set[tuple[str, str]] = set()
    for vote in record.votes:
        grant = by_vote.get(vote.digest)
        if (
            not grant
            or grant.role != vote.role
            or not (grant.blinded and grant.independent and grant.qualified)
        ):
            raise PermissionError("Unauthorized, unqualified or unblinded decision")
        identity = (vote.target, grant.principal)
        if identity in used:
            raise PermissionError("Repeated reviewer identity")
        used.add(identity)
