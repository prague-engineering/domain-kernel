"""The recorded host choice and its consumption, independent of provider success."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition
    from domain_kernel.discovery.domain.value_objects.repeat_plan import RepeatPlan


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryReceipt:
    """The recorded host choice and its consumption, independent of provider success."""

    plan: RepeatPlan
    disposition: RecoveryDisposition
    actor: str
    key_digest: str
    response_digest: str | None = None
    consumed: bool = False
