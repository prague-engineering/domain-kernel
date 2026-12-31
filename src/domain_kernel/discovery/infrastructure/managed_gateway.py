"""Managed company or local OpenAI-compatible gateway."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override
from uuid import uuid4

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
from domain_kernel.discovery.infrastructure.managed_transport import Release
from domain_kernel.discovery.infrastructure.mappers.lite_llm_request_mapper import (
    LiteLLMRequestMapper,
)
from domain_kernel.discovery.infrastructure.mappers.lite_llm_response_mapper import (
    LiteLLMResponseMapper,
)
from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff
from domain_kernel.discovery.infrastructure.replay.effect_guard import EffectGuard

if TYPE_CHECKING:
    from domain_kernel.configuration import InferenceDestination
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.results.model_response import ModelResponse


@dataclass(frozen=True, kw_only=True)
class ManagedInferenceGateway(ModelGateway):
    """Use a fixed endpoint with SDK-owned framing, authorization and delivery."""

    destination: InferenceDestination
    api_key: str = field(repr=False)
    access: InferenceAccess = field(default_factory=InferenceAccess, repr=False)

    @property
    def supports_schema_discovery(self) -> bool:
        """Accept structured response schemas."""
        return True

    def _prepare_handoff(self, *, request: ModelRequest) -> PreparedHandoff:
        """Freeze only the approved body, excluding credentials."""
        body = json.dumps(
            {
                "model": self.destination.deployment,
                "messages": LiteLLMRequestMapper.messages(request=request),
                "response_format": LiteLLMRequestMapper.response_format(request=request),
                **(
                    {"max_completion_tokens": request.max_output_tokens}
                    if request.max_output_tokens
                    else {}
                ),
            }
        ).encode()
        return PreparedHandoff(
            destination=self.destination, content=PreparedHandoff.canonical_body(content=body)
        )

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        """Return one normalized response without redirects or fallback."""
        self.access.check_target(destination=self.destination)
        try:
            handoff = self._prepare_handoff(request=request)
        except (ValueError, TypeError):
            raise DispatchDeniedError(
                message="Supply a valid request schema and context."
            ) from None
        # A route that is already denied cannot consume a reservation. The release
        # boundary checks the same immutable bytes again after the marker commits.
        self.access.authorize(destination=handoff.destination, content=handoff.content)
        client_request_id = uuid4().hex
        async with EffectGuard.effect_guard(
            access=self.access,
            request=request,
            content=handoff.content,
            client_request_id=client_request_id,
        ) as frozen:
            raw, _ = await Release(
                handoff=handoff, access=self.access, output_bytes=request.discovery_output_bytes
            ).post(
                api_key=self.api_key,
                timeout_seconds=frozen.timeout_seconds,
                request_id=EffectGuard.client_id(access=self.access, default=client_request_id),
            )
            try:
                return LiteLLMResponseMapper.to_response(
                    completion=LiteLLMResponseMapper.parse(raw=raw),
                    endpoint=handoff.destination.url,
                )
            except (TypeError, ValueError):
                raise InferenceError(message="Verify the configured response format.") from None
