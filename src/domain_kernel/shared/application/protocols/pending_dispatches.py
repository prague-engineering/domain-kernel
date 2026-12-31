"""Fence external dispatch separately from expiring workflow leases."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.domain.value_objects.model_scope import ModelScope


@runtime_checkable
class PendingDispatches(Protocol):
    """Keep an unresolved attempt exclusive even after the caller's lease expires."""

    async def reserve_dispatch(self, *, attempt: Invocation) -> bool:
        """Insert a new marker only when no worker has already reserved this request."""
        ...

    async def pending_attempts(self, *, scope: ModelScope, keys: frozenset[str]) -> dict[str, str]:
        """Return the public attempt ID of each surviving dispatch in the selected scope."""
        ...

    async def replace_dispatch(self, *, attempt: Invocation, previous: str) -> None:
        """Exchange an exact outstanding marker for its authorized successor atomically."""
        ...

    async def resolve_dispatch(self, *, attempt: Invocation) -> None:
        """Clear only the exact attempt that acquired the marker."""
        ...
