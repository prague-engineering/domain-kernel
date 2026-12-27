"""Canonical input shared by response journals and staged checkpoint keys."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.model_request import ModelRequest


class RequestIdentity:
    """Share the exact semantic inputs between journals and checkpoints."""

    @staticmethod
    def fields(request: ModelRequest) -> tuple[object, ...]:
        """Bind semantic inputs. Run correlation and cancelled-reservation policy are separate."""
        return (
            request.scope,
            request.provider_stage,
            request.instructions,
            request.context_json,
            request.response_schema_json,
            tuple((part.text, part.evidence, part.is_table) for part in request.inputs),
            request.approved_concept_aliases,
            request.approved_concept_pins,
            request.discovery_continuation,
            request.discovery_pending_concepts,
            request.max_output_tokens,
            request.use_provider_output_limit,
            request.discovery_output_bytes,
            request.timeout_seconds,
        )
