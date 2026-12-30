"""Local observation for explicitly selected document intake scenarios."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.support.document_observer import DocumentObserver, discovery_jobs

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def no_document_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Reject any discovery queue or provider attempt, including deferred work."""
    observer = DocumentObserver(root=tmp_path)
    observer.install(patch=monkeypatch)
    before = discovery_jobs(root=tmp_path)
    yield
    assert discovery_jobs(root=tmp_path) == before
    assert not observer.calls
