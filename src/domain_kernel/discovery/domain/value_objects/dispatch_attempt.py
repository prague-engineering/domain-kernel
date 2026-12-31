"""One committed possible handoff and only observations attributable to it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from domain_kernel.discovery.domain.policies.execution_time_policy import ExecutionTimePolicy

if TYPE_CHECKING:
    from datetime import datetime

    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.provider_report import ProviderReport
    from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability


@dataclass(frozen=True, slots=True, kw_only=True)
class DispatchAttempt:
    """One committed possible handoff and only observations attributable to it."""

    id: str
    run_id: DiscoveryRunId
    invocation_id: StrategyInvocationId
    request_id: str
    ordinal: int
    trigger: Literal["initial", "retry", "review", "repair", "resumption", "fresh"]
    predecessor_id: str | None
    lease_generation: str
    provider_profile: str
    client_request_id: str | None
    transport: str | None
    assembled_instructions: str
    assembled_schema: str
    started_at: datetime
    ceiling_bytes: int
    replay: ReplayAvailability
    report: ProviderReport
    outcome: Literal[
        "possible",
        "received",
        "success",
        "invalid",
        "truncated",
        "timeout",
        "cancelled",
        "failed",
        "oversize",
        "denied",
    ] = "possible"
    uncertain: bool = True
    ended_at: datetime | None = None
    elapsed_seconds: float | None = None
    response: str | None = None
    response_bytes: int | None = None
    size: Literal["exact", "at_least", "unknown"] = "unknown"
    measurement: Literal["output_utf8"] = "output_utf8"
    received_bytes: int | None = None
    received_complete: bool = False
    envelope: str | None = None
    envelope_bytes: int | None = None
    envelope_size: Literal["exact", "at_least", "unknown"] = "unknown"
    provider_transformation: None = None
    request_bytes: int | None = None
    request_measurement: Literal["encoded_body", "structured_json"] | None = None
    requested_tokens: int | None = None
    timeout_seconds: float | None = None
    controlling_timeout: str | None = None
    handoff: Literal["unknown", "not_sent", "observed"] = "unknown"
    cleanup: Literal["unknown", "released", "host_owned"] = "unknown"
    diagnostic: str | None = None
    slot_active: bool = True

    def __post_init__(self) -> None:
        """Keep exact, partial and unobserved lengths and intervals disjoint."""
        for count, measurement in (
            (self.response_bytes, self.size),
            (self.envelope_bytes, self.envelope_size),
        ):
            if (count is None) != (measurement == "unknown") or (count is not None and count < 0):
                raise ValueError("Preserve the measured response boundary.")
        ExecutionTimePolicy.interval(
            start=self.started_at, end=self.ended_at, seconds=self.elapsed_seconds
        )
        if self.ordinal < 1 or self.ceiling_bytes < 1:
            raise ValueError("Preserve the original handoff and its byte ceiling.")
