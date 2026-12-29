"""Independently reassemble one recorded SDK path without an external transport."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, override

from benchmarks.diagnostics.recording import Attempt, Work, envelope, request_digest
from benchmarks.diagnostics.trace import Arm, Artifact, Digest, Stage, Text, Trace
from benchmarks.procurement_run import DirectDraft, run_packet
from benchmarks.procurement_score import Blind
from domain_kernel import ModelGateway, ModelRequest, ModelResponse
from domain_kernel.discovery.application.schemas.compact.span_draft import _SpanDraft

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.procurement_data import Packet


class Link(Artifact):
    """An independent reader maps each canonical fact to a literal proposal or question."""

    question: Text
    observable: Text
    stage: Stage
    value: Text
    quote: Text


def _raw(work: Work) -> set[str]:
    """Original meanings only. Never infer a first answer from the review or retry."""
    first = next(
        (
            send
            for send in work.attempts
            if send.stage in ("schema-compact-draft", "procurement_direct")
        ),
        None,
    )
    if first is None or not first.raw or not first.structured():
        return set()
    if first.spec.stage == "procurement_direct":
        direct = DirectDraft.model_validate_json(first.raw)
        return {p.meaning for p in direct.proposals}.union(direct.clarifications)
    draft = _SpanDraft.model_validate_json(first.raw)
    return {p.meaning for p in (*draft.concepts, *draft.relationships)}.union(
        p.text for p in draft.questions
    )


class Reconstruction(Artifact):
    """Host-provided independent rebuild of the requests and visible terminal projection."""

    origin: Literal["replayed"] = "replayed"
    arm: Arm
    exchanges: tuple[Digest, ...]
    complete: bool
    terminal: Blind

    def matches(self, work: Work) -> bool:
        """Check dynamic review drafts and gaps as well as static prompt material."""
        try:
            return self.arm == work.arm and self.exchanges == tuple(
                a.exchange() for a in work.attempts
            )
        except ValueError:
            return False

    def supports(self, *, work: Work, traces: tuple[Trace, ...], links: tuple[Link, ...]) -> bool:
        """Require an independently marked literal witness for each nonempty canonical value."""
        if not self.matches(work):
            return False
        handoff = Stage.NORMALIZED if self.arm == "direct" else Stage.RECONCILED
        terminal = {p.meaning for p in self.terminal.proposals}.union(self.terminal.clarifications)
        answers = {Stage.RAW: _raw(work), handoff: terminal}
        requested = tuple(
            (trace.key.question, trace.key.observable, row.stage, value)
            for trace in traces
            for row in trace.rows
            if row.stage in answers and row.state == "observed" and row.reading
            for value in row.reading.value
        )
        return tuple(
            (m.question, m.observable, m.stage, m.value) for m in links
        ) == requested and all(link.quote in answers[link.stage] for link in links)


@dataclass(kw_only=True)
class _LocalReplies(ModelGateway):
    """Supply only already recorded returns in order. Never fall back to a real provider."""

    calls: tuple[Attempt, ...]
    position: int = 0

    @property
    def supports_schema_discovery(self) -> bool:
        return True

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        if self.position >= len(self.calls):
            raise ValueError("Unrecorded request")
        expected = self.calls[self.position]
        if (
            request_digest(envelope(request), static=False)
            != request_digest(expected.request_bytes, static=False)
            or expected.status != "returned"
            or not expected.raw
            or not expected.model
        ):
            raise ValueError("Different SDK request or unavailable return")
        self.position += 1
        return ModelResponse(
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
    replies = _LocalReplies(calls=work.attempts)
    (outcome,) = await run_packet(
        packet=packet,
        arm=work.arm,
        root=root,
        workspace=workspace,
        provider=replies,
        pack=None,
        profile=work.conditions.profile.name,
    )
    if replies.position != len(work.attempts):
        raise ValueError("Recorded attempts remain after the installed path terminated")
    return Reconstruction(
        arm=work.arm,
        exchanges=tuple(a.exchange() for a in work.attempts),
        complete=outcome.complete,
        terminal=outcome.blind,
    )
