"""Detached execution evidence at a single run revision without payloads or authority."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.enums.run_status import RunStatus
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.value_objects.discovery_step import DiscoveryStep
    from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation
    from domain_kernel.discovery.domain.value_objects.recovery_item import RecoveryItem
    from domain_kernel.discovery.domain.value_objects.recovery_receipt import RecoveryReceipt
    from domain_kernel.limits import LimitReport


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscoveryHistory:
    """Detached execution evidence at a single run revision without payloads or authority."""

    run_id: DiscoveryRunId
    version: int
    status: RunStatus
    parent_run_id: DiscoveryRunId | None
    experiment_from_id: DiscoveryRunId | None
    intent: str | None
    policy: str | None
    mechanism: str | None
    key_version: str | None
    invocations: tuple[ReaderInvocation, ...]
    completed_steps: tuple[DiscoveryStep, ...]
    outstanding_steps: tuple[DiscoveryStep, ...]
    limits: LimitReport | None = field(default=None, compare=False)
    recovery: tuple[RecoveryItem, ...] = field(default=(), compare=False)
    recovery_decisions: tuple[RecoveryReceipt, ...] = ()
