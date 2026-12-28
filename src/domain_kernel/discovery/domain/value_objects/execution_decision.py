"""One host decision or fenced stop for an exact sealed submission."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionDecision:
    """Preserve the full order of grants, withdrawals, stops and continuations."""

    invocation_id: StrategyInvocationId
    binding: ContentHash
    identity: str
    state: Literal["granted", "withdrawn", "stopped", "continued"]
    previous: str | None = None
