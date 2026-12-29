"""Effective stage inputs in one invocation, independent of clock and retry ordinal."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.dispatch_attempt import DispatchAttempt
    from domain_kernel.discovery.domain.value_objects.journal_read import JournalRead


@dataclass(frozen=True, slots=True, kw_only=True)
class LogicalRequest:
    """Effective stage inputs in one invocation, independent of clock and retry ordinal."""

    id: str
    run_id: DiscoveryRunId
    invocation_id: StrategyInvocationId
    issuance: str
    stage: str
    stage_pass: str
    instructions: str
    schema: str
    context: str
    evidence: str
    output_settings: str
    provider_profile: str
    policy: str
    assembled: str | None
    reservation_ids: tuple[str, ...] = ()
    attempts: tuple[DispatchAttempt, ...] = ()
    journal_reads: tuple[JournalRead, ...] = ()
    unmatched_dispatch: bool = False

    @property
    def complete_history(self) -> bool:
        """Only an intact reservation index can establish that no handoff was reserved."""
        return not self.unmatched_dispatch and len(self.reservation_ids) == len(self.attempts)

    def __post_init__(self) -> None:
        """Check attempt order, links and ownership on every restoration."""
        ids = set(self.reservation_ids)
        if len(ids) != len(self.reservation_ids) or any(
            read.attempt_id not in ids for read in self.journal_reads
        ):
            raise ValueError("Link journal reads to distinct original attempts.")
        previous = 0
        for item in self.attempts:
            ordinal = item.ordinal
            if (
                ordinal <= previous
                or ordinal > len(self.reservation_ids)
                or self.reservation_ids[ordinal - 1] != item.id
            ):
                raise ValueError("Keep the committed attempt order.")
            preceding = self.reservation_ids[ordinal - 2] if ordinal > 1 else None
            if (
                item.run_id != self.run_id
                or item.invocation_id != self.invocation_id
                or item.request_id != self.id
                or item.predecessor_id != preceding
                or item.provider_profile != self.provider_profile
            ):
                raise ValueError("Restore the original request and ordered attempt chain.")
            previous = ordinal
