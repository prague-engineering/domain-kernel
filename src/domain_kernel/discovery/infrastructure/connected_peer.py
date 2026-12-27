"""Peer metadata for the active transport."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class ConnectedPeer(Protocol):
    """Expose the TCP peer of this connection."""

    def get_extra_info(self, info: str) -> object:
        """Read a peer address from a connected stream."""
        ...
