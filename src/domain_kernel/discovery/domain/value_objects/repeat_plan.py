"""Bind the inspected version and original intent to a single planned repeat."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class RepeatPlan:
    """Bind the inspected version and original intent to a single planned repeat."""

    run_id: DiscoveryRunId
    version: int
    invocation_id: StrategyInvocationId
    request_id: str
    previous_attempt_id: str
    planned_attempt_id: str
    intent: str
    policy: str
    issuance: str
