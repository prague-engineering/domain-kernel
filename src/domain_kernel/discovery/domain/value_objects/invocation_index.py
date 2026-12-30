"""Index the request positions owned by a single run and invocation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel.discovery.domain.value_objects.request_slot import RequestSlot

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation


@dataclass(frozen=True, slots=True, kw_only=True)
class InvocationIndex:
    """Preserve ordering and ownership even if detailed headers are missing."""

    run_id: DiscoveryRunId
    id: StrategyInvocationId
    requests: tuple[RequestSlot, ...]

    @classmethod
    def capture(cls, *, reader: ReaderInvocation) -> InvocationIndex:
        """Snapshot identifiers at the same fenced write as their observations."""
        return cls(
            run_id=reader.run_id,
            id=reader.id,
            requests=tuple(
                RequestSlot(
                    id=req.id,
                    stage=req.stage,
                    stage_pass=req.stage_pass,
                    reservation_ids=req.reservation_ids,
                )
                for req in reader.requests
            ),
        )

    def check(self, *, reader: ReaderInvocation) -> None:
        """Allow gaps for inspection but reject reordered or substituted links."""
        slots = iter(self.requests)
        for request in reader.requests:
            slot = next((item for item in slots if item.id == request.id), None)
            if (
                slot is None
                or slot.stage != request.stage
                or slot.stage_pass != request.stage_pass
                or slot.reservation_ids[: len(request.reservation_ids)] != request.reservation_ids
            ):
                raise ValueError("Restore the original request positions and reservations.")
