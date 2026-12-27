"""Independent observations of installed D2 recovery effects."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from examples.recover_discovery import OfflineRecovery
from tests.support.discovery.delivery import Script
from tests.support.discovery.replay import Replay

_ROOT = Path(__file__).resolve().parents[3]

if TYPE_CHECKING:
    from tests.support.discovery.observations import Observations


def snapshot(directory: Path) -> dict[str, bytes | None]:
    """Capture names and exact bytes, including empty directories."""
    return {
        str(p.relative_to(directory)): p.read_bytes() if p.is_file() else None
        for p in directory.rglob("*")
    }


def copy_checkpoints(*, original: Path, directory: Path) -> Path:
    """Copy only completed state, excluding journals, audits and database sidecars."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _ = shutil.copytree(original / "checkpoints", directory / "checkpoints")
    return directory


def _journals(directory: Path) -> bool:
    return any(directory.glob("*.sqlite3*"))


async def observe(
    *,
    gateway: dk.LangGraphDiscoveryGateway,
    directory: Path,
    request: dk.ModelRequest,
    record: Observations,
    expected: dk.ModelResponse | tuple[str, str],
) -> None:
    """Inspect the installed receiver and compare the copy before and after each attempt."""
    before = snapshot(directory / "checkpoints")
    primary = gateway.gateway
    if isinstance(primary, dk.HostManagedGateway):
        primary = primary.gateway
    sent = len(primary.attempts) if isinstance(primary, Script) else 0
    diagnostic = ""
    seen: list[dk.LangGraphDiscoveryGateway] = []
    generate = dk.LangGraphDiscoveryGateway.generate

    async def entry(
        self: dk.LangGraphDiscoveryGateway, *, request: dk.ModelRequest
    ) -> dk.ModelResponse:
        seen.append(self)
        return await generate(self, request=request)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dk.LangGraphDiscoveryGateway, "generate", entry)
        call = OfflineRecovery.recover(gateway=gateway, directory=directory, request=request)
        if isinstance(expected, dk.ModelResponse):
            assert await call == expected
            assert not await asyncio.to_thread(_journals, directory)
        else:
            with pytest.raises(dk.InferenceError) as caught:
                _ = await call
            diagnostic = str(caught.value)
            reason, action = expected
            assert reason in str(caught.value).lower()
            assert action in str(caught.value).lower()
            assert not caught.value.retryable
    (receiver,) = seen
    assert receiver.gateway is None
    assert receiver.profile == gateway.profile
    assert {s: r.profile for s, r in receiver.stage_routes.items()} == {
        s: r.profile for s, r in gateway.stage_routes.items()
    }
    assert all(r.gateway is None for r in receiver.stage_routes.values())
    assert receiver.decisions_active is gateway.decisions_active
    assert receiver.decisions_enabled is gateway.decisions_active
    assert receiver.decision_provider() is None
    if detector := gateway.mention_detector:
        assert receiver.mention_detector is not None
        assert receiver.mention_detector.predict is not detector.predict
        assert receiver.mention_detector.profile == detector.profile
        assert tuple(receiver.mention_detector.labels) == tuple(detector.labels)
    sends = primary.attempts[sent:] if isinstance(primary, Script) else []
    assert not sends
    record.checkpoint(
        before=before,
        scripted_sends=sends if isinstance(primary, Script) else None,
        after=snapshot(directory / "checkpoints"),
        diagnostic=diagnostic,
        decision_mode=receiver.decisions_active,
        routes=len(receiver.stage_routes),
        journals=await asyncio.to_thread(_journals, directory),
    )


NO_MATCH = ("no saved result matches", "original request and configuration")


def fresh(*, record: Observations, folder: Path, source: Path, case: Replay, mode: str) -> None:
    directory = copy_checkpoints(original=source, directory=folder / mode)
    before = snapshot(directory / "checkpoints")
    runner = folder / f"reader-{mode}"
    (runner / "examples").mkdir(parents=True)
    _ = shutil.copyfile(
        _ROOT / "examples/recover_discovery.py", runner / "examples/recover_discovery.py"
    )
    _ = shutil.copyfile(_ROOT / "tests/support/discovery/replay.py", runner / "replay.py")
    child = subprocess.run(  # noqa: S603 - execute only the copied synthetic reader
        [sys.executable, "-E", "-s", runner / "replay.py", mode],
        cwd=directory,
        input=case.model_dump_json(),
        text=True,
        check=True,
        stdout=subprocess.PIPE,
    )
    attempts = TypeAdapter(list[str]).validate_json(child.stdout)
    assert not attempts
    record.checkpoint(
        before=before,
        after=snapshot(directory / "checkpoints"),
        mode=mode,
        attempts=attempts,
        command=["python", "-E", "-s", "replay.py", mode],
    )
    assert not list(directory.glob("*.sqlite3*"))


def restored(
    *,
    source: Path,
    request: dk.ModelRequest,
    expected: dk.ModelResponse,
    gateway: dk.LangGraphDiscoveryGateway,
    record: Observations,
) -> None:
    case = Replay.capture(
        request=request, expected=expected, profile=gateway.profile, gateway=gateway
    )
    for mode in ("offline", "connected"):
        fresh(record=record, folder=source.parent / "restored", source=source, case=case, mode=mode)
        record("restored-" + mode)
