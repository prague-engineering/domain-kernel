"""The observed strategy boundary and its immutable witness namespace."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from domain_kernel.discovery.domain.policies.execution_time_policy import ExecutionTimePolicy

if TYPE_CHECKING:
    from datetime import datetime

    from domain_kernel.discovery.domain.enums.reinvocation_safety import ReinvocationSafety
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.logical_request import LogicalRequest
    from domain_kernel.discovery.domain.value_objects.pipeline_descriptor import PipelineDescriptor
    from domain_kernel.discovery.domain.value_objects.reported_usage import ReportedUsage


@dataclass(frozen=True, slots=True, kw_only=True)
class ReaderInvocation:
    """The observed strategy boundary and its immutable witness namespace."""

    id: StrategyInvocationId
    run_id: DiscoveryRunId
    predecessor_id: StrategyInvocationId | None
    strategy: str
    descriptor: PipelineDescriptor | None
    policy: str
    input_bytes: int
    boundary: Literal["compact", "custom"]
    declaration: ReinvocationSafety | None
    declaration_source: Literal["descriptor", "absent"]
    issuance: str
    started_at: datetime
    ended_at: datetime | None = None
    elapsed_seconds: float | None = None
    outcome: Literal["entered", "returned", "failed", "cancelled", "invalid"] = "entered"
    requests: tuple[LogicalRequest, ...] = ()
    self_report: ReportedUsage | None = None

    @property
    def declares_safe(self) -> bool:
        """Expose a declaration only. Execution authority is separate."""
        return self.declaration is not None and self.declaration.value == "safe"

    def __post_init__(self) -> None:
        """Refuse cross-invocation observations and reports on unvalidated results."""
        ExecutionTimePolicy.interval(
            start=self.started_at, end=self.ended_at, seconds=self.elapsed_seconds
        )
        if self.descriptor is not None and (
            self.boundary != "custom" or self.descriptor.reinvocation_safety != self.declaration
        ):
            raise ValueError("Keep the strategy and declaration observed at entry.")
        if (self.declaration is None) != (self.declaration_source == "absent"):
            raise ValueError("Preserve the reader's actual declaration source.")
        if any(
            req.run_id != self.run_id
            or req.invocation_id != self.id
            or req.issuance != self.issuance
            for req in self.requests
        ) or len({req.id for req in self.requests}) != len(self.requests):
            raise ValueError("Keep each logical request in its original issuance.")
        if self.self_report is not None and (
            self.boundary != "custom" or self.outcome != "returned"
        ):
            raise ValueError("Associate a report only with a validated custom result.")
