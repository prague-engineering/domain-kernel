"""One local use of a previously captured delivery."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class JournalRead:
    """Keep local validation separate from the outcome of the original dispatch."""

    attempt_id: str
    read_at: datetime
    outcome: Literal["received", "success", "invalid", "truncated", "timeout"] = "received"
    diagnostic: str | None = field(default=None, metadata={"omit_none": True})
