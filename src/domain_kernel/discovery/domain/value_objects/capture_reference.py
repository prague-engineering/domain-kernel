"""Private journal locator and keyed commitments, with no body or path."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class CaptureReference:
    """Private journal locator and keyed commitments, with no body or path."""

    attempt_id: str
    journal: str
    entry: str
    identity: str
    request: str | None = None
    response: str | None = None
