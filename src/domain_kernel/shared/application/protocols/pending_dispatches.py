"""Fence external dispatch separately from expiring workflow leases."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from domain_kernel.shared.application.idempotency.invocation import Invocation


@runtime_checkable
class PendingDispatches(Protocol):
    """Keep an unresolved attempt exclusive even after the caller's lease expires."""

    async def reserve_dispatch(self, *, attempt: Invocation) -> bool:
        """Insert a new marker only when no worker has already reserved this request."""
        ...

    async def resolve_dispatch(self, *, attempt: Invocation) -> None:
        """Clear only the exact attempt that acquired the marker."""
        ...
