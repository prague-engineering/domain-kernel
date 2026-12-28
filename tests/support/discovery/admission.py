"""Inspect SQLite admission checkpoints and confirm stops across a lease takeover."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel._database import SQLiteSettings, SQLiteUnitOfWorkFactory
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.discovery.application.state.worker import _Worker
from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.idempotency.lease import Lease
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame


def snapshot_rows(path: Path) -> tuple[str, ...]:
    with closing(sqlite3.connect(database=path)) as conn:
        return tuple(conn.iterdump())


def stored_run(path: Path, run: dk.DiscoveryResult) -> DiscoveryRun:
    with closing(sqlite3.connect(database=path)) as conn:
        rows: list[tuple[bytes]] = conn.execute(
            "SELECT content FROM dk_discovery_run WHERE id=?", (run.id.value,)
        ).fetchall()
    ((content,),) = rows
    return RecordCodec.decode(content=content, expected=DiscoveryRun)


async def confirm_after_takeover(
    *, path: Path, withdrawal: DiscoveryRun, frame: AdmissionFrame
) -> _Worker:
    resources = SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
    invocation = Invocation.resolve(
        project_id=withdrawal.snapshot.scope.project_id,
        model_id=withdrawal.snapshot.scope.model_id,
        operation="advance_discovery",
        key=withdrawal.snapshot.id.value,
        actor=withdrawal.actor,
        intent=withdrawal.snapshot.id.value,
    )
    async with resources() as tx, tx.begin():
        stale = await tx.operations.claim(invocation=invocation, owner="first")
        assert isinstance(stale, Lease)
        await tx.operations.release(invocation=invocation, lease=stale)
        lease = await tx.operations.claim(invocation=invocation, owner="second")
        assert isinstance(lease, Lease)
    with pytest.raises(dk.StaleStateError):
        async with resources() as tx, tx.begin():
            _ = await ExecutionAuthority.confirm(
                transaction=tx,
                frame=frame,
                owner=_Worker(invocation=invocation, lease=stale, run=withdrawal, progress=None),
            )
    assert stored_run(path, withdrawal.snapshot) == withdrawal
    current = _Worker(invocation=invocation, lease=lease, run=withdrawal, progress=None)
    async with resources() as tx, tx.begin():
        _ = await ExecutionAuthority.confirm(transaction=tx, frame=frame, owner=current)
    return current
