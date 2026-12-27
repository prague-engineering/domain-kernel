"""One-shot OpenAI-compatible HTTPS handoffs for the optional inference extra."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.configuration import InferenceDestination
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError

if TYPE_CHECKING:
    from domain_kernel.discovery.infrastructure.litellm.call import _Call


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedHandoff:
    """The complete immutable body and deployment, without bearer credentials."""

    destination: InferenceDestination
    content: bytes = field(repr=False)

    def verify(self, *, url: str, content: bytes) -> None:
        """Permit JSON wire formatting differences only before final authorization."""
        try:
            actual = InferenceDestination(url=url, deployment=self.destination.deployment)
            body = PreparedHandoff.canonical_body(content=content)
        except (TypeError, ValueError):
            raise DispatchDeniedError(
                message="Restore the exact prepared endpoint and payload."
            ) from None
        if self.destination != actual or self.content != body:
            raise DispatchDeniedError(
                message=(
                    "The prepared target or payload changed. Restore the selected "
                    "adapter and request."
                )
            )

    @staticmethod
    def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
        """Reject duplicate wire fields."""
        values = dict(items)
        if len(values) != len(items):
            raise ValueError("Use unique request fields")
        return values

    @staticmethod
    def canonical_body(*, content: bytes) -> bytes:
        """Encode exact logical fields independent of transport whitespace."""
        return json.dumps(
            json.loads(content, object_pairs_hook=PreparedHandoff._unique),
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()

    @staticmethod
    def prepare_call(*, call: _Call) -> PreparedHandoff:
        """Only explicit OpenAI-compatible mappings with one deployment are supported."""
        model = call["model"]
        deployment = model.removeprefix("openai/")
        if "/" in deployment or not deployment:
            raise DispatchDeniedError(
                message="Configure a single OpenAI-compatible deployment without provider routing."
            )
        try:
            destination = InferenceDestination(
                url=call["api_base"].rstrip("/") + "/chat/completions", deployment=model
            )
            body: dict[str, object] = {
                "model": deployment,
                "messages": call["messages"],
                "response_format": call["response_format"],
            }
            if "max_completion_tokens" in call:
                body["max_completion_tokens"] = call["max_completion_tokens"]
            if "reasoning_effort" in call:
                body["reasoning_effort"] = call["reasoning_effort"]
            return PreparedHandoff(
                destination=destination,
                content=PreparedHandoff.canonical_body(content=json.dumps(body).encode()),
            )
        except ValueError:
            raise DispatchDeniedError(
                message="Configure one exact secure endpoint and deployment."
            ) from None
