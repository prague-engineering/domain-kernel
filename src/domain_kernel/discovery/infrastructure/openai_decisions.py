"""OpenAI Decisions transport for the built-in discovery workflow."""

from __future__ import annotations

from collections import defaultdict
from itertools import batched
from typing import TYPE_CHECKING

from pydantic import ValidationError

from domain_kernel.configuration import InferenceDestination
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.policies.claims import scope_shadow_policy as scope_shadow
from domain_kernel.discovery.application.settings import endpoint_decision_settings
from domain_kernel.discovery.infrastructure.decisions.usage import _Usage
from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
from domain_kernel.discovery.infrastructure.litellm_gateway import (
    OPENAI_API_BASE,
    LiteLLMGateway,
)
from domain_kernel.discovery.infrastructure.managed_transport import Release
from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff
from domain_kernel.shared.canonical_json import CanonicalJson

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
    from domain_kernel.discovery.application.value_objects.endpoint_decision_candidate import (
        EndpointDecisionCandidate,
    )
    from domain_kernel.shared.json_value import JsonValue
    from domain_kernel.sources.domain.models import SourceRevision


URL = f"{OPENAI_API_BASE}/decisions"
PROFILE = "/".join(
    (
        URL,
        endpoint_decision_settings.MODEL,
        endpoint_decision_settings.VERSION,
        endpoint_decision_settings.TEMPLATE,
        str(endpoint_decision_settings.THRESHOLD),
        scope_shadow.VERSION,
    )
)
_MAX_QUESTIONS = 16
_SUCCESS = 200


class OpenAIDecisions:
    """Run the endpoint decision request against the configured provider."""

    @staticmethod
    def official_provider(gateways: Sequence[ModelGateway | None], /) -> LiteLLMGateway | None:
        """Use only the same official provider and credential throughout the workflow."""
        if not gateways or not isinstance(first := gateways[0], LiteLLMGateway):
            return None

        return (
            first
            if all(
                type(gateway) is LiteLLMGateway
                and gateway.api_base.rstrip("/") == OPENAI_API_BASE
                and (
                    gateway.model.startswith("openai/")
                    or (gateway.model.startswith("gpt-") and "/" not in gateway.model)
                )
                and gateway.api_key == first.api_key
                for gateway in gateways
            )
            else None
        )

    @staticmethod
    async def post(
        *,
        body: JsonValue,
        api_key: str,
        timeout_seconds: float | None,
        client_request_id: str,
        access: InferenceAccess | None = None,
    ) -> tuple[object, str | None]:
        """Send exactly the tested request to the official API, without retries or redirects."""
        target = InferenceDestination(url=URL, deployment=endpoint_decision_settings.MODEL)
        if not isinstance(body, dict) or body.get("model") != target.deployment:
            raise DispatchDeniedError(message="Restore the configured classifier deployment.")
        handoff = PreparedHandoff(
            destination=target,
            content=PreparedHandoff.canonical_body(content=CanonicalJson.encode(value=body)),
        )
        return await Release(handoff=handoff, access=access or InferenceAccess()).post(
            api_key=api_key, timeout_seconds=timeout_seconds, request_id=client_request_id
        )

    @staticmethod
    def usage(raw: object, /) -> _Usage:
        """Decode public usage counts without retaining the raw provider reply."""
        try:
            return _Usage.model_validate(raw)
        except ValidationError:
            return _Usage()

    @staticmethod
    def same_revision(
        *, candidates: Sequence[EndpointDecisionCandidate]
    ) -> Iterator[tuple[EndpointDecisionCandidate, ...]]:
        """Check that the decision request still refers to one exact source revision."""
        groups: dict[SourceRevision, list[EndpointDecisionCandidate]] = defaultdict(list)
        for candidate in candidates:
            groups[candidate.passage.evidence[0].source].append(candidate)

        for group in groups.values():
            yield from batched(group, _MAX_QUESTIONS, strict=False)
