"""One source, reader, request or admission checkpoint in durable run order."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
    from domain_kernel.reconciliation.domain.identifiers.alignment_id import AlignmentId
    from domain_kernel.sources.domain.identifiers.source_id import SourceId
    from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscoveryStep:
    """One source, reader, request or admission checkpoint in durable run order."""

    id: str
    order: int
    operation: Literal[
        "source", "reader", "request", "admission", "alignment", "coverage", "questions", "mapping"
    ]
    dispatch: Literal["unreserved", "possible", "observed", "opaque", "unknown", "local"]
    completed: bool
    invocation_id: StrategyInvocationId | None = None
    request_id: str | None = None
    attempt_ids: tuple[str, ...] = ()
    outcome: str | None = None
    measurement_source: Literal["sdk", "unknown"] = "sdk"
    replay: ReplayAvailability | None = None
    draft_id: DiscoveryDraftId | None = None
    source_id: SourceId | None = None
    revision_id: SourceRevisionId | None = None
    alignment_id: AlignmentId | None = None

    @property
    def last_attempt_id(self) -> str | None:
        """Identify the latest reservation without implying a successful send."""
        return self.attempt_ids[-1] if self.attempt_ids else None
