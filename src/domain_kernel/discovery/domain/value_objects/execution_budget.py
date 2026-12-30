"""One run clock and the original clocks of its distinct stage operations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import isfinite
from typing import TYPE_CHECKING, Self

from domain_kernel.discovery.domain.value_objects.deadline import Deadline

if TYPE_CHECKING:
    from domain_kernel.limits import LimitReport


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionBudget:
    """One run clock and the original clocks of its distinct stage operations."""

    observed: datetime
    run: Deadline
    stages: tuple[Deadline, ...] = ()
    verified: bool = True

    @classmethod
    def start(cls, *, limits: LimitReport, now: datetime) -> Self:
        """Start the run at registration."""
        return cls(
            observed=now,
            run=Deadline.start(name="run", now=now, seconds=limits.run_timeout.configured),
        )

    def observe(self, *, now: datetime | None, elapsed: float, limits: LimitReport) -> Self:
        """Never convert a missing clock or an invalid interval into a fresh timer."""
        run = limits.run_timeout.configured
        stage = limits.stage_timeout.configured
        active = run is not None or stage is not None
        valid = (
            self.verified
            and self.observed.utcoffset() == timedelta()
            and self.run.valid(seconds=run, observed=self.observed)
            and all(item.valid(seconds=stage, observed=self.observed) for item in self.stages)
            and len({item.name for item in self.stages}) == len(self.stages)
            and isfinite(elapsed)
            and elapsed >= 0
        )
        if now is None or now.utcoffset() != timedelta() or now < self.observed:
            return replace(self, verified=valid and not active)
        spent = max(elapsed, (now - self.observed).total_seconds())
        return replace(
            self,
            observed=now,
            verified=valid,
            run=self.run.advance(now=now, elapsed=spent),
            stages=tuple(item.advance(now=now, elapsed=spent) for item in self.stages),
        )

    def stage(self, name: str) -> Deadline | None:
        """Find the original stage even on a later pass through the reader."""
        return next((item for item in self.stages if item.name == name), None)

    def begin(self, *, key: str, name: str, limits: LimitReport) -> Self:
        """The first actual stage inherits the clock started before evidence preparation."""
        prefix = f"{key}/"
        identity = prefix + name
        if self.stage(identity) is not None or (
            not name and any(item.name.startswith(prefix) for item in self.stages)
        ):
            return self
        if self.stage(prefix) is not None:
            return replace(
                self,
                stages=tuple(
                    replace(item, name=identity) if item.name == prefix else item
                    for item in self.stages
                ),
            )
        return replace(
            self,
            stages=(
                *self.stages,
                Deadline.start(
                    name=identity, now=self.observed, seconds=limits.stage_timeout.configured
                ),
            ),
        )
