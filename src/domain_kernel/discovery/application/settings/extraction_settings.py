"""Bind a host client's provider and limits for extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.data_handling import DataAuthority
    from domain_kernel.discovery.application.protocols.history_access import HistoryAccess
    from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
    from domain_kernel.discovery.domain.value_objects.pipeline_descriptor import PipelineDescriptor
    from domain_kernel.limits import LimitReport


@dataclass(frozen=True, kw_only=True)
class ExtractionSettings:
    """Captured inference settings belonging to one host client."""

    gateway: ModelGateway | None
    timeout_seconds: float | None
    limits: LimitReport
    max_attempts: int
    max_input_bytes: int
    max_output_bytes: int
    max_proposals: int
    descriptor: PipelineDescriptor | None = None
    history: HistoryAccess | None = None
    retain_guidance: bool = True
    actor: str = "local"
    authority: DataAuthority | None = field(default=None, repr=False)
    explicit_limits: frozenset[str] = frozenset()
