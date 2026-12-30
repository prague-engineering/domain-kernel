"""Private execution capabilities supplied by client composition."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference
    from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
    from domain_kernel.shared.json_value import JsonValue


class HistoryAccess(Protocol):
    """Describe the configured route without transmitting any request."""

    async def availability(
        self, *, version: str, captures: tuple[CaptureReference, ...]
    ) -> dict[str, ReplayAvailability]:
        """Check exact body receipts without opening a dispatch or retention writer."""
        ...

    async def discard_rejected(
        self, *, key: ExecutionKey, captures: tuple[CaptureReference, ...]
    ) -> None:
        """Remove only the normalized replies rejected by stage validation."""
        ...

    def bind(self, *, recorder: RequestRecorder) -> ModelGateway:
        """Attach this stage's observer only to SDK-owned adapter instances."""
        ...

    def profile(self, *, stage: str | None = None) -> JsonValue:
        """Return effective settings without credentials, volatile transport IDs or clocks."""
        ...

    def routing(self) -> JsonValue:
        """Return the effective nonsecret send policy independently of route ordering."""
        ...

    async def key(self, *, version: str | None = None) -> ExecutionKey:
        """Open an existing version or provision an owner-only key for new discovery."""
        ...
