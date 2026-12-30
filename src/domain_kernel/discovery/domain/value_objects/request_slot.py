"""Keep a request's durable position independently of its detailed observations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestSlot:
    """Identify a prepared stage and the exact reservations made for it."""

    id: str
    stage: str
    stage_pass: str
    reservation_ids: tuple[str, ...]
