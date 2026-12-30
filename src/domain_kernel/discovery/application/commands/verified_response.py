"""Supply the host's independently recorded digest of the request, attempt and response."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.results.model_response import ModelResponse
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.repeat_plan import RepeatPlan


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedResponse:
    """Supply the host's independently recorded digest of the request, attempt and response."""

    request_id: str
    attempt_id: str
    response: ModelResponse = field(repr=False)
    digest: str

    @staticmethod
    def fingerprint(*, request_id: str, attempt_id: str, response: ModelResponse) -> str:
        """Compute the commitment at the trusted receiver before transferring the reply."""
        return Hashing.hash_json(
            value=RecordCodec.to_value(
                value=(
                    request_id,
                    attempt_id,
                    response.output_json,
                    response.model_id,
                    response.provider_request_id,
                    response.input_tokens,
                    response.output_tokens,
                    response.provider_endpoint,
                    response.discovery_binding_json,
                    response.discovery_held_json,
                    response.discovery_coverage_json,
                )
            )
        ).value

    def verify(self, *, plan: RepeatPlan, ceiling: int) -> None:
        """Require both the exact original request and the independent response commitment."""
        if (
            self.request_id != plan.request_id
            or self.attempt_id != plan.previous_attempt_id
            or type(self.response) is not ModelResponse
            or AttemptPolicy.returned_bytes(self.response) > ceiling
            or AttemptPolicy.restricted_metadata(self.response)
            or self.digest
            != self.fingerprint(
                request_id=self.request_id, attempt_id=self.attempt_id, response=self.response
            )
        ):
            raise ValueError("Supply the intact response for this exact request and attempt.")
