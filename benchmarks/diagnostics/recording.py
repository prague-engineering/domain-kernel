"""Witness the existing paired harness at its ModelGateway boundary."""

import json
from dataclasses import asdict, dataclass, field
from time import monotonic_ns
from typing import TYPE_CHECKING, Literal, Protocol, Self, override

from pydantic import BaseModel, JsonValue, NonNegativeInt, PositiveInt, TypeAdapter

from benchmarks.diagnostics.protocol import Limits, Profile
from benchmarks.diagnostics.trace import Arm, Artifact, Digest, Text, fingerprint
from benchmarks.procurement_run import REVIEW_CAP, DirectDraft
from domain_kernel import ModelGateway, ModelRequest, ModelResponse
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.protocols.schema_discovery_gateway import (
    SchemaDiscoveryGateway,
)
from domain_kernel.discovery.application.schemas.compact.draft import _Draft
from domain_kernel.discovery.application.schemas.compact.orientation import _Orientation
from domain_kernel.discovery.application.schemas.compact.span_draft import _SpanDraft
from domain_kernel.discovery.application.schemas.compact.span_repair import _SpanRepair
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError

if TYPE_CHECKING:
    from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse


_OBJECT = TypeAdapter(dict[str, JsonValue])


def _stable_source(source: JsonValue) -> None:
    """Remove only per-workspace identifiers and volatile file acquisition metadata."""
    if isinstance(source, dict):
        for key in ("project_id", "source_id"):
            _ = source.pop(key, None)
        origin = source.get("origin")
        if isinstance(origin, dict):
            fields = origin.get("fields", origin)
            if isinstance(fields, dict):
                # FileOrigin omits a null listing version in the SDK record.
                if fields.get("listing_version") is None:
                    _ = fields.pop("listing_version", None)
                for key in ("acquired_at", "provider_scope", "provider_version"):
                    _ = fields.pop(key, None)


def normalize_inputs(inputs: JsonValue) -> None:
    """Remove volatile source identifiers from detached groups before comparison."""
    if isinstance(inputs, list):
        for part in inputs:
            citations = part.get("evidence") if isinstance(part, dict) else None
            if isinstance(citations, list):
                for citation in citations:
                    if isinstance(citation, dict):
                        _ = citation.pop("id", None)
                        _stable_source(citation.get("source"))
                        processing = citation.get("processing")
                        if isinstance(processing, dict):
                            _stable_source(processing.get("source"))


def _selected(data: dict[str, JsonValue], frame: dict[str, JsonValue], *, static: bool) -> None:
    """Hold only downstream model choices out of a prespecified retrieval template."""
    if not static or data.get("provider_stage") not in {
        "schema-compact-draft",
        "schema-compact-repair",
    }:
        raise ValueError("Only a compact downstream template can use a selected window")
    _ = data.pop("inputs", None)
    if frame.get("review_pass") == "targeted":
        _ = frame.pop("question_targets", None)
        _ = frame.pop("question_scope", None)
    for key in ("question_plan", "vocabulary", "original_passages"):
        _ = frame.pop(key, None)


def _context_sources(sources: JsonValue) -> None:
    """Compare both sides of a supersession by stable revision and origin."""
    if isinstance(sources, list):
        for source in sources:
            fields = source.get("fields") if isinstance(source, dict) else None
            if isinstance(fields, dict):
                for key in ("revision", "supersedes"):
                    revision = fields.get(key)
                    if isinstance(revision, dict):
                        _stable_source(revision.get("fields"))


def request_digest(payload: str, *, static: bool, selected_window: bool = False) -> str:
    """Pin fixed SDK context, source roles, citation locations and limits alongside text."""
    data = _OBJECT.validate_json(payload)
    for key in ("scope", "request_id"):
        _ = data.pop(key, None)
    context = data.pop("context_json", None)
    frame = _OBJECT.validate_json(context) if isinstance(context, str) else {}
    if static:
        _ = frame.pop("attempt", None)
    if selected_window:
        _selected(data, frame, static=static)
    if static and frame.get("review_pass") in ("whole-graph", "targeted"):
        _ = frame.pop("draft", None)
        if "read_only" in frame:
            frame["read_only"] = []
        if frame.get("review_pass") == "targeted":
            _ = frame.pop("grounded_gaps", None)
    _context_sources(frame.get("source_context"))
    normalize_inputs(data.get("inputs"))
    return fingerprint(json.dumps([data, frame], sort_keys=True, allow_nan=False).encode())


class _Group(BaseModel):
    text: str


class _Envelope(BaseModel):
    request_id: str
    provider_stage: str | None
    instructions: str
    response_schema_json: str
    inputs: tuple[_Group, ...]
    max_output_tokens: PositiveInt | None = None
    context_json: str | None
    timeout_seconds: float | None = None
    discovery_output_bytes: PositiveInt | None = None


class Specification(Artifact):
    """Expected effective instructions, schema, ordered groups and stable frame."""

    stage: Text
    instructions: Digest
    response_schema: Digest
    groups: tuple[Digest, ...]
    template: Digest

    @classmethod
    def from_payload(cls, payload: str, *, selected_window: bool = False) -> Self:
        """Recompute the declared pins from the captured SDK bytes."""
        request = _Envelope.model_validate_json(payload, strict=True)
        return cls(
            stage=request.provider_stage or "unspecified",
            instructions=fingerprint(request.instructions.encode()),
            response_schema=fingerprint(request.response_schema_json.encode()),
            groups=()
            if selected_window
            else tuple(fingerprint(i.text.encode()) for i in request.inputs),
            template=request_digest(payload, static=True, selected_window=selected_window),
        )

    @classmethod
    def capture(cls, request: ModelRequest) -> Self:
        """Observe individual bytes before any deserialization or normalization."""
        return cls.from_payload(envelope(request))


type SendStatus = Literal[
    "returned",
    "truncated",
    "failed",
    "inference error",
    "retryable denial",
    "resource limit",
]


def _failure(error: InferenceError | ResourceLimitError) -> SendStatus:
    """Distinguish SDK failures that can still yield proposals, without exception text."""
    if type(error) is InferenceError and not error.retryable:
        return "inference error"
    if type(error) is DispatchDeniedError and error.retryable:
        return "retryable denial"
    if type(error) is ResourceLimitError:
        return "resource limit"
    # Never play an uncertain dispatch, timeout or opaque failure as a normal refusal.
    return "failed"


class Attempt(Artifact):
    """One SDK send, including partial responses. An SDK send proves no external work."""

    sequence: PositiveInt
    request_id: Text
    sdk_attempt: PositiveInt | None
    request_bytes: Text
    spec: Specification
    stage: Text
    elapsed_ns: NonNegativeInt
    status: SendStatus
    raw: str | None
    model: Text | None
    endpoint_digest: Digest | None
    provider_receipt: Text | None
    input_tokens: NonNegativeInt | None
    output_tokens: NonNegativeInt | None

    def consistent(self, *, position: int, expected_model: str) -> bool:
        """Check duplicated receipt fields against the envelope, never just a sidecar."""
        try:
            request = _Envelope.model_validate_json(self.request_bytes, strict=True)
            frame = _OBJECT.validate_json(request.context_json or "{}")
            recorded = Specification.from_payload(self.request_bytes)
        except ValueError:
            return False
        if "attempt" in frame:
            ordinal_matches = type(frame["attempt"]) is int and self.sdk_attempt == frame["attempt"]
        else:
            # Work.ordered checks the actual ordinal against the ordered request group.
            ordinal_matches = (self.sdk_attempt is not None) == recorded.stage.startswith(
                "schema-compact-"
            )
        return (
            self.sequence == position
            and self.request_id == request.request_id
            and self.spec == recorded
            and self.stage == frame.get("review_pass", recorded.stage)
            and ordinal_matches
            and self.has_consistent_outcome()
            and (self.model is None or self.model == expected_model)
        )

    def has_consistent_outcome(self) -> bool:
        """Only returned or truncated SDK responses can have provider metadata."""
        if self.status == "returned":
            return bool(self.raw) and self.model is not None
        if self.status == "truncated":
            return self.model is not None
        return (
            self.raw is None
            and self.model is None
            and self.endpoint_digest is None
            and self.provider_receipt is None
            and self.input_tokens is None
            and self.output_tokens is None
        )

    def exchange(self) -> str:
        """Pin the ordered full request and actual reply for independent SDK reconstruction."""
        values = (
            self.sequence,
            request_digest(self.request_bytes, static=False),
            self.status,
            self.model,
            self.endpoint_digest,
            self.raw,
        )
        return fingerprint(json.dumps(values, separators=(",", ":")).encode())

    def empty_edit(self) -> bool:
        """A successful checks-only return cannot itself change the proposed model."""
        if self.spec.stage != "schema-compact-repair" or self.status != "returned":
            return False
        try:
            repair = _SpanRepair.model_validate_json(self.raw or "")
        except ValueError:
            return False
        return not (
            repair.drop or repair.upsert.entries() or repair.label_edits or repair.label_flags
        )

    def structured(self) -> bool:
        """Use the installed reader's structural contracts without rerunning inference."""
        if self.status != "returned" or not self.raw:
            return False
        try:
            match self.spec.stage:
                case "schema-compact-orientation":
                    overview = _Orientation.model_validate_json(self.raw)
                    request = _Envelope.model_validate_json(self.request_bytes, strict=True)
                    frame = _OBJECT.validate_json(request.context_json or "{}")
                    scope = frame.get("question_scope")
                    if not isinstance(scope, dict) or not _orientation_matches(
                        overview, scope, len(request.inputs)
                    ):
                        return False
                case "schema-compact-draft":
                    draft = _SpanDraft.model_validate_json(self.raw)
                    _Draft.require_distinct(entries=draft.entries(), maximum=REVIEW_CAP)
                    if draft.unresolved_facets:
                        return False
                case "schema-compact-repair":
                    _ = _SpanRepair.model_validate_json(self.raw)
                case "procurement_direct":
                    direct = DirectDraft.model_validate_json(self.raw, strict=True)
                    if len(direct.proposals) + len(direct.clarifications) > REVIEW_CAP or len(
                        {p.id for p in direct.proposals}
                    ) != len(direct.proposals):
                        return False
                case _:
                    _ = _OBJECT.validate_json(self.raw)
        except (ValueError, InferenceError):
            return False
        return True

    @property
    def identity(self) -> str:
        """Distinguish repeated sends of the same request."""
        return f"{self.sequence}/{fingerprint(self.request_bytes.encode())}"


def _orientation_matches(overview: _Orientation, scope: dict[str, JsonValue], count: int) -> bool:
    """Check original questions and citation ranges before admitting a selection."""
    return (
        len(overview.focus) == len(scope)
        and {row.question_id for row in overview.focus} == scope.keys()
        and all(1 <= n <= count for row in overview.focus for n in row.passages)
        and all(1 <= n <= count for item in overview.entries for n in item.citations)
    )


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

    @property
    def supports_schema_discovery(self) -> bool:
        """Observe the transport without adding a capability it does not offer."""
        return (
            isinstance(self.transport, SchemaDiscoveryGateway)
            and self.transport.supports_schema_discovery
        )

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        frame = TypeAdapter(dict[str, object]).validate_json(request.context_json or "{}")
        spec = Specification.capture(request)
        # Compact retries share the request ID. The SDK keeps ordinals out of model input.
        index = (
            1 + sum(a.request_id == request.request_id for a in self.attempts)
            if spec.stage.startswith("schema-compact-")
            else None
        )
        payload = envelope(request)
        stage = frame.get("review_pass")
        started = monotonic_ns()
        response: ModelResponse | TruncatedResponse | None = None
        raw = None
        status: SendStatus = "failed"
        try:
            response = await self.transport.generate(request=request)
        except TruncatedResponseError as error:
            response = error.response
            raw = response.fragment
            status = "truncated"
            raise
        except (InferenceError, ResourceLimitError) as error:
            status = _failure(error)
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
                    sdk_attempt=index,
                    request_bytes=payload,
                    spec=spec,
                    stage=stage if isinstance(stage, str) else spec.stage,
                    elapsed_ns=monotonic_ns() - started,
                    status=status,
                    raw=raw,
                    model=response.model_id if response else None,
                    endpoint_digest=fingerprint(response.provider_endpoint.encode())
                    if response and response.provider_endpoint
                    else None,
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


class _Replayed(Protocol):
    """Match this assignment against the host's independently rebuilt exchanges."""

    def matches(self, work: "Work") -> bool: ...


type Terminal = Literal["complete", "incomplete", "failed", "blocked", "ineligible"]


class Work(Artifact):
    """Record all transport activity including selection. Unknown is never measured zero."""

    arm: Arm
    conditions: Conditions
    attempts: tuple[Attempt, ...]
    transport_identities: tuple[Text, ...] | None
    transport_endpoints: tuple[Digest, ...] | None
    effective_output_limits: tuple[PositiveInt, ...] | None
    cost_micro_usd: NonNegativeInt | None
    context_tokens: NonNegativeInt | None
    elapsed_ns: NonNegativeInt
    terminal: Terminal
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

    def binding_issues(
        self,
        *,
        expected: Conditions,
        stages: tuple[Specification, ...],
        extraction_only: bool,
        reconstruction: _Replayed | None = None,
    ) -> tuple[str, ...]:
        """Check the assignment, stage sequence and the independently tracked transport."""
        issues: list[str] = []
        omit: set[str] = set() if extraction_only else {"retrieval"}
        if self.conditions.model_dump(exclude=omit) != expected.model_dump(exclude=omit):
            issues.append("unmatched conditions")
        if (
            self.transport_identities is not None
            and tuple(send.identity for send in self.attempts) != self.transport_identities
        ):
            issues.append("unreconciled transport")
        if any(
            not send.consistent(position=i, expected_model=expected.profile.model)
            or self._planned(i - 1, stages, extraction_only=extraction_only) is None
            for i, send in enumerate(self.attempts, 1)
        ):
            issues.append("changed request or model")
        endpoint = fingerprint(expected.profile.endpoint.encode())
        routes = (endpoint,) * len(self.attempts)
        if self.transport_endpoints is not None and self.transport_endpoints != routes:
            issues.append("unreconciled transport endpoint")
        if any(
            send.endpoint_digest is not None and send.endpoint_digest != endpoint
            for send in self.attempts
        ):
            issues.append("different provider endpoint")
        if not self.ordered(stages, extraction_only=extraction_only):
            issues.append("missing or reordered attempt")
        if any(
            s.stage.startswith("schema-compact-") or s.stage == "procurement_direct" for s in stages
        ) and (reconstruction is None or not reconstruction.matches(self)):
            issues.append("missing or different SDK reconstruction")
        return tuple(issues)

    def consumption_issues(self, expected: Conditions) -> tuple[str, ...]:
        """Retain incomplete results and resource limits separately from identity."""
        return self.measurement_issues() + self.opportunity_issues(expected)

    @property
    def latency_ns(self) -> int | None:
        """The SDK interval must contain all serial sends."""
        return (
            self.elapsed_ns
            if sum(send.elapsed_ns for send in self.attempts) <= self.elapsed_ns
            else None
        )

    def measurement_issues(self) -> tuple[str, ...]:
        """Retain missing or contradictory observations independently of the allowance."""
        issues: list[str] = []
        if self.transport_identities is None:
            issues.append("unreconciled transport")
        if self.transport_endpoints is None:
            issues.append("unreconciled transport endpoint")
        if any(
            send.status in ("returned", "truncated") and send.endpoint_digest is None
            for send in self.attempts
        ):
            issues.append("unreported provider endpoint")
        if self.terminal != "complete" or not self.finished_stages():
            issues.append("incomplete assignment")
        if self.latency_ns is None:
            issues.append("inconsistent elapsed time")
        if self.total_tokens(output=False) is None:
            issues.append("unknown input tokens")
        if self.total_tokens(output=True) is None:
            issues.append("unknown output tokens")
        if self.cost_micro_usd is None:
            issues.append("unknown cost")
        return tuple(issues)

    def opportunity_issues(self, expected: Conditions) -> tuple[str, ...]:
        """Only matched opportunities can support semantic comparisons."""
        limits = expected.profile.limits
        issues: list[str] = []
        if self.context_tokens is None:
            issues.append("unknown context")
        if self.terminal == "ineligible" or (
            self.context_tokens is not None and self.context_tokens > limits.context_tokens
        ):
            issues.append("ineligible window")
        if not self._opportunity(limits):
            issues.append("unverified or conflicting per-send allowance")
        issues.extend(self._resources(expected))
        return tuple(issues)

    def audit(
        self,
        *,
        expected: Conditions,
        stages: tuple[Specification, ...],
        extraction_only: bool,
        reconstruction: _Replayed | None = None,
    ) -> tuple[str, ...]:
        """Reconcile both identity and consumption for a single task."""
        return self.binding_issues(
            expected=expected,
            stages=stages,
            extraction_only=extraction_only,
            reconstruction=reconstruction,
        ) + self.consumption_issues(expected)

    def final_attempts(self) -> tuple[Attempt, ...]:
        """Keep retries within a logical pass, even for a shared provider schema."""
        return tuple(
            send
            for i, send in enumerate(self.attempts)
            if i + 1 == len(self.attempts) or self.attempts[i + 1].stage != send.stage
        )

    def finished_stages(self) -> bool:
        """Only the final attempt in each pass can establish a usable structured response."""
        return bool(self.attempts) and all(send.structured() for send in self.final_attempts())

    def _opportunity(self, limits: Limits) -> bool:
        """Reconcile actual transport caps, SDK requests and usage independently."""
        if self.effective_output_limits is None or len(self.effective_output_limits) != len(
            self.attempts
        ):
            return False
        for send, bound in zip(self.attempts, self.effective_output_limits, strict=True):
            try:
                request = _Envelope.model_validate_json(send.request_bytes, strict=True)
            except ValueError:
                return False
            if (
                bound != limits.per_send_output
                or request.timeout_seconds is None
                or not request.timeout_seconds >= limits.deadline_s
                or (
                    request.discovery_output_bytes is not None
                    and request.discovery_output_bytes < limits.output_bytes
                )
                or (request.max_output_tokens is not None and request.max_output_tokens < bound)
                or (send.input_tokens is not None and send.input_tokens > limits.per_send_input)
                or (send.output_tokens is not None and send.output_tokens > bound)
            ):
                return False
        return True

    def _planned(
        self, index: int, stages: tuple[Specification, ...], *, extraction_only: bool
    ) -> int | None:
        """A host can preapprove a selection policy without predicting model choices."""
        send = self.attempts[index]
        if send.spec in stages:
            return stages.index(send.spec)
        if extraction_only or self.arm != "open":
            return None
        before = self.attempts[:index]
        if send.stage == "targeted":
            permitted = any(a.stage == "whole-graph" for a in before)
        else:
            permitted = any(a.stage == "schema-compact-orientation" for a in before)
        if not permitted:
            return None
        try:
            policy = Specification.from_payload(send.request_bytes, selected_window=True)
            return stages.index(policy)
        except ValueError:
            return None

    def ordered(self, stages: tuple[Specification, ...], *, extraction_only: bool = True) -> bool:
        """Each serial stage starts at one. Retries must be contiguous and in order."""
        previous = -1
        count = 0
        for index, send in enumerate(self.attempts):
            position = self._planned(index, stages, extraction_only=extraction_only)
            if position is None or position < previous:
                return False
            count = count + 1 if previous == position else 1
            if count > 1 and (
                send.stage in ("whole-graph", "targeted", "procurement_direct")
                or send.request_id != self.attempts[index - 1].request_id
                or self.attempts[index - 1].structured()
            ):
                return False
            if (send.sdk_attempt or 1) != count:
                return False
            previous = position
        return True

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
            if measured is not None and measured > maximum:
                issues.append("exceeded " + name)
        return tuple(issues)
