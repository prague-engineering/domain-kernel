"""One-shot OpenAI-compatible HTTPS handoffs for the optional inference extra."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.infrastructure.connected_peer import ConnectedPeer
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
    from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff


@dataclass(kw_only=True)
class Release:
    """Track only a single transport attempt, including the connected peer."""

    handoff: PreparedHandoff
    access: InferenceAccess
    output_bytes: int | None = None
    released: bool = False
    connected: bool = False

    @property
    def maximum_response_bytes(self) -> int:
        """Honor the effective request policy even when the SDK controls no journal."""
        return self.output_bytes or self.access.policy.max_output_bytes

    @property
    def recorder(self) -> RequestRecorder | None:
        """Expose a recorder only to the SDK-owned HTTP boundary."""
        return self.access.recorder if isinstance(self.access, WorkspaceInferenceAccess) else None

    def require_storage(self) -> None:
        """Direct callers must bind durable uncertainty state just like a configured client."""
        if self.access.state_directory is None:
            raise DispatchDeniedError(
                message="Use a client or supply a private InferenceAccess.state_directory."
            )

    def _require_processing(self) -> None:
        """Recheck the exact bytes and destination after transmission and profile decisions."""
        if not self.access.allows(
            action=DataAction.PROCESS,
            category=DataCategory.MODEL_REQUEST,
            destination=self.handoff.destination,
            content=self.handoff.content,
        ):
            raise DispatchDeniedError(message="Approve processing of this entire request.")

    async def trace(self, event: str, info: dict[str, object]) -> None:
        """Httpcore reports this connection before any HTTP header or body is sent."""
        if event == "connection.connect_tcp.complete":
            stream = info.get("return_value")
            if not isinstance(stream, ConnectedPeer):
                raise DispatchDeniedError(message="Select a transport exposing its connected peer.")
            peer = stream.get_extra_info("server_addr")
            target = urlsplit(self.handoff.destination.url)
            if self.handoff.destination.loopback:
                match peer:
                    case (str() as address, int() as port) if (
                        address == target.hostname and port == target.port
                    ):
                        pass
                    case _:
                        raise DispatchDeniedError(
                            message=(
                                "The connected peer does not match the authorized loopback service."
                            )
                        )
            self.connected = True
        if event == "http11.send_request_headers.started":
            if self.released or not self.connected:
                raise DispatchDeniedError(
                    message="Require a new verified connection for each request."
                )

            def authorize() -> None:
                """Check the exact bytes and connected destination."""
                self.access.authorize(
                    destination=self.handoff.destination, content=self.handoff.content
                )

            if self.recorder is None:
                authorize()
            else:
                _ = await self.recorder.release(
                    authorize=authorize, process=self._require_processing
                )
            self.released = True

    async def post(
        self, *, api_key: str, timeout_seconds: float | None, request_id: str
    ) -> tuple[object, str | None]:
        """Create a fresh, proxy-free connection and release exactly the approved bytes."""
        self.access.authorize(destination=self.handoff.destination, content=self.handoff.content)
        self.require_storage()
        try:
            from domain_kernel.discovery.infrastructure.http_handoff import BoundTransport  # noqa: PLC0415
        except ImportError:
            raise DispatchDeniedError(message="Install the inference extra.") from None
        try:
            return await BoundTransport.send(
                release=self,
                api_key=api_key,
                timeout_seconds=timeout_seconds,
                request_id=request_id,
            )
        except (DispatchDeniedError, DispatchUncertainError):
            raise
        except Exception:  # noqa: BLE001 - HTTP exceptions may include private headers or bodies.
            if self.released:
                raise DispatchUncertainError(
                    message="Delivery is uncertain. Reconcile before repeating."
                ) from None
            raise DispatchDeniedError(
                message="Check the configured endpoint and verified transport."
            ) from None
