"""Witness the existing paired harness at its ModelGateway boundary."""

import json
from dataclasses import asdict, dataclass, field
from time import monotonic_ns
from typing import TYPE_CHECKING, Literal, Self, override

from pydantic import NonNegativeInt, PositiveInt, TypeAdapter

from benchmarks.diagnostics.protocol import Profile
from benchmarks.diagnostics.trace import Arm, Artifact, Digest, Text, fingerprint
from domain_kernel import ModelGateway, ModelRequest, ModelResponse
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)

if TYPE_CHECKING:
    from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse


class Specification(Artifact):
    """Expected effective instructions, schema and ordered groups for a stage."""

    stage: Text
    instructions: Digest
    response_schema: Digest
    groups: tuple[Digest, ...]

    @classmethod
    def capture(cls, request: ModelRequest) -> Self:
        """Observe individual bytes before any deserialization or normalization."""
        return cls(
            stage=request.provider_stage or "unspecified",
            instructions=fingerprint(request.instructions.encode()),
            response_schema=fingerprint(request.response_schema_json.encode()),
            groups=tuple(fingerprint(i.text.encode()) for i in request.inputs),
        )


class Attempt(Artifact):
    """One SDK send, including partial responses. An SDK send proves no external work."""

    sequence: PositiveInt
    request_id: Text
    sdk_attempt: PositiveInt | None
    request_bytes: Text
    spec: Specification
    stage: Text
    elapsed_ns: NonNegativeInt
    status: Literal["returned", "truncated", "failed"]
    raw: str | None
    model: Text | None
    provider_receipt: Text | None
    input_tokens: NonNegativeInt | None
    output_tokens: NonNegativeInt | None

    @property
    def identity(self) -> str:
        """Distinguish repeated sends of the same request."""
        return f"{self.sequence}/{fingerprint(self.request_bytes.encode())}"


def envelope(request: ModelRequest) -> str:
    """Encode the actual SDK envelope. This does not claim HTTP wire visibility."""
    return json.dumps(
        asdict(request),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )


@dataclass(kw_only=True)
class Recorder(ModelGateway):
    """Capture a serial paired packet. No retry loop or provider selection."""

    transport: ModelGateway
    attempts: list[Attempt] = field(default_factory=list[Attempt], init=False)
    supports_schema_discovery: bool = True

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        frame = TypeAdapter(dict[str, object]).validate_json(request.context_json or "{}")
        index = frame.get("attempt")
        spec = Specification.capture(request)
        payload = envelope(request)
        stage = frame.get("review_pass")
        started = monotonic_ns()
        response: ModelResponse | TruncatedResponse | None = None
        raw = None
        status: Literal["returned", "truncated", "failed"] = "failed"
        try:
            response = await self.transport.generate(request=request)
        except TruncatedResponseError as error:
            response = error.response
            raw = response.fragment
            status = "truncated"
            raise
        else:
            raw = response.output_json
            status = "returned"
            return response
        finally:
            self.attempts.append(
                Attempt(
                    sequence=len(self.attempts) + 1,
                    request_id=request.request_id,
                    sdk_attempt=index if type(index) is int else None,
                    request_bytes=payload,
                    spec=spec,
                    stage=stage if isinstance(stage, str) else spec.stage,
                    elapsed_ns=monotonic_ns() - started,
                    status=status,
                    raw=raw,
                    model=response.model_id if response else None,
                    provider_receipt=response.provider_request_id if response else None,
                    input_tokens=response.input_tokens if response else None,
                    output_tokens=response.output_tokens if response else None,
                )
            )


class Conditions(Artifact):
    """Independent host observation to compare against the precommitted assignment."""

    profile: Profile
    evidence: Digest
    questions: Digest
    schema_meaning: Digest
    retrieval: Digest
    order: PositiveInt
    work: Literal["cold", "reused"]


class Work(Artifact):
    """Record all transport activity including selection. Unknown is never measured zero."""

    arm: Arm
    conditions: Conditions
    attempts: tuple[Attempt, ...]
    transport_identities: tuple[Text, ...] | None
    cost_micro_usd: NonNegativeInt | None
    context_tokens: NonNegativeInt | None
    elapsed_ns: NonNegativeInt
    terminal: Literal["complete", "incomplete", "failed", "blocked", "ineligible"]
    reason: Text
    hidden_provider_activity: Literal["unknown"] = "unknown"

    def total_tokens(self, *, output: bool) -> int | None:
        """Propagate unknown quantities across retries and selection."""
        total = 0
        for send in self.attempts:
            value = send.output_tokens if output else send.input_tokens
            if value is None:
                return None
            total += value
        return total

    def audit(
        self, *, expected: Conditions, stages: tuple[Specification, ...], extraction_only: bool
    ) -> tuple[str, ...]:
        """Retain all reasons that preclude a comparison, independently of semantic quality."""
        issues: list[str] = []
        omit: set[str] = set() if extraction_only else {"retrieval"}
        if self.conditions.model_dump(exclude=omit) != expected.model_dump(exclude=omit):
            issues.append("unmatched conditions")
        limits = expected.profile.limits
        if self.context_tokens is None:
            issues.append("unknown context")
        elif self.context_tokens > limits.context_tokens or self.terminal == "ineligible":
            issues.append("ineligible window")
        if self.terminal != "complete" or not self.attempts:
            issues.append("incomplete assignment")
        if tuple(send.identity for send in self.attempts) != self.transport_identities:
            issues.append("unreconciled transport")
        if any(
            send.spec not in stages
            or (send.model is not None and send.model != expected.profile.model)
            for send in self.attempts
        ):
            issues.append("changed request or model")
        issues.extend(self._resources(expected))
        return tuple(issues)

    def _resources(self, expected: Conditions) -> tuple[str, ...]:
        limits = expected.profile.limits
        issues: list[str] = []
        for name, measured, maximum in (
            ("calls", len(self.attempts), limits.calls),
            ("input tokens", self.total_tokens(output=False), limits.input_tokens),
            ("output tokens", self.total_tokens(output=True), limits.output_tokens),
            (
                "input bytes",
                sum(len(a.request_bytes.encode()) for a in self.attempts),
                limits.input_bytes,
            ),
            (
                "output bytes",
                sum(len(a.raw.encode()) for a in self.attempts if a.raw is not None),
                limits.output_bytes,
            ),
            ("deadline", self.elapsed_ns, limits.deadline_s * 1_000_000_000),
            ("cost", self.cost_micro_usd, limits.spend_micro_usd),
        ):
            if measured is None:
                issues.append("unknown " + name)
            elif measured > maximum:
                issues.append("exceeded " + name)
        return tuple(issues)
