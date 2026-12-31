"""What the SDK can establish about a previous external effect."""

from __future__ import annotations

from enum import StrEnum


class DuplicateRisk(StrEnum):
    """What the SDK can establish about a previous external effect."""

    POSSIBLE = "possible"
    RULED_OUT = "ruled_out"
    UNKNOWN = "unknown"
