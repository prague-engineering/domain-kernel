"""Extract only declared metadata from actual responses, before vendor normalization."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError

from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.domain.value_objects.provider_report import ProviderReport
from domain_kernel.shared.json_value import JsonValue

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.domain.value_objects.dispatch_attempt import DispatchAttempt


_OBJECT = TypeAdapter(dict[str, JsonValue])


class ReceiptMapper:
    """Preserve each well-formed reported field even when the completion itself is invalid."""

    @staticmethod
    def echo(*, body: bytes, credential: str) -> bool:
        """Reject credential echoes and private identifiers before vendor processing."""
        if credential.encode() in body:
            return True
        try:
            data = _OBJECT.validate_json(body)
        except ValidationError:
            return False
        return any(
            AttemptPolicy.restricted_identifier(data.get(field))
            for field in ("id", "model", "model_snapshot")
        ) or (b"\\" in body and credential.encode() in _OBJECT.dump_json(data))

    @staticmethod
    def _object(value: JsonValue) -> dict[str, JsonValue]:
        """Do not coerce arrays, scalars or malformed usage objects."""
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _count(value: JsonValue) -> int | None:
        """A missing field, float, boolean or negative count supplies no integer measurement."""
        return value if type(value) is int and value >= 0 else None

    @classmethod
    def report(cls, *, data: dict[str, JsonValue], credential: str) -> ProviderReport:
        """Keep provider facts independent of any deployment selected by the host."""
        usage = cls._object(data.get("usage"))
        prompt = cls._object(usage.get("prompt_tokens_details"))
        completion = cls._object(usage.get("completion_tokens_details"))
        cache = usage.get("cache_hit")
        return ProviderReport(
            source="provider",
            model=AttemptPolicy.identifier(data.get("model"), credential=credential),
            snapshot=AttemptPolicy.identifier(data.get("model_snapshot"), credential=credential),
            input_tokens=cls._count(usage.get("prompt_tokens")),
            output_tokens=cls._count(usage.get("completion_tokens")),
            total_tokens=cls._count(usage.get("total_tokens")),
            reasoning_tokens=cls._count(completion.get("reasoning_tokens")),
            cached_tokens=cls._count(prompt.get("cached_tokens")),
            cache_write_tokens=cls._count(prompt.get("cache_write_tokens")),
            cache_hit=cache if type(cache) is bool else None,
        )

    @classmethod
    def completion(
        cls, *, recorder: RequestRecorder, body: bytes, credential: str, success: bool
    ) -> DispatchAttempt:
        """Measure UTF-8 output and complete HTTP entity bytes at their respective boundaries."""
        current = recorder.attempt
        if current is None:
            raise ValueError("Commit an attempt before reading its response.")
        key = recorder.writer.key
        observed = replace(
            current,
            envelope_bytes=len(body),
            envelope_size="exact",
            uncertain=not success,
            envelope=key.body("envelope", body),
            outcome="invalid" if success else "failed",
        )
        try:
            data = _OBJECT.validate_json(body)
        except ValidationError:
            return observed
        observed = replace(observed, report=cls.report(data=data, credential=credential))
        choices = data.get("choices")
        if not success or not isinstance(choices, (list, tuple)) or len(choices) != 1:
            return observed
        choice = cls._object(choices[0])
        content = cls._object(choice.get("message")).get("content")
        if isinstance(content, str):
            observed = AttemptPolicy.output(
                attempt=observed, key=key, body=content.encode(), complete=True
            )
        if choice.get("finish_reason") == "length" and observed.outcome != "oversize":
            observed = replace(observed, outcome="truncated")
        return observed
