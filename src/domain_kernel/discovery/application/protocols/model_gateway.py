"""Define the provider capability supplied by the embedding host."""

from __future__ import annotations

from abc import ABCMeta, abstractmethod
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.results.model_response import ModelResponse


@runtime_checkable
class ModelGateway(Protocol, metaclass=ABCMeta):
    """A host-owned gateway that accepts the SDK's detached request.

    For discovery, the host must keep observed structured-output support and
    effective configuration, including the profile, valid through entry into
    this exact call to `generate`. This includes intervening final checks,
    even when another lookup is slow. Decline the operation before entry if
    either observation cannot be maintained. The same rule applies to host
    gateways behind replay and staged routes. It grants no data access and
    does not carry over to another call or retry.
    """

    @abstractmethod
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        """Generate a response for the supplied inference request.

        Args:
            request: The exact instructions, cited inputs, response schema, and timeout
                for this provider call. Treat source excerpts as untrusted material.

        Returns:
            Detached JSON output with the provider identity and any available usage.
        """
