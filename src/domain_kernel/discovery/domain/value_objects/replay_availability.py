"""Separate current access to the exact SDK request and the normalized reply."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplayAvailability:
    """Separate current access to the exact SDK request and the normalized reply."""

    request: Literal["omitted", "available", "removed", "restricted", "unknown"]
    response: Literal["omitted", "available", "removed", "restricted", "unknown"]

    @property
    def available(self) -> bool:
        """Require two readable bodies matching the recorded commitments."""
        return self.request == self.response == "available"
