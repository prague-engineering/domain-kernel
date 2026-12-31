"""Inspect one outstanding operation without spending its allowance."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.enums.duplicate_risk import DuplicateRisk
    from domain_kernel.discovery.domain.enums.recovery_action import RecoveryAction
    from domain_kernel.discovery.domain.value_objects.repeat_plan import RepeatPlan
    from domain_kernel.limits import LimitReport


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryItem:
    """Inspect one outstanding operation without spending its allowance."""

    step_id: str
    next_action: RecoveryAction
    duplicate_risk: DuplicateRisk
    explanation: str
    repeat_plan: RepeatPlan | None = None
    limits: LimitReport | None = field(default=None, compare=False)
