"""Explicit trust decisions for synthetic in-process providers in SDK tests."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, overload

import domain_kernel as dk

if TYPE_CHECKING:
    from collections.abc import Callable

    from domain_kernel import ModelGateway


def select_transport[T](transport: T, /) -> Callable[..., T]:
    """Substitute only the optional provider boundary for pure mapper tests."""

    def select(*, release: object) -> T:
        del release
        return transport

    return select


class SyntheticAuthority:
    """Grant only the synthetic fixtures used by a controlled test."""

    def allows(self, *, access: dk.DataAccess) -> bool:
        """Allow the configured synthetic request."""
        return bool(access.actor)


def synthetic_access(*, destination: dk.InferenceDestination) -> dk.InferenceAccess:
    """Authorize one exact transport for a synthetic receiver."""
    return dk.InferenceAccess(
        policy=dk.InferencePolicy(
            authorized_local_destinations=(destination,) if destination.loopback else (),
            authorized_remote_destinations=() if destination.loopback else (destination,),
            allow_loopback_http=destination.loopback,
        ),
        authority=SyntheticAuthority(),
    )


@overload
def fixture_gateway(gateway: None, /) -> None: ...
@overload
def fixture_gateway(gateway: ModelGateway, /) -> ModelGateway: ...
def fixture_gateway(gateway: ModelGateway | None, /) -> ModelGateway | None:
    """Trust test doubles explicitly while preserving nested SDK routing."""
    if gateway is None:
        return None
    if isinstance(gateway, dk.LangGraphDiscoveryGateway):
        return replace(
            gateway,
            gateway=fixture_gateway(gateway.gateway),
            stage_routes={
                stage: replace(route, gateway=fixture_gateway(route.gateway))
                for stage, route in gateway.stage_routes.items()
            },
        )
    if isinstance(gateway, dk.LocalReplayGateway):
        return replace(gateway, gateway=fixture_gateway(gateway.gateway))
    if isinstance(gateway, (dk.LiteLLMGateway, dk.ManagedInferenceGateway, dk.HostManagedGateway)):
        return gateway
    return dk.HostManagedGateway(integration_id="synthetic", gateway=gateway)


SYNTHETIC_LUNA = synthetic_access(
    destination=dk.InferenceDestination(
        url="https://api.openai.com/v1/chat/completions", deployment="openai/gpt-6-luna"
    )
)
CAPTURE_RESPONSES = dk.DataRetentionPolicy(model_responses=True)
