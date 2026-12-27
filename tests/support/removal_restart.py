"""Check removal from a new installed SDK process without a live gateway."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from pydantic import TypeAdapter

import domain_kernel as dk

_CHECK = TypeAdapter(tuple[str, str, str, str, dk.RemovalResult])


async def verify_in_fresh_process(
    *, config: dk.ClientConfiguration, project: dk.Project, actor: str, receipt: dk.RemovalResult
) -> None:
    """Pass only test configuration, opaque identities and an expected receipt over stdin."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        __file__,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    packet = _CHECK.dump_json(
        (str(config.base_dir), config.model_dump_json(), project.name, actor, receipt)
    )
    try:
        async with asyncio.timeout(30):
            output, _ = await process.communicate(input=packet)
    finally:
        if process.returncode is None:
            process.kill()
            _ = await process.wait()
    assert process.returncode == 0
    assert output == b"verified\n"


async def _reopen() -> None:
    """Read the actual availability records without sharing in-memory state."""
    root, settings, name, actor, receipt = _CHECK.validate_json(
        sys.stdin.buffer.read(), strict=True
    )
    config = dk.ClientConfiguration.model_validate_json(settings)
    journal = dk.LocalReplayGateway(
        path=Path(root) / "private" / "responses.sqlite3", profile="freight", retain_responses=True
    )
    project = await dk.Client(
        actor=actor,
        config=config.model_copy(update={"model_gateway": journal}),
    ).get_project(name=name)
    assert await project.verify_data_removal(removal_id=receipt.id) == receipt
    for target in receipt.unavailable:
        if target.category is dk.DataCategory.MODEL_RESPONSE:
            try:
                _ = await project.replay_response(payload=target)
            except dk.ReplayUnavailableError:
                continue
            raise AssertionError("Reopened journal served a removed reply")
        revision = await project.get_source_revision(
            source_id=target.source_id, revision_id=target.revision_id
        )
        current = await project.inspect_retained_data(source_revision=revision)
        assert all(item.reference != target for item in current.items)
    _ = sys.stdout.write("verified\n")


if __name__ == "__main__":
    asyncio.run(_reopen())
