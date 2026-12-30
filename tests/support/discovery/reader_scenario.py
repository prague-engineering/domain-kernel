"""Control the independent reader's own actions without examining its transport."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from tests.support.discovery.v23_gateway import V23Gateway

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission


@dataclass(kw_only=True)
class ReaderScenario:
    """Optional SDK-facilitated stages and a separately volunteered invocation total."""

    declaration: dk.ReinvocationSafety | None
    report: dk.ReportedUsage | None
    active: set[object]
    mode: str = "ordinary"
    provider: V23Gateway = field(default_factory=V23Gateway)
    entries: list[dk.StrategyInvocationId] = field(default_factory=list)
    witnesses: list[dk.IssuedWitnessId] = field(default_factory=list)

    async def enter(
        self,
        *,
        request: dk.DiscoveryInput,
        model: dk.Model,
        project: dk.Project,
    ) -> None:
        """Observe the durable owner at entry and commit an unrelated operation."""
        assert not self.active
        self.entries.append(request.manifest.invocation_id)
        current = await model.get_discovery_history(run_id=request.manifest.run_id)
        (observed,) = current.invocations
        assert observed.id == request.manifest.invocation_id
        assert observed.outcome == "entered"
        assert observed.declaration == self.declaration
        assert observed.self_report is None
        _ = await project.create_model(
            name="unrelated", kind=dk.ModelKind.PROPOSED, description="Concurrent operation."
        )
        assert not self.active
        if self.mode == "interrupted":
            raise RuntimeError("PRIVATE-SYNTHETIC-CUSTOM-FAILURE")

    async def observe_calls(
        self,
        *,
        recorder: ReaderRecorder,
        inputs: tuple[dk.InferenceInput, ...],
    ) -> None:
        """Exercise an optional SDK adapter, separate from the independent reader itself."""
        if self.mode != "observed":
            return
        for index, stage in enumerate(
            ("schema-compact-draft", "schema-compact-draft", "schema-compact-repair")
        ):
            request = dk.ModelRequest(
                request_id="observation/" + stage,
                inputs=inputs,
                provider_stage=stage,
                instructions="Read the synthetic delivery terms.",
                response_schema_json="{}",
                timeout_seconds=30.0,
                max_output_tokens=2048,
                discovery_output_bytes=65536,
                scope=recorder.writer.owner.run.snapshot.scope,
                context_json='{"review_pass":"whole-graph"}' if stage.endswith("repair") else "{}",
            )
            call = recorder.start_stage(request=request)
            adapter = recorder.access.bind(recorder=call)
            self.provider.malformed = index == 0
            response = await adapter.generate(request=request)
            await recorder.validated(valid=response.output_json.endswith("}"))

    def provide(self, batch: dk.ProposalBatch) -> dk.ProposalBatch:
        """Return the requested report under the controlled or deliberately wrong identity."""
        if self.mode == "foreign":
            batch = replace(batch, invocation_id=dk.StrategyInvocationId("another-reader"))
        return replace(batch, reported=self.report)

    async def verify_receipt(self, *, recorder: ReaderRecorder, sealed: ProposalSubmission) -> None:
        """Repeat the verified return, then change its report and its parent separately."""
        state = recorder.writer.owner.run
        await recorder.returned(submission=sealed)
        for substituted in (
            replace(sealed.batch, reported=dk.ReportedUsage(requests=179)),
            replace(sealed.batch, invocation_id=dk.StrategyInvocationId("another-reader")),
        ):
            with pytest.raises(dk.IdempotencyConflictError):
                await recorder.returned(submission=replace(sealed, batch=substituted))
        assert recorder.writer.owner.run == state
