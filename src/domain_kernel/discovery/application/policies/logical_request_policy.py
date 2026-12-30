"""Frame logical inputs independently from a particular delivery attempt."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from domain_kernel.discovery.domain.value_objects.logical_request import LogicalRequest
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.json_value import JsonValue

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation

_OBJECT = TypeAdapter(dict[str, JsonValue])


class LogicalRequestPolicy:
    """Bind the final controlled model fields and preserve the original stage frame."""

    @staticmethod
    def stage_pass(request: ModelRequest) -> str:
        """Expose only the compact reader's declared pass names, never arbitrary context."""
        if request.context_json is not None:
            context = _OBJECT.validate_json(request.context_json)
            name = context.get("review_pass")
            if name in ("targeted", "whole-graph"):
                return str(name)
        return "primary"

    @staticmethod
    def evidence(*, key: ExecutionKey, request: ModelRequest) -> str:
        """Preserve passage and citation order, exact text and table treatment."""
        return key.fingerprint(
            "evidence",
            RecordCodec.to_value(
                value=tuple((item.text, item.evidence, item.is_table) for item in request.inputs)
            ),
        )

    @staticmethod
    def output(*, key: ExecutionKey, request: ModelRequest) -> str:
        """Omit per-attempt transport time remaining from model semantics."""
        return key.fingerprint(
            "output",
            (
                request.max_output_tokens,
                request.use_provider_output_limit,
                request.discovery_output_bytes,
            ),
        )

    @classmethod
    def identify(  # noqa: PLR0913 - Each field belongs to an independently observed boundary.
        cls,
        *,
        key: ExecutionKey,
        owner: ReaderInvocation,
        request: ModelRequest,
        stage_pass: str,
        profile: JsonValue,
        policy: str,
        content: bytes | None,
    ) -> LogicalRequest:
        """Frame semantic fields once, independent of JSON envelope whitespace."""
        if not request.provider_stage:
            raise IdempotencyConflictError
        instructions = key.fingerprint("instructions", request.instructions)
        schema = key.fingerprint("schema", request.response_schema_json)
        context = key.fingerprint(
            "context",
            (
                request.context_json,
                request.approved_concept_aliases,
                request.approved_concept_pins,
                request.discovery_continuation,
                request.discovery_pending_concepts,
            ),
        )
        evidence = cls.evidence(key=key, request=request)
        output = cls.output(key=key, request=request)
        provider = key.fingerprint("profile", profile)
        assembled = (
            None
            if content is None
            else key.fingerprint("assembled", _OBJECT.validate_json(content))
        )
        identity = key.fingerprint(
            "logical",
            (
                owner.id.value,
                owner.issuance,
                request.provider_stage,
                stage_pass,
                instructions,
                schema,
                context,
                evidence,
                output,
                provider,
                policy,
                assembled,
            ),
        )
        return LogicalRequest(
            id=identity,
            run_id=owner.run_id,
            invocation_id=owner.id,
            issuance=owner.issuance,
            stage=request.provider_stage,
            stage_pass=stage_pass,
            instructions=instructions,
            schema=schema,
            context=context,
            evidence=evidence,
            output_settings=output,
            provider_profile=provider,
            policy=policy,
            assembled=assembled,
        )

    @staticmethod
    def bind(
        *, owner: ReaderInvocation, prepared: LogicalRequest, expected_id: str | None = None
    ) -> LogicalRequest:
        """Allow only exact identity recovery, never a changed input on an old ID."""
        if (
            (expected_id is not None and prepared.id != expected_id)
            or prepared.invocation_id != owner.id
            or prepared.run_id != owner.run_id
            or prepared.issuance != owner.issuance
            or prepared.reservation_ids
            or prepared.attempts
            or prepared.journal_reads
        ):
            raise IdempotencyConflictError
        for saved in owner.requests:
            if saved.id == prepared.id:
                if (
                    not saved.complete_history
                    or replace(saved, reservation_ids=(), attempts=(), journal_reads=()) != prepared
                ):
                    raise IdempotencyConflictError
                return saved
        if expected_id is not None:
            raise IdempotencyConflictError
        return prepared

    @staticmethod
    def mapped(
        *, key: ExecutionKey, logical: LogicalRequest, content: bytes | None
    ) -> tuple[str, str]:
        """Fingerprint the actual mapped messages and schema before handing off bytes."""
        if content is None:
            return logical.instructions, logical.schema
        body = _OBJECT.validate_json(content)
        return (
            key.fingerprint("messages", body["messages"]),
            key.fingerprint("response_format", body["response_format"]),
        )
