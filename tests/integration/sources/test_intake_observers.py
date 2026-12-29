"""Calibrate all independent intake observers with one purely local discovery run."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.document_observer import DocumentObserver, discovery_jobs

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_discovery_observers_detect_permitted_local_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    observer = DocumentObserver(root=tmp_path)
    observer.install(patch=monkeypatch)
    assert discovery_jobs(root=tmp_path) == (0, 0)
    _ = await model.discover(sources=[source], idempotency_key="calibrate")
    assert observer.calls[:2] == ["discovery", "submission"]
    assert gateway.requests
    for category in ("reservation", "gateway", "provider"):
        assert observer.calls.count(category) == len(gateway.requests)
    assert discovery_jobs(root=tmp_path) == (1, 0)
