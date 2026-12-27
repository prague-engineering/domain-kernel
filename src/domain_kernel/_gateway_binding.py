"""Bind a snapshot of client policy independently at each SDK-controlled send."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.infrastructure.host_managed_gateway import HostManagedGateway
from domain_kernel.discovery.infrastructure.langgraph_gateway import LangGraphDiscoveryGateway
from domain_kernel.discovery.infrastructure.litellm_gateway import LiteLLMGateway
from domain_kernel.discovery.infrastructure.local_replay_gateway import LocalReplayGateway
from domain_kernel.discovery.infrastructure.managed_gateway import ManagedInferenceGateway

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.results.model_response import ModelResponse
    from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess


class _Unverified:
    """Permit redacted inspection without releasing the request to unknown code."""

    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        """Refuse before handing inputs to a generation-only extension."""
        del request
        raise DispatchDeniedError(
            message=(
                "Select a managed adapter or explicitly trust the integration with "
                "HostManagedGateway."
            )
        )


def bind_gateway(*, gateway: ModelGateway, access: InferenceAccess) -> ModelGateway:
    """Preserve concrete capabilities, including route selection and checkpoint identity."""

    def child(adapter: ModelGateway | None) -> ModelGateway | None:
        return None if adapter is None else bind_gateway(gateway=adapter, access=access)

    if type(gateway) is LangGraphDiscoveryGateway:
        return replace(
            gateway,
            access=access,
            gateway=child(gateway.gateway),
            stage_routes={
                stage: replace(route, gateway=child(route.gateway))
                for stage, route in gateway.stage_routes.items()
            },
        )
    if type(gateway) is LocalReplayGateway:
        return replace(gateway, access=access, gateway=child(gateway.gateway))
    if type(gateway) is HostManagedGateway:
        if type(gateway.gateway) in (
            LocalReplayGateway,
            LangGraphDiscoveryGateway,
            LiteLLMGateway,
            ManagedInferenceGateway,
        ):
            return bind_gateway(gateway=gateway.gateway, access=access)
        return replace(gateway, access=access)
    if type(gateway) is LiteLLMGateway or type(gateway) is ManagedInferenceGateway:
        return replace(gateway, access=access)
    return _Unverified()
