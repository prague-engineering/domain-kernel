"""One-shot access to a prepared release."""

from typing import Protocol

from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff


class ReleaseBoundary(Protocol):
    """Transport-facing access to a single release."""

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
