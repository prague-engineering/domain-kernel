"""Inspect current execution ownership without claiming, extending or releasing a lease."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from domain_kernel.shared.application.idempotency.clock import Clock
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.application.idempotency.lease import Lease


@runtime_checkable
class LeaseInspection(Protocol):
    """Check the same scoped owner and expiry predicates as a fenced write."""

    @property
    def lease_clock(self) -> Clock:
        """Supply the same time source for synchronous checks after the transaction."""
        ...

    async def is_current(self, *, invocation: Invocation, lease: Lease, lock: bool = False) -> bool:
        """Check exact ownership, optionally excluding takeover until the writer commits."""
        ...
