"""Observe real discovery entry, queue persistence, dispatch claims and local provider calls."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from functools import wraps
from typing import TYPE_CHECKING

from domain_kernel import Model, Project
from domain_kernel.discovery.infrastructure.host_managed_gateway import HostManagedGateway
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from domain_kernel.shared.infrastructure.persistence.repositories import (
    sqlalchemy_idempotency_repository as requests,
)
from tests.support.discovery.v23_gateway import V23Gateway

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import pytest


def discovery_jobs(*, root: Path) -> tuple[int, int]:
    """Count registered discovery runs and reserved provider work directly in SQLite."""
    jobs = dispatch = 0
    for path in root.rglob(".domain-kernel/state.sqlite3"):
        with closing(sqlite3.connect(database=f"{path.as_uri()}?mode=ro", uri=True)) as db:
            rows: list[tuple[int, int]] = db.execute(
                """SELECT
                (SELECT count(*) FROM dk_discovery_run),
                (SELECT count(*) FROM dk_operation WHERE operation='pending_model_dispatch')"""
            ).fetchall()
            (row,) = rows
            jobs += row[0]
            dispatch += row[1]
    return jobs, dispatch


@dataclass(kw_only=True)
class DocumentObserver:
    """Compare every public document call with its own pre-call snapshot."""

    root: Path
    calls: list[str] = field(default_factory=list)
    observed: int = 0

    def _record[**P, T](
        self, *, call: Callable[P, Awaitable[T]], label: str
    ) -> Callable[P, Awaitable[T]]:
        @wraps(call)
        async def counted(*args: P.args, **kwargs: P.kwargs) -> T:
            self.calls.append(label)
            return await call(*args, **kwargs)

        return counted

    def _check[**P, T](self, *, call: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
        @wraps(call)
        async def observed(*args: P.args, **kwargs: P.kwargs) -> T:
            before = discovery_jobs(root=self.root)
            entries = tuple(self.calls)
            try:
                return await call(*args, **kwargs)
            finally:
                # A deferred callback and the task it schedules each get a turn.
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert discovery_jobs(root=self.root) == before
                assert tuple(self.calls) == entries
                self.observed += 1

        return observed

    def install(self, *, patch: pytest.MonkeyPatch) -> None:
        """Observe the durable task queue and attempted dispatch even on failed work."""
        patch.setattr(Model, "discover", self._record(call=Model.discover, label="discovery"))
        patch.setattr(
            runs.SqlAlchemyDiscoveryRuns,
            "add",
            self._record(call=runs.SqlAlchemyDiscoveryRuns.add, label="submission"),
        )
        patch.setattr(
            requests.SqlAlchemyIdempotencyRepository,
            "reserve_dispatch",
            self._record(
                call=requests.SqlAlchemyIdempotencyRepository.reserve_dispatch, label="reservation"
            ),
        )
        patch.setattr(
            HostManagedGateway,
            "generate",
            self._record(call=HostManagedGateway.generate, label="gateway"),
        )
        patch.setattr(
            V23Gateway, "generate", self._record(call=V23Gateway.generate, label="provider")
        )
        patch.setattr(Project, "ingest_document", self._check(call=Project.ingest_document))
        patch.setattr(
            Project, "ingest_document_revision", self._check(call=Project.ingest_document_revision)
        )
        patch.setattr(Project, "ingest_documents", self._check(call=Project.ingest_documents))
