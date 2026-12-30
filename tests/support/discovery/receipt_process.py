"""An isolated script for timing process death and inspecting an installed SDK."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, final
from unittest.mock import patch

from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)

if TYPE_CHECKING:
    from domain_kernel.shared.application.idempotency.invocation import Invocation

_PACKET = TypeAdapter(tuple[str, str, str, bool])


async def _pause() -> None:
    _ = sys.stdout.write("ready\n")
    _ = sys.stdout.flush()
    _ = await asyncio.Event().wait()


@final
class Provider:
    """Persist only an independent count at the controlled boundary."""

    supports_schema_discovery = True

    def __init__(self, *, phase: str, root: Path) -> None:
        """Select an independently observable interruption point."""
        self.phase = phase
        self.root = root

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        """Count each real entry, including ones interrupted before return."""
        with (self.root / "calls").open("a") as log:
            _ = log.write(f"{request.provider_stage}\n")
        if self.phase == "entry":
            await _pause()
        return dk.ModelResponse(
            output_json="BENIGN-MALFORMED"
            if self.phase == "malformed"
            else '{"receipt":"BENIGN-CAPTURE"}',
            model_id="depot",
            input_tokens=0,
        )


async def _start(*, client: dk.Client, phase: str) -> None:
    project = await client.create_project(name="depot")
    model = await project.create_model(
        name="orders",
        description="Describe signed deliveries.",
        kind=dk.ModelKind.OBSERVED,
    )
    sources: list[dk.SourceRevision] = []
    for name in ("signatory", "clerk"):
        saved = await project.ingest_source(
            name=name,
            source=dk.Statement(
                text=f"The {name} signs. BENIGN-SOURCE",
                speaker=dk.Person(id=dk.PersonId(value=name), name="Ari", role="Manager"),
                context="Goods receipt",
                form=dk.StatementForm.QUOTATION,
                intent=dk.StatementIntent.ASSERTION,
            ),
        )
        sources.append(saved.revision)

    reserve = WorkspaceInferenceAccess.reserve
    resolve = WorkspaceInferenceAccess.resolve
    generate = dk.LocalReplayGateway.generate

    async def before(
        self: WorkspaceInferenceAccess,
        *,
        request: dk.ModelRequest,
        key: str,
        content: bytes | None = None,
        client_request_id: str | None = None,
    ) -> Invocation:
        if phase == "before":
            await _pause()
        pending = await reserve(
            self, request=request, key=key, content=content, client_request_id=client_request_id
        )

        if phase == "reserved":
            await _pause()
        return pending

    async def settle(self: WorkspaceInferenceAccess, *, attempt: Invocation) -> None:
        if phase == "measured":
            await _pause()
        await resolve(self, attempt=attempt)
        if phase == "settled":
            await _pause()

    async def after(self: dk.LocalReplayGateway, *, request: dk.ModelRequest) -> dk.ModelResponse:
        reply = await generate(self, request=request)
        if phase in {"capture", "malformed"}:
            await _pause()
        return reply

    with (
        patch.object(WorkspaceInferenceAccess, "reserve", before),
        patch.object(WorkspaceInferenceAccess, "resolve", settle),
        patch.object(dk.LocalReplayGateway, "generate", after),
    ):
        result = await model.discover(sources=sources, idempotency_key="delivery")
    message = f"Expected an interruption barrier, got {result.status}"
    raise AssertionError(message)


def client_for(*, root: Path, serialized: str, phase: str, retain: bool) -> dk.Client:
    """Open the same pinned delivery profile inside or outside the worker."""
    settings = dk.ClientConfiguration.model_validate_json(serialized)
    gateway = dk.LocalReplayGateway(
        path=root / "private" / "journal.sqlite3",
        profile="depot",
        retain_responses=retain,
        gateway=dk.HostManagedGateway(
            integration_id="depot", gateway=Provider(phase=phase, root=root)
        ),
    )
    return dk.Client(
        actor="clerk",
        config=settings.model_copy(
            update={
                "base_dir": root,
                "model_gateway": gateway,
                "retention": dk.DataRetentionPolicy(model_requests=retain, model_responses=retain),
            }
        ),
    )


async def _main() -> None:
    directory, serialized, phase, retain = _PACKET.validate_json(
        sys.stdin.buffer.readline(), strict=True
    )
    root = Path(directory)
    client = client_for(root=root, serialized=serialized, phase=phase, retain=retain)
    if phase == "inspect":
        project = await client.get_project(name="depot")
        model = await project.get_model(name="orders")
        (run,) = (await model.list_discovery_runs()).items
        history = await model.get_discovery_history(run_id=run.id)
        assert history == await model.get_discovery_history(run_id=run.id)
        _ = sys.stdout.write(json.dumps(asdict(history), default=str, sort_keys=True))
    else:
        await _start(client=client, phase=phase)


if __name__ == "__main__":
    asyncio.run(_main())
