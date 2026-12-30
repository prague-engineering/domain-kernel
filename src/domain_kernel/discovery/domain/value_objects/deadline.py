"""An absent duration is meaningful only with a matching pinned disabled setting."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import isfinite
from typing import Self


@dataclass(frozen=True, slots=True, kw_only=True)
class Deadline:
    """An absent duration is meaningful only with a matching pinned disabled setting."""

    name: str
    started: datetime
    expires: datetime | None
    remaining: float | None

    @classmethod
    def start(cls, *, name: str, now: datetime, seconds: float | None) -> Self:
        """Freeze the absolute expiry before any stage preparation."""
        return cls(
            name=name,
            started=now,
            expires=None if seconds is None else now + timedelta(seconds=seconds),
            remaining=seconds,
        )

    def valid(self, *, seconds: float | None, observed: datetime) -> bool:
        """Require complete bounds. Honor an earlier saved expiry."""
        if self.started.utcoffset() != timedelta() or self.started > observed:
            return False
        if seconds is None:
            return self.expires is self.remaining is None
        return (
            self.expires is not None
            and self.expires.utcoffset() == timedelta()
            and self.started <= self.expires <= self.started + timedelta(seconds=seconds)
            and self.remaining is not None
            and isfinite(self.remaining)
            and 0 <= self.remaining <= seconds
        )

    def advance(self, *, now: datetime, elapsed: float) -> Self:
        """Spend the greater observed elapsed interval and cap it by absolute time."""
        if self.expires is None or self.remaining is None:
            return self
        return replace(
            self,
            remaining=max(0.0, min(self.remaining - elapsed, (self.expires - now).total_seconds())),
        )
