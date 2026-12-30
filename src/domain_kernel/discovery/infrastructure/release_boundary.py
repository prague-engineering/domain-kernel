"""One-shot access to a prepared release."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff


class ReleaseBoundary(Protocol):
    """Transport-facing access to a single release."""

    @property
    def maximum_response_bytes(self) -> int:
        """Expose the effective response limit before buffering the body."""
        ...

    @property
    def recorder(self) -> RequestRecorder | None:
        """Observe only a coordinated discovery handoff."""
        ...

    @property
    def handoff(self) -> PreparedHandoff:
        """Read the frozen handoff."""
        ...

    @property
    def released(self) -> bool:
        """Read the dispatch state."""
        ...

    async def trace(self, event: str, info: dict[str, object]) -> None:
        """Check the connected peer before releasing data."""
        ...
