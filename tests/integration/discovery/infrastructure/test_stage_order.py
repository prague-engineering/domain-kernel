"""Observe actual handler calls separately from provider entries and checkpoint saves."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.checkpoint.stage_checkpoints import StageCheckpoints
from tests.support.discovery.delivery import POLICY, Script
from tests.support.discovery.handlers import traced_handlers
from tests.support.discovery.make_request import make_request
from tests.support.discovery.offline import copy_checkpoints, observe
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from domain_kernel.discovery.infrastructure.checkpoint.checkpoint import Checkpoint
    from tests.support.discovery.observations import Observations

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_ORDINARY = ("extract", "coverage", "verify", "repair", "reconcile", "edges")


@pytest.fixture
def handlers() -> Iterator[list[str]]:
    with traced_handlers() as trace:
        yield trace


class _Empty(dk.ModelGateway):
    def __init__(self) -> None:
        self.attempts: list[str] = []

    @override
    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        assert request.provider_stage in {"extract", "coverage", "focused_omissions"}
        self.attempts.append(request.provider_stage)
        return dk.ModelResponse(output_json='{"claims":[]}', model_id="test/empty")


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("ordinary", _ORDINARY),
        ("targeted", ("extract", "verify", "repair", "targeted-coverage", "reconcile", "edges")),
        ("both", (*_ORDINARY, "held-endpoints", "focused-omissions")),
        ("held", (*_ORDINARY, "held-endpoints")),
        ("focused", (*_ORDINARY, "focused-omissions")),
        (
            "continuation",
            ("coverage-continuation", "verify", "repair", "reconcile", "edges", "held-endpoints"),
        ),
    ],
    ids=("ordinary", "targeted", "both", "held", "focused", "continuation"),
)
async def test_handlers(
    tmp_path: Path,
    record_observation: Observations,
    handlers: list[str],
    mode: str,
    expected: tuple[str, ...],
) -> None:
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm=mode)
    ordinary = Script() if mode == "ordinary" else _Empty()
    if mode == "continuation":
        request = replace(request, discovery_continuation=((1, 0, len(POLICY)),))
    config = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path,
        profile=mode,
        gateway=fixture_gateway(ordinary),
        evidence_bound=False if mode == "ordinary" else None,
        targeted_recovery=mode == "targeted",
        proposal_batching=mode in {"both", "held", "focused", "continuation"},
        resumable_omissions=mode == "continuation",
        held_endpoint_repair=mode in {"both", "held", "continuation"},
        focused_omission_recovery=mode in {"both", "focused", "continuation"},
    )
    _ = await config.generate(request=request)
    record_observation.measure("execution", handlers=handlers, attempts=ordinary.attempts)
    assert handlers == list(expected)
    if mode == "ordinary":
        assert ordinary.attempts == ["extract", "coverage", "verify"]


class _InterruptedError(Exception):
    pass


async def test_coverage_resume(
    tmp_path: Path,
    record_observation: Observations,
    monkeypatch: pytest.MonkeyPatch,
    handlers: list[str],
) -> None:
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm="resume")
    provider = Script()
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "active",
        profile="policy",
        gateway=fixture_gateway(provider),
        evidence_bound=False,
    )
    save = StageCheckpoints.save

    def interrupt(self: StageCheckpoints, *, checkpoint: Checkpoint) -> None:
        save(self, checkpoint=checkpoint)
        if checkpoint.stage == "coverage":
            assert self.load() == checkpoint
            raise _InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(StageCheckpoints, "save", interrupt)
        with pytest.raises(_InterruptedError):
            _ = await gateway.generate(request=request)
    assert handlers == ["extract", "coverage"]
    offline = copy_checkpoints(original=gateway.directory, directory=tmp_path / "offline")
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=offline,
        request=request,
        expected=("fresh inference", "ordinary resumption"),
    )
    assert provider.attempts == ["extract", "coverage"]
    resume = copy_checkpoints(original=gateway.directory, directory=tmp_path / "resume")
    reader = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-E", "-s", "-m", "tests.support.discovery.resume", str(resume)],
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    resumed = TypeAdapter(dict[str, list[str]]).validate_json(reader.stdout)
    record_observation.measure(
        "interruption",
        command=["python", "-E", "-s", "-m", "tests.support.discovery.resume", "<copy>"],
        handlers=handlers,
        attempts=provider.attempts,
        resumed=resumed,
    )
    assert resumed == {
        "handlers": ["verify", "repair", "reconcile", "edges"],
        "attempts": ["verify"],
    }


async def test_late_offline_miss_cannot_publish_partial_work(
    tmp_path: Path, record_observation: Observations, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = make_request(name="delivery", text=POLICY, scope="Delivery operations", arm="late")
    gateway = dk.LangGraphDiscoveryGateway(
        retain_responses=True,
        directory=tmp_path / "active",
        profile="policy",
        gateway=fixture_gateway(_Empty()),
        proposal_batching=True,
        focused_omission_recovery=True,
    )
    save = StageCheckpoints.save

    def interrupt(self: StageCheckpoints, *, checkpoint: Checkpoint) -> None:
        save(self, checkpoint=checkpoint)
        if checkpoint.stage == "verify":
            raise _InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(StageCheckpoints, "save", interrupt)
        with pytest.raises(_InterruptedError):
            _ = await gateway.generate(request=request)
    offline = copy_checkpoints(original=gateway.directory, directory=tmp_path / "offline")
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=offline,
        request=request,
        expected=("fresh inference", "ordinary resumption"),
    )
