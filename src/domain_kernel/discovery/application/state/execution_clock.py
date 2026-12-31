"""Keep elapsed process time separate from the durable run checkpoint."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.execution_ledger import ExecutionLedger


@dataclass(slots=True)
class ExecutionClock:
    """One local monotonic anchor for a leased writer."""

    tick: float = field(init=False)
    previous: ExecutionLedger | None = field(default=None, repr=False)
    previous_tick: float = 0.0

    def __post_init__(self) -> None:
        """Observe the local clock at acquisition, independently of any prior process."""
        self.tick = monotonic()

    @staticmethod
    def utc_now() -> datetime | None:
        """Read trusted wall time at each boundary, including inspection."""
        try:
            return datetime.now(UTC)
        except (OSError, OverflowError):
            return None

    def observe(self, ledger: ExecutionLedger, *, advance: bool = False) -> ExecutionLedger:
        """Apply local elapsed time only within this worker."""
        tick = monotonic()
        limits = ledger.profile.limits
        if ledger.budget is None or limits is None:
            raise DispatchDeniedError(
                message="Missing execution policy or clocks. Start fresh linked work."
            )
        # A refused write can leave the worker holding the preceding checkpoint.
        # Charge elapsed time from that checkpoint again on the next observation.
        anchor = self.previous_tick if ledger is self.previous else self.tick
        budget = ledger.budget.observe(
            now=ExecutionClock.utc_now(), elapsed=tick - anchor, limits=limits
        )
        if advance:
            self.previous, self.previous_tick = ledger, anchor
            self.tick = tick
        return replace(ledger, budget=budget)

    def require_run(self, run: DiscoveryRun) -> None:
        """Refuse new effects after a missing or expired active run deadline."""
        if run.ledger is not None:
            current = self.observe(run.ledger).budget
            if current is None or not current.verified or current.run.remaining == 0:
                raise DispatchDeniedError(
                    message="Run time unavailable or expired. Start fresh authorized linked work."
                )

    def checkpoint(self, run: DiscoveryRun) -> DiscoveryRun:
        """Persist the tightest observed remainder with the next guarded run write."""
        if run.ledger is None:
            return run
        return replace(run, ledger=self.observe(run.ledger, advance=True))
