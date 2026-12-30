"""Independently count open database transactions around discovery code."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy import event
from sqlalchemy.engine import Engine

if TYPE_CHECKING:
    from collections.abc import Generator

    import domain_kernel as dk
    from tests.support.persistence.database_backend import DatabaseBackend


@contextmanager
def observe_transactions() -> Generator[set[object]]:
    """Use actual SQLAlchemy transaction events across the whole controlled process."""
    active: set[object] = set()

    def begin(connection: object) -> None:
        active.add(connection)

    def end(connection: object) -> None:
        active.discard(connection)

    event.listen(Engine, "begin", begin)
    event.listen(Engine, "commit", end)
    event.listen(Engine, "rollback", end)
    try:
        yield active
    finally:
        event.remove(Engine, "begin", begin)
        event.remove(Engine, "commit", end)
        event.remove(Engine, "rollback", end)


async def calibrate(
    *, backend: DatabaseBackend, active: set[object], state: dk.DiscoveryResult
) -> None:
    """Hold a known real transaction so a disconnected observer cannot pass."""
    factory = backend.factory()
    assert not active
    async with factory() as tx, tx.begin(read_only=True):
        _ = await tx.discovery_runs.get(scope=state.scope, run_id=state.id)
        assert len(active) == 1
    assert not active
