"""Track one discovery run, its current lease, and its progress callback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.state.execution_clock import ExecutionClock

if TYPE_CHECKING:
    from domain_kernel.discovery.application.commands.verified_response import VerifiedResponse
    from domain_kernel.discovery.application.state.evidence_lease import EvidenceLease
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.types.progress_callback import ProgressCallback
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.application.idempotency.lease import Lease

__all__ = ["_Worker"]


@dataclass(kw_only=True)
class _Worker:
    """Track one discovery run, its current lease, and its progress callback."""

    invocation: Invocation
    lease: Lease
    run: DiscoveryRun
    progress: ProgressCallback | None
    evidence_lease: EvidenceLease | None = None
    verified_response: VerifiedResponse | None = None
    clock: ExecutionClock = field(default_factory=ExecutionClock)
