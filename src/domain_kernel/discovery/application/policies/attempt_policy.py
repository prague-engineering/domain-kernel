"""Translate a bounded observation to a sanitized attempt receipt."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.results.model_response import ModelResponse
from domain_kernel.discovery.domain.value_objects.provider_report import ProviderReport

if TYPE_CHECKING:
    from collections.abc import Iterable

    from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.dispatch_attempt import DispatchAttempt


_PRIVATE_METADATA = re.compile(
    r"""
        (?:^|[\s/:=]) (?:sk-|ghp_|github_pat_|bearer\s)
      | [?&] (?:api[_-]?key|access_token|authorization) =
      | ^https?:// [^/]* @
    """,
    re.IGNORECASE | re.VERBOSE,
)


class AttemptPolicy:
    """Keep local observations distinct from provider, host and reader statements."""

    @staticmethod
    def total(observed: Iterable[int | None]) -> int | None:
        """A missing component leaves the aggregate unknown, including for otherwise zero usage."""
        count = 0
        for item in observed:
            if item is None:
                return None
            count += item
        return count

    @staticmethod
    def restricted_identifier(value: object) -> bool:
        """Reject recognizable authentication fields supplied as public identifiers."""
        return isinstance(value, str) and _PRIVATE_METADATA.search(value) is not None

    @classmethod
    def restricted_metadata(cls, response: ModelResponse | TruncatedResponse) -> bool:
        """Keep credential-shaped host metadata out of captures and admitted provenance."""
        return any(
            value and cls.restricted_identifier(value)
            for value in (
                response.model_id,
                response.provider_request_id,
                response.provider_endpoint,
            )
        )

    @classmethod
    def identifier(cls, value: object, *, credential: str | None = None) -> str | None:
        """Accept only bounded public model identifiers, excluding credential-shaped metadata."""
        if (
            not isinstance(value, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", value)
            or (credential and credential in value)
            or value.lower().startswith(("bearer", "https:", "http:"))
            or cls.restricted_identifier(value)
        ):
            return None
        return value

    @staticmethod
    def returned_bytes(response: ModelResponse | TruncatedResponse) -> int:
        """Include every returned model payload, before parsing or retaining any of them."""
        if not isinstance(response, ModelResponse):
            return len((response.fragment or "").encode())
        return sum(
            len(body.encode())
            for body in (
                response.output_json,
                response.discovery_binding_json,
                response.discovery_held_json,
                response.discovery_coverage_json,
            )
            if body is not None
        )

    @staticmethod
    def output(
        *, attempt: DispatchAttempt, key: ExecutionKey, body: bytes, complete: bool
    ) -> DispatchAttempt:
        """Use an inclusive byte ceiling and never label a partial stream complete."""
        oversized = len(body) > attempt.ceiling_bytes
        return replace(
            attempt,
            response_bytes=len(body),
            size="exact" if complete else "at_least",
            response=key.body("output", body) if complete else None,
            diagnostic=f"Exceeded the {attempt.ceiling_bytes} byte output budget. Inspect delivery."
            if oversized
            else attempt.diagnostic,
            outcome="oversize" if oversized else "received" if complete else attempt.outcome,
        )

    @classmethod
    def received(
        cls,
        *,
        attempt: DispatchAttempt,
        key: ExecutionKey,
        response: ModelResponse | TruncatedResponse,
    ) -> DispatchAttempt:
        """Record complete normalized output separately from a measured HTTP envelope."""
        content = response.output_json if isinstance(response, ModelResponse) else response.fragment
        observed = attempt
        size = cls.returned_bytes(response)
        if size > observed.ceiling_bytes:
            observed = replace(
                observed,
                response_bytes=size,
                size="exact",
                response=key.body("output", content.encode()) if content is not None else None,
                diagnostic=(
                    f"Exceeded the {observed.ceiling_bytes} byte output budget. Inspect delivery."
                ),
                outcome="oversize",
            )
        elif content is not None:
            observed = replace(
                cls.output(attempt=observed, key=key, body=content.encode(), complete=True),
                response_bytes=size,
            )
        if attempt.report.source == "unknown":
            observed = replace(
                observed,
                report=ProviderReport(
                    source="host" if attempt.transport is None else "provider",
                    model=cls.identifier(response.model_id),
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                ),
            )
        if not isinstance(response, ModelResponse) and observed.outcome != "oversize":
            return replace(observed, outcome="truncated")
        return observed

    @staticmethod
    def invalid_diagnostic(attempt: DispatchAttempt) -> str:
        """Use only the original byte ceiling, even when validation follows a restart."""
        return f"Check the response schema and the {attempt.ceiling_bytes} byte limit."

    @classmethod
    def invalid(cls, attempt: DispatchAttempt) -> DispatchAttempt:
        """Retain measured facts and bounded guidance without any model text."""
        return replace(attempt, outcome="invalid", diagnostic=cls.invalid_diagnostic(attempt))

    @staticmethod
    def failure(*, attempt: DispatchAttempt, error: BaseException) -> DispatchAttempt:
        """Preserve prior facts without interpreting an exception as proof of delivery."""
        if attempt.outcome in ("oversize", "truncated", "invalid", "timeout", "denied"):
            return attempt
        if isinstance(error, asyncio.CancelledError):
            return replace(attempt, outcome="cancelled")
        if isinstance(error, (TimeoutError, InferenceTimeoutError)):
            return replace(attempt, outcome="timeout")
        if isinstance(error, DispatchDeniedError):
            return replace(attempt, outcome="denied")
        if isinstance(error, TruncatedResponseError):
            return replace(attempt, outcome="truncated")
        return replace(attempt, outcome="invalid" if attempt.outcome == "received" else "failed")
