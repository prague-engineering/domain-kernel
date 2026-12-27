"""A pre-cut checkpoint cannot prove the identity of any current request."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from domain_kernel import LangGraphDiscoveryGateway
from tests.support.discovery.lookup import lookup_fixture, lookup_request
from tests.support.discovery.offline import NO_MATCH, observe, snapshot

if TYPE_CHECKING:
    from pathlib import Path

    from tests.support.discovery.observations import Observations


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("limit", [None, 131072], ids=["unset", "sdk-default"])
async def test_pre_cut_checkpoint_is_never_reused(
    tmp_path: Path, limit: int | None, record_observation: Observations
) -> None:
    source = tmp_path / "source"
    fixture = lookup_fixture()
    objects = source / "checkpoints" / "objects"
    objects.mkdir(parents=True)
    _ = (objects / fixture.checkpoint_digest).write_bytes(fixture.checkpoint_json.encode())
    _ = (objects.parent / fixture.checkpoint_key).write_bytes(fixture.checkpoint_digest.encode())
    gateway = LangGraphDiscoveryGateway(
        retain_responses=True,
        evidence_bound=False,
        verification="aggregate",
        profile="discovery-standards-v1",
        directory=tmp_path / "unused",
        gateway=None,
    )
    before = snapshot(source)
    await observe(
        record=record_observation,
        gateway=gateway,
        directory=source,
        request=replace(lookup_request(), discovery_output_bytes=limit),
        expected=NO_MATCH,
    )
    assert snapshot(source) == before
    assert lookup_fixture() == fixture
