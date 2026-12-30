"""Independently reassemble one recorded SDK path without an external transport."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, override

from benchmarks.diagnostics.recording import Attempt, Work, envelope, request_digest
from benchmarks.diagnostics.trace import Arm, Artifact, Digest, Stage, Trace, fingerprint
from benchmarks.diagnostics.views import Kind, Link, Outputs, RecordedBlind, View
from benchmarks.procurement_run import DirectDraft, run_packet
from domain_kernel import ModelGateway, ModelRequest, ModelResponse
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse
from domain_kernel.discovery.application.schemas.compact.span_draft import _SpanDraft
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.procurement_data import Packet


def _raw(work: Work) -> dict[tuple[Kind, int], str]:
    """Original meanings only. Never infer a first answer from the review or retry."""
    first = next(
        (
            send
            for send in work.attempts
            if send.stage in ("schema-compact-draft", "procurement_direct")
        ),
        None,
    )
    if first is None or first.spec.stage != first.stage or not first.raw or not first.structured():
        return {}
    result: dict[tuple[Kind, int], str] = {}
    if first.stage == "procurement_direct":
        direct = DirectDraft.model_validate_json(first.raw, strict=True)
        for i, proposal in enumerate(direct.proposals, 1):
            result[(proposal.kind, i)] = proposal.meaning
        questions = tuple(direct.clarifications)
    else:
        draft = _SpanDraft.model_validate_json(first.raw)
        for i, concept in enumerate(draft.concepts, 1):
            result[("concept", i)] = concept.meaning
        for i, relationship in enumerate(draft.relationships, len(draft.concepts) + 1):
            result[("relationship", i)] = relationship.meaning
        questions = tuple(p.text for p in draft.questions)
    for i, question in enumerate(questions, 1):
        result[("clarification", i)] = question
    return result


def checkpoint_targets(work: Work, outputs: Outputs) -> dict[Stage, dict[tuple[Kind, int], str]]:
    """Index the actual replies. An unavailable projection differs from an empty one."""
    result = {Stage.RAW: _raw(work)}
    handoff = Stage.NORMALIZED if work.arm == "direct" else Stage.RECONCILED
    for stage, view in (
        (handoff, outputs.handoff),
        (Stage.REVIEWED, outputs.reviewed),
        (Stage.REOPENED, outputs.reopened),
    ):
        if view is not None:
            result[stage] = view.targets()
    return result


class Reconstruction(Artifact):
    """Host-provided independent rebuild of the requests and visible terminal projection."""

    origin: Literal["replayed"] = "replayed"
    arm: Arm
    exchanges: tuple[Digest, ...]
    complete: bool
    terminal: RecordedBlind

    def matches(self, work: Work) -> bool:
        """Check dynamic review drafts and gaps as well as static prompt material."""
        try:
            return self.arm == work.arm and self.exchanges == tuple(
                a.exchange() for a in work.attempts
            )
        except ValueError:
            return False

    def same_output(self, *, work: Work, outputs: Outputs) -> bool:
        """Confirm the full automated handoff even if individual observations are missing."""
        try:
            return self.matches(work) and View.from_blind(self.terminal).same_model(outputs.handoff)
        except ValueError:
            return False

    def supports(
        self, *, work: Work, traces: tuple[Trace, ...], links: tuple[Link, ...], outputs: Outputs
    ) -> bool:
        """Check the full handoff before matching independent marks to indexed outputs."""
        terminal = outputs.handoff
        if not terminal or not self.same_output(work=work, outputs=outputs):
            return False
        answers = checkpoint_targets(work, outputs)
        requested = tuple(
            (trace.key.question, trace.key.observable, row.stage, value)
            for trace in traces
            for row in trace.rows
            if row.stage in answers and row.state == "observed" and row.reading
            for value in row.reading.value
        )
        raw_positions = {(m.kind, m.position) for m in links if m.stage == Stage.RAW}
        if raw_positions != answers[Stage.RAW].keys():
            return False
        return tuple(
            (m.question, m.observable, m.stage, m.value) for m in links
        ) == requested and all(
            link.quote == answers[link.stage].get((link.kind, link.position)) for link in links
        )


@dataclass(kw_only=True)
class _LocalReplies(ModelGateway):
    """Supply only recorded SDK outcomes in order. Never fall back to a real provider."""

    calls: tuple[Attempt, ...]
    endpoint: str
    position: int = 0
    mismatch: bool = False

    @property
    def supports_schema_discovery(self) -> bool:
        return True

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        if self.position >= len(self.calls):
            self.mismatch = True
            raise ValueError("Unrecorded request")
        expected = self.calls[self.position]
        if (
            request_digest(envelope(request), static=False)
            != request_digest(expected.request_bytes, static=False)
            or expected.status == "failed"
            or not expected.has_consistent_outcome()
            or (expected.status == "truncated" and not expected.endpoint_digest)
            or (
                expected.endpoint_digest is not None
                and expected.endpoint_digest != fingerprint(self.endpoint.encode())
            )
        ):
            self.mismatch = True
            raise ValueError("Different SDK request or unavailable return")
        self.position += 1
        return _replay(expected, endpoint=self.endpoint if expected.endpoint_digest else None)


def _replay(expected: Attempt, *, endpoint: str | None) -> ModelResponse:
    """Recreate only the witnessed SDK outcome, never parse a fragment as a completion."""
    if expected.status == "inference error":
        raise InferenceError
    if expected.status == "retryable denial":
        raise DispatchDeniedError(retryable=True)
    if expected.status == "resource limit":
        raise ResourceLimitError
    if not expected.model:
        raise ValueError("Missing model on recorded response")
    if expected.status == "truncated" and endpoint:
        raise TruncatedResponseError(
            response=TruncatedResponse(
                fragment=expected.raw,
                model_id=expected.model,
                provider_endpoint=endpoint,
                provider_request_id=expected.provider_receipt,
                input_tokens=expected.input_tokens,
                output_tokens=expected.output_tokens,
            )
        )
    if expected.status != "returned" or not expected.raw:
        raise ValueError("Unavailable return")
    return ModelResponse(
        provider_endpoint=endpoint,
        output_json=expected.raw,
        model_id=expected.model,
        provider_request_id=expected.provider_receipt,
        input_tokens=expected.input_tokens,
        output_tokens=expected.output_tokens,
    )


async def reconstruct(
    *, packet: "Packet", root: "Path", workspace: "Path", work: Work
) -> Reconstruction:
    """Run the pinned harness from authorized copies with egress denied in a new workspace."""
    workspace.mkdir(mode=0o700, parents=True, exist_ok=False)
    replies = _LocalReplies(calls=work.attempts, endpoint=work.conditions.profile.endpoint)
    (outcome,) = await run_packet(
        packet=packet,
        arm=work.arm,
        root=root,
        workspace=workspace,
        provider=replies,
        pack=None,
        profile=work.conditions.profile.name,
    )
    if replies.mismatch:
        raise ValueError("Different SDK request or unavailable return")
    if replies.position != len(work.attempts):
        raise ValueError("Recorded attempts remain after the installed path terminated")
    return Reconstruction(
        arm=work.arm,
        exchanges=tuple(a.exchange() for a in work.attempts),
        complete=outcome.complete,
        terminal=outcome.blind,
    )
