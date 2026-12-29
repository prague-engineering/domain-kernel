"""Facts supplied by the reporting boundary, with omissions left unknown."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderReport:
    """Facts supplied by the reporting boundary, with omissions left unknown."""

    source: Literal["provider", "host", "unknown"] = "unknown"
    model: str | None = None
    snapshot: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None
    total_tokens: int | None = None
    cache_hit: bool | None = None

    def __post_init__(self) -> None:
        """Reject invalid counts without treating a reported zero as missing."""
        for count in (
            self.input_tokens,
            self.output_tokens,
            self.reasoning_tokens,
            self.cached_tokens,
            self.cache_write_tokens,
            self.total_tokens,
        ):
            if count is not None and (type(count) is not int or count < 0):
                raise ValueError("Use a nonnegative reported count or unknown.")
