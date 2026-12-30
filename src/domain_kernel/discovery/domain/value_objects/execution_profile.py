"""The original run settings, including the local input window for this reader."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionProfile:
    """The original run settings, including the local input window for this reader."""

    identity: str
    delivery: str
    input_bytes: int
