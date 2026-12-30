"""Validate independent UTC timestamps and locally measured intervals."""

from __future__ import annotations

from datetime import timedelta
from math import isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


class ExecutionTimePolicy:
    """A wall-clock correction must not invalidate an independent monotonic duration."""

    @staticmethod
    def interval(*, start: datetime, end: datetime | None, seconds: float | None) -> None:
        """Accept only UTC observations and a nonnegative finite local interval, if known."""
        if (
            start.utcoffset() != timedelta()
            or (end is not None and end.utcoffset() != timedelta())
            or (
                seconds is not None
                and (
                    end is None
                    or type(seconds) not in (int, float)
                    or not isfinite(seconds)
                    or seconds < 0
                )
            )
        ):
            raise ValueError("Restore a UTC observation and the known monotonic interval.")
