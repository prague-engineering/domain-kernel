"""Fresh process entry point for synthetic completed cases only."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import override
from unittest.mock import patch

from pydantic import BaseModel

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.openai_decisions import OpenAIDecisions
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from examples.recover_discovery import OfflineRecovery


def _journals(directory: Path) -> bool:
    return any(directory.glob("*.sqlite3*"))


class Replay(BaseModel):
    """Keep the original strings and typed source identity for synthetic passages."""

    instructions: str
    response_schema: str
    context_json: str | None
    request_id: str
    timeout: float | None
    stage_timeout: float | None = None
    output_limit: int | None
    passages: tuple[tuple[str, str], ...]
    scope: str | None
    profile: str
    expected: dk.ModelResponse
    routes: dict[dk.DiscoveryStage, str]
    detector: tuple[str, tuple[str, ...]] | None
    decisions: bool
    batching: bool
    primary: bool
    pins: tuple[tuple[str, str, int], ...]
    aliases: tuple[tuple[str, tuple[str, ...]], ...]
    tables: tuple[bool, ...]
    tokens: int | None
    provider_limit: bool

    @classmethod
    def capture(
        cls,
        *,
        request: dk.ModelRequest,
        profile: str,
        expected: dk.ModelResponse,
        gateway: dk.LangGraphDiscoveryGateway | None = None,
    ) -> Replay:
        """Reject a fixture that cannot round-trip every request field exactly."""
        data = cls(
            instructions=request.instructions,
            response_schema=request.response_schema_json,
            context_json=request.context_json,
            request_id=request.request_id,
            timeout=request.timeout_seconds,
            stage_timeout=gateway.stage_timeout_seconds if gateway else None,
            output_limit=request.discovery_output_bytes,
            passages=tuple(
                (item.text, RecordCodec.encode(value=item.evidence[0]).decode())
                for item in request.inputs
            ),
            scope=RecordCodec.encode(value=request.scope).decode() if request.scope else None,
            profile=profile,
            expected=expected,
            routes={stage: r.profile for stage, r in gateway.stage_routes.items()}
            if gateway
            else {},
            detector=(gateway.mention_detector.profile, tuple(gateway.mention_detector.labels))
            if gateway and gateway.mention_detector
            else None,
            decisions=gateway.decisions_active if gateway else False,
            batching=gateway.proposal_batching if gateway else False,
            primary=gateway is None or gateway.gateway is not None,
            pins=request.approved_concept_pins,
            aliases=request.approved_concept_aliases,
            tables=tuple(item.is_table for item in request.inputs),
            tokens=request.max_output_tokens,
            provider_limit=request.use_provider_output_limit,
        )
        assert cls.model_validate_json(data.model_dump_json()).request() == request
        return data

    def request(self) -> dk.ModelRequest:
        """Restore the exact request for this fixture."""
        return dk.ModelRequest(
            instructions=self.instructions,
            context_json=self.context_json,
            request_id=self.request_id,
            timeout_seconds=self.timeout,
            response_schema_json=self.response_schema,
            discovery_output_bytes=self.output_limit,
            approved_concept_aliases=self.aliases,
            approved_concept_pins=self.pins,
            max_output_tokens=self.tokens,
            use_provider_output_limit=self.provider_limit,
            scope=RecordCodec.decode(content=self.scope.encode(), expected=dk.ModelScope)
            if self.scope
            else None,
            inputs=tuple(
                dk.InferenceInput(
                    text=text,
                    is_table=table,
                    evidence=(RecordCodec.decode(content=source.encode(), expected=dk.Evidence),),
                )
                for (text, source), table in zip(self.passages, self.tables, strict=True)
            ),
        )

    async def verify(self, *, directory: Path, connected: bool) -> None:
        """Exercise offline D2 or a separate ordinary fail-on-send reopening."""
        attempts: list[str] = []

        class Recorder(dk.ModelGateway):
            @override
            async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
                attempts.append(request.request_id)
                raise AssertionError("Unexpected fresh inference")

        def forbidden(*_args: object, **_kwargs: object) -> None:
            attempts.append("provider or predictor")
            raise AssertionError("Unexpected provider or predictor entry")

        provider = (
            dk.LiteLLMGateway(api_key="fixture-key", reasoning_effort="xhigh")
            if self.decisions
            else dk.HostManagedGateway(integration_id="no-send", gateway=Recorder())
        )
        original = dk.LangGraphDiscoveryGateway(
            directory=directory.parent / "original",
            profile=self.profile,
            gateway=provider if self.primary else None,
            stage_routes={
                s: dk.DiscoveryStageRoute(
                    profile=p,
                    gateway=dk.HostManagedGateway(integration_id="no-send", gateway=Recorder()),
                )
                for s, p in self.routes.items()
            },
            proposal_batching=self.batching,
            stage_timeout_seconds=self.stage_timeout,
            mention_detector=dk.NamedEntityHints(
                predict=forbidden, profile=self.detector[0], labels=self.detector[1]
            )
            if self.detector
            else None,
            evidence_bound=None if self.batching else False,
            verification="aggregate",
            retain_responses=True,
        )
        request = self.request()
        assert original.decisions_active is self.decisions
        with (
            patch.object(dk.LiteLLMGateway, "generate", forbidden),
            patch.object(OpenAIDecisions, "post", forbidden),
            patch.object(dk.NamedEntityHints, "__call__", forbidden),
            patch("examples.recover_discovery._blocked_prediction", forbidden),
        ):
            if connected:
                result = await replace(original, directory=directory).generate(request=request)
            else:
                result = await OfflineRecovery.recover(
                    gateway=original, directory=directory, request=request
                )
        assert result == self.expected
        assert result.output_json
        if all(self.tables) and '"citations"' not in result.output_json:
            assert json.loads(result.output_json) == {"concepts": [], "relationships": []}
        else:
            assert self.decisions or '"citations": [1]' in result.output_json
        _ = sys.stdout.write(json.dumps(attempts))
        assert not attempts
        assert not await asyncio.to_thread(_journals, directory)


if __name__ == "__main__":
    case = Replay.model_validate_json(sys.stdin.buffer.read())
    asyncio.run(case.verify(directory=Path.cwd(), connected=sys.argv[1] == "connected"))
