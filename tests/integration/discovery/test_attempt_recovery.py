"""Interrupt actual discovery transactions and observe the committed facts independently."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import domain_kernel as dk
from domain_kernel._database import PostgreSQLUnitOfWorkFactory, SQLiteUnitOfWorkFactory
from domain_kernel._history_access import WorkspaceHistoryAccess
from domain_kernel.discovery.application.services import request_recorder
from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches
from domain_kernel.shared.infrastructure.persistence.repositories import (
    sqlalchemy_idempotency_repository as idempotency,
)
from tests.support.discovery import receipt_process
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.transaction_observation import calibrate, observe_transactions
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("captured", [False, True])
@pytest.mark.parametrize("committed", [False, True])
async def test_unconfirmed_marker_stops_before_transport(
    database_backend: DatabaseBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    committed: bool,
    captured: bool,
) -> None:
    provider = V23Gateway()
    journal = tmp_path / "captured" / "journal.sqlite3"
    gateway = (
        dk.LocalReplayGateway(
            path=journal, profile="delivery", gateway=provider, retain_responses=True
        )
        if captured
        else provider
    )
    config = database_backend.config.model_copy(
        update={
            "retention": dk.DataRetentionPolicy(model_requests=captured, model_responses=captured)
        }
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    with _interrupt_marker(monkeypatch=monkeypatch, ordinal=1, committed=committed) as markers:
        result = await model.discover(sources=[source], idempotency_key="depot")
    assert result.status is dk.RunStatus.FAILED
    assert "reservation was not confirmed" in result.failures[0].issue.message
    assert not provider.requests
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    (request,) = invocation.requests
    (step,) = (item for item in history.outstanding_steps if item.operation == "request")
    assert step.request_id == request.id
    assert len(request.attempts) == int(committed)
    (marker,) = markers
    _check_reservation(step=step, request=request, committed=committed, marker=marker)
    repeated = await model.discover(sources=[source], idempotency_key="depot")
    assert repeated == result
    assert not provider.requests
    assert await model.get_discovery_history(run_id=result.id) == history
    if captured:
        _check_private_journal(journal=journal, committed=committed)
        if committed:
            assert step.replay == dk.ReplayAvailability(request="available", response="omitted")
        else:
            recovered = await model.resume_discovery(run_id=result.id)
            assert recovered.status is dk.RunStatus.NEEDS_REVIEW
            assert [r.provider_stage for r in provider.requests] == [
                "schema-compact-draft",
                "schema-compact-repair",
            ]


async def _reopen_history(
    *, database_backend: DatabaseBackend, run_id: dk.DiscoveryRunId
) -> dk.DiscoveryHistory:
    """Open an independent client without access to the original gateway."""
    client = dk.Client(actor="editor", config=database_backend.config)
    project = await client.get_project(name="recruitment")
    model = await project.get_model(name="locators")
    return await model.get_discovery_history(run_id=run_id)


@pytest.mark.parametrize("fault", ["rollback", "lost-reply", "wrong-marker"])
async def test_settlement_and_marker_always_commit_together(
    database_backend: DatabaseBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """Interrupt the actual SQL deletion or its commit after one measured response."""
    provider = V23Gateway()
    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=provider, config=database_backend.config
    )
    repository = idempotency.SqlAlchemyIdempotencyRepository
    resolve = repository.resolve_dispatch
    commit = AsyncSession.commit
    deleted = False
    markers: list[str] = []

    async def remove(
        self: idempotency.SqlAlchemyIdempotencyRepository, *, attempt: Invocation
    ) -> None:
        nonlocal deleted
        markers.append(attempt.idempotency_key)
        if fault == "wrong-marker":
            different = replace(attempt.request_hash, value="sha256:" + "0" * 64)
            attempt = replace(attempt, request_hash=different)
        await resolve(self, attempt=attempt)
        deleted = True

    async def interrupt(self: AsyncSession) -> None:
        nonlocal deleted
        if not deleted:
            await commit(self)
            return
        deleted = False
        if fault == "lost-reply":
            await commit(self)
        raise OSError("Unconfirmed synthetic settlement")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "resolve_dispatch", remove)
        patch.setattr(AsyncSession, "commit", interrupt)
        result = await model.discover(sources=[source], idempotency_key="depot")
    assert result.status == dk.RunStatus.FAILED

    history = await _reopen_history(database_backend=database_backend, run_id=result.id)
    assert history == await _reopen_history(database_backend=database_backend, run_id=result.id)
    (request,) = history.invocations[0].requests
    (attempt,) = request.attempts
    (step,) = (s for s in history.outstanding_steps if s.request_id == request.id)
    assert markers == [request.id]
    assert attempt.response_bytes
    assert attempt.ended_at is not None
    assert attempt.outcome == "received"
    assert step.last_attempt_id == attempt.id
    committed = fault == "lost-reply"
    assert attempt.uncertain != committed
    assert step.dispatch == ("observed" if committed else "possible")
    resources = database_backend.factory()
    async with resources() as tx, tx.begin(read_only=True):
        assert isinstance(tx.operations, PendingDispatches)
        pending = await tx.operations.pending_attempts(
            scope=result.scope, keys=frozenset({request.id})
        )
    assert pending == ({} if committed else {request.id: attempt.id})
    assert await model.discover(sources=[source], idempotency_key="depot") == result
    assert len(provider.requests) == 1


def _check_reservation(
    *, step: dk.DiscoveryStep, request: dk.LogicalRequest, committed: bool, marker: str
) -> None:
    assert marker not in repr(request)
    if committed:
        (possible,) = request.attempts
        preimage = json.dumps(["dispatch-attempt-v1", request.id, marker], separators=(",", ":"))
        assert possible.id == "sha256:" + hashlib.sha256(preimage.encode()).hexdigest()
        assert step.dispatch == "possible"
        assert possible.outcome == "possible"
        assert possible.ended_at is None
        assert possible.uncertain
        assert possible.report == dk.ProviderReport()
        assert step.last_attempt_id == possible.id
    else:
        assert step.dispatch == "unreserved"
        assert step.last_attempt_id is None


def _check_private_journal(*, journal: Path, committed: bool) -> None:
    with closing(sqlite3.connect(database=journal)) as db:
        assert db.execute("SELECT COUNT(*) FROM responses").fetchone() == (int(committed),)
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='captures'").fetchone():
            assert db.execute("SELECT COUNT(*) FROM captures").fetchone() == (int(committed),)
            assert db.execute("SELECT COUNT(*) FROM citations").fetchone() == (int(committed),)


@contextmanager
def _interrupt_marker(
    *, monkeypatch: pytest.MonkeyPatch, ordinal: int, committed: bool
) -> Generator[list[str]]:
    """Stop only the selected dispatch reservation, before or after actual commit."""
    pending = False
    markers: list[str] = []
    interrupted = False
    original = idempotency.SqlAlchemyIdempotencyRepository.reserve_dispatch
    commit = AsyncSession.commit

    async def reserve(
        self: idempotency.SqlAlchemyIdempotencyRepository, *, attempt: Invocation
    ) -> bool:
        nonlocal pending
        pending = await original(self, attempt=attempt)
        markers.append(attempt.request_hash.value)
        return pending

    async def lose_confirmation(self: AsyncSession) -> None:
        nonlocal interrupted, pending
        if not pending or len(markers) != ordinal or interrupted:
            await commit(self)
            return
        interrupted, pending = True, False
        if committed:
            await commit(self)
        raise OSError("Unconfirmed synthetic marker")

    with monkeypatch.context() as patch:
        patch.setattr(idempotency.SqlAlchemyIdempotencyRepository, "reserve_dispatch", reserve)
        patch.setattr(AsyncSession, "commit", lose_confirmation)
        yield markers
    assert interrupted


@pytest.mark.parametrize("committed", [False, True])
async def test_declined_dispatch_releases_each_journal_before_an_unconfirmed_retry(
    database_backend: DatabaseBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    committed: bool,
) -> None:
    provider = V23Gateway()
    observed: list[str] = []

    class FirstRefused:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            observed.append(request.request_id)
            if len(observed) == 1:
                raise dk.DispatchDeniedError(message="Not sent", retryable=True)
            return await provider.generate(request=request)

    outer = tmp_path / "outer" / "journal.sqlite3"
    inner = tmp_path / "inner" / "journal.sqlite3"
    gateway = dk.LocalReplayGateway(
        path=outer,
        profile="outer",
        gateway=dk.LocalReplayGateway(
            path=inner,
            profile="inner",
            gateway=FirstRefused(),
            max_attempts=2,
            retain_responses=True,
        ),
        retain_responses=True,
    )
    config = database_backend.config.model_copy(
        update={
            "retention": dk.DataRetentionPolicy(model_requests=True, model_responses=True),
            "model_gateway": fixture_gateway(gateway),
        }
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    with _interrupt_marker(monkeypatch=monkeypatch, ordinal=2, committed=committed) as markers:
        result = await model.discover(sources=[source], idempotency_key="depot")
    assert result.status is dk.RunStatus.FAILED
    assert len(observed) == 1
    assert not provider.requests
    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    history = await reopened.get_discovery_history(run_id=result.id)
    (request,) = history.invocations[0].requests
    assert request.complete_history
    assert len(request.attempts) == 1 + int(committed)
    denied = request.attempts[0]
    assert denied.outcome == "denied"
    assert not denied.uncertain
    assert denied.replay.response == "omitted"
    for path in (outer, inner):
        _check_private_journal(journal=path, committed=committed)
    assert await reopened.discover(sources=[source], idempotency_key="depot") == result
    assert await reopened.get_discovery_history(run_id=result.id) == history
    assert len(observed) == 1
    resumed = await reopened.resume_discovery(run_id=result.id)
    if committed:
        (step,) = (item for item in history.outstanding_steps if item.operation == "request")
        possible = request.attempts[1]
        assert possible.outcome == step.dispatch == "possible"
        assert possible.uncertain
        assert possible.predecessor_id == denied.id
        assert possible.replay == dk.ReplayAvailability(request="available", response="omitted")
        assert resumed.status is dk.RunStatus.FAILED
        assert len(observed) == 1
        assert not provider.requests
    else:
        assert denied.replay.request == "removed"
        assert resumed.status is dk.RunStatus.NEEDS_REVIEW
        draft, review = provider.requests
        assert observed == [draft.request_id, draft.request_id, review.request_id]
        recovered = await reopened.get_discovery_history(run_id=result.id)
        prior, sent = recovered.invocations[0].requests[0].attempts
        assert replace(prior, replay=denied.replay) == denied
        assert sent.predecessor_id == denied.id
        assert sent.replay.available
    first, second = markers
    assert first != second


class _Barrier:
    """Stop one authorized delivery and allow the contender to observe the checkpoint."""

    supports_schema_discovery: bool = True

    def __init__(self) -> None:
        self.accepted: asyncio.Event = asyncio.Event()
        self.release: asyncio.Event = asyncio.Event()
        self.provider: V23Gateway = V23Gateway()

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        self.accepted.set()
        _ = await self.release.wait()
        return await self.provider.generate(request=request)


async def test_competing_clients_and_lost_start_reply(
    database_backend: DatabaseBackend,
    tmp_path: Path,
) -> None:
    gateway = _Barrier()
    model, source = await create_discovery_workspace(
        path=tmp_path,
        gateway=gateway,
        config=database_backend.config,
    )
    config = database_backend.config.model_copy(update={"model_gateway": fixture_gateway(gateway)})
    client = dk.Client(actor="editor", config=config)
    project = await client.get_project(name="recruitment")
    contender = await project.get_model(name="locators")
    with observe_transactions() as active:
        await _contend(
            model=model,
            source=source,
            observer=(contender, project),
            gateway=gateway,
            active=active,
        )
        (run,) = (await model.list_discovery_runs()).items
        await calibrate(backend=database_backend, active=active, state=run)


async def _contend(
    *,
    model: dk.Model,
    source: dk.SourceRevision,
    observer: tuple[dk.Model, dk.Project],
    gateway: _Barrier,
    active: set[object],
) -> None:
    contender, project = observer
    winner = asyncio.create_task(model.discover(sources=[source], idempotency_key="shared"))
    try:
        async with asyncio.timeout(30):
            _ = await gateway.accepted.wait()
            assert not active
            pending = await contender.discover(sources=[source], idempotency_key="shared")
            history = await contender.get_discovery_history(run_id=pending.id)
            assert history.invocations[0].requests[0].attempts[0].outcome == "possible"
            assert len((await contender.list_discovery_runs()).items) == 1
            _ = await project.create_model(
                name="unrelated", kind=dk.ModelKind.PROPOSED, description="Can commit."
            )
    finally:
        gateway.release.set()
        result = await winner
    assert result.id == pending.id
    assert result.status == dk.RunStatus.NEEDS_REVIEW
    count = len(gateway.provider.requests)
    assert count > 0
    assert await contender.discover(sources=[source], idempotency_key="shared") == result
    assert len(gateway.provider.requests) == count
    after = await contender.get_discovery_history(run_id=result.id)
    assert after.intent == history.intent
    assert len(after.invocations) == 1
    assert history.invocations[0].id == after.invocations[0].id
    assert all(len(req.attempts) == 1 for req in after.invocations[0].requests)
    assert not after.outstanding_steps


@pytest.mark.parametrize("cancel", [True, False])
async def test_interruption_after_entry(
    database_backend: DatabaseBackend, tmp_path: Path, *, cancel: bool
) -> None:
    gateway = _Barrier()
    config = database_backend.config.model_copy(
        update={
            "inference": dk.InferencePolicy(
                call_timeout_seconds=2.0 if not cancel else 600.0,
            )
        }
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    job = asyncio.create_task(model.discover(sources=[source]))
    async with asyncio.timeout(30):
        _ = await gateway.accepted.wait()
        if cancel:
            _ = job.cancel()
            with pytest.raises(asyncio.CancelledError):
                _ = await job
        else:
            assert (await job).status == dk.RunStatus.FAILED
    (result,) = (await model.list_discovery_runs()).items
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    (request,) = invocation.requests
    (attempt,) = request.attempts
    assert attempt.outcome == ("cancelled" if cancel else "timeout")
    assert attempt.uncertain
    assert attempt.response is None
    assert attempt.response_bytes is None
    assert attempt.size == "unknown"
    assert attempt.ended_at is not None
    assert attempt.elapsed_seconds is not None
    assert invocation.outcome == ("cancelled" if cancel else "failed")
    gateway.release.set()
    again = await model.resume_discovery(run_id=result.id)
    assert len(gateway.provider.requests) == 0
    current = await model.get_discovery_history(run_id=again.id)
    assert current.invocations[0].requests == invocation.requests
    assert len(current.invocations) == 1


def _settings(config: dk.ClientConfiguration) -> str:
    return config.model_dump_json(
        exclude={"database"} if isinstance(config.database, dk.SQLite) else set()
    )


async def _fork(
    *, config: dk.ClientConfiguration, root: Path, phase: str, retain: bool
) -> asyncio.subprocess.Process:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        receipt_process.__file__,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    assert process.stdin
    settings = _settings(config)
    process.stdin.write(json.dumps((str(root), settings, phase, retain)).encode() + b"\n")
    process.stdin.close()
    return process


async def _inspect(*, config: dk.ClientConfiguration, root: Path, retain: bool) -> bytes:
    process = await _fork(config=config, root=root, phase="inspect", retain=retain)
    try:
        async with asyncio.timeout(30):
            output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            _ = await process.wait()
    assert process.returncode == 0
    return output


@pytest.mark.parametrize("phase", ["before", "reserved", "entry", "measured", "settled", "capture"])
@pytest.mark.parametrize("retain", [False, True])
async def test_two_independent_reopens_after_process_death(
    database_backend: DatabaseBackend, tmp_path: Path, phase: str, *, retain: bool
) -> None:
    # Compare complete reports byte for byte. Clock progression has its own controlled
    # restart tests, so these independent processes explicitly disable the moving timers.
    config = database_backend.config.model_copy(
        update={
            "inference": dk.InferencePolicy(run_timeout_seconds=None, stage_timeout_seconds=None)
        }
    )
    live = await _interrupt(config=config, tmp_path=tmp_path, phase=phase, retain=retain)
    await _compare(config=config, tmp_path=tmp_path, phase=phase, retain=retain, live=live)
    resources = database_backend.factory()
    project = await dk.Client(actor="clerk", config=config).get_project(name="depot")
    model = await project.get_model(name="orders")
    (run,) = (await model.list_discovery_runs()).items
    (request,) = (await model.get_discovery_history(run_id=run.id)).invocations[0].requests
    async with resources() as tx, tx.begin(read_only=True):
        assert isinstance(tx.operations, PendingDispatches)
        pending = await tx.operations.pending_attempts(
            scope=run.scope, keys=frozenset({request.id})
        )
    assert pending == (
        {request.id: request.attempts[0].id} if phase in {"reserved", "entry", "measured"} else {}
    )


async def _interrupt(
    *, config: dk.ClientConfiguration, tmp_path: Path, phase: str, retain: bool
) -> bytes:
    child = await _fork(config=config, root=tmp_path, phase=phase, retain=retain)
    try:
        assert child.stdout
        assert await asyncio.wait_for(child.stdout.readline(), timeout=60) == b"ready\n"
        live = await _inspect(config=config, root=tmp_path, retain=retain)
    finally:
        if child.returncode is None:
            child.kill()
        _ = await child.wait()
    for _ in range(2):
        assert await _inspect(config=config, root=tmp_path, retain=retain) == live
    return live


async def _compare(
    *, config: dk.ClientConfiguration, tmp_path: Path, phase: str, retain: bool, live: bytes
) -> None:
    project = await dk.Client(
        actor="clerk",
        config=config.model_copy(
            update={
                "model_gateway": dk.LocalReplayGateway(
                    path=tmp_path / "private" / "journal.sqlite3",
                    profile="depot",
                    retain_responses=retain,
                ),
                "retention": dk.DataRetentionPolicy(model_requests=retain, model_responses=retain),
            }
        ),
    ).get_project(name="depot")
    model = await project.get_model(name="orders")
    (run,) = (await model.list_discovery_runs()).items
    history = await model.get_discovery_history(run_id=run.id)
    assert json.dumps(asdict(history), default=str, sort_keys=True).encode() == live
    assert b"BENIGN" not in live
    assert b"witness_id" not in live
    first, second = history.completed_steps
    (operation,) = history.outstanding_steps
    assert first.order < second.order < operation.order
    assert first.id != second.id
    assert first.draft_id is not None
    assert second.draft_id is not None
    (reader,) = history.invocations
    (request,) = reader.requests
    assert operation.request_id == request.id
    assert operation.invocation_id == reader.id
    assert reader.ended_at is None
    assert reader.elapsed_seconds is None
    calls = tmp_path / "calls"
    if phase == "before":
        assert not calls.exists()
        assert operation.dispatch == "unreserved"
        assert not request.attempts
        journal = tmp_path / "private" / "journal.sqlite3"
        with closing(sqlite3.connect(database=journal)) as db:
            assert db.execute("SELECT COUNT(*) FROM responses").fetchone() == (0,)
        return
    if phase == "reserved":
        assert not calls.exists()
    else:
        assert calls.read_text().splitlines() == ["schema-compact-draft"]
    (attempt,) = request.attempts
    assert operation.last_attempt_id == attempt.id
    if phase in {"reserved", "entry"}:
        assert attempt.slot_active
        assert attempt.outcome == "possible"
        assert attempt.uncertain
        assert attempt.ended_at is None
        assert attempt.elapsed_seconds is None
        assert attempt.report.input_tokens is None
        assert not attempt.replay.available
    else:
        assert attempt.outcome == "received"
        assert attempt.ended_at is not None
        assert attempt.elapsed_seconds is not None
        assert attempt.response_bytes == len(b'{"receipt":"BENIGN-CAPTURE"}')
        assert attempt.report.input_tokens == 0
        assert attempt.uncertain == (phase == "measured")
        assert operation.dispatch == ("possible" if phase == "measured" else "observed")
        assert attempt.replay.available == (retain and phase == "capture")


def _check_validation(
    request: dk.LogicalRequest, *, send: dk.DispatchAttempt, malformed: bool
) -> None:
    (read,) = request.journal_reads
    assert read.attempt_id == send.id
    if malformed:
        assert read.outcome == "invalid"
        assert read.diagnostic is not None
        assert str(send.ceiling_bytes) in read.diagnostic
    else:
        assert read.outcome == "success"
        assert read.diagnostic is None


async def test_rejected_capture_keeps_diagnostic_after_process_death(
    database_backend: DatabaseBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ceiling = 512
    config = database_backend.config.model_copy(
        update={
            "inference": dk.InferencePolicy(
                max_calls_per_run=2,
                max_attempts=1,
                max_output_bytes=ceiling,
                run_timeout_seconds=None,
                stage_timeout_seconds=None,
            )
        }
    )
    _ = await _interrupt(config=config, tmp_path=tmp_path, phase="malformed", retain=True)
    journal = tmp_path / "private" / "journal.sqlite3"

    async def reopen() -> dk.Model:
        client = receipt_process.client_for(
            root=tmp_path, serialized=_settings(config), phase="resume", retain=True
        )
        project = await client.get_project(name="depot")
        return await project.get_model(name="orders")

    expired = datetime.now(UTC) + timedelta(seconds=61)
    for factory in (SQLiteUnitOfWorkFactory, PostgreSQLUnitOfWorkFactory):
        monkeypatch.setattr(factory, "_utc_now", staticmethod(lambda: expired))
    model = await reopen()
    (run,) = (await model.list_discovery_runs()).items
    before = await model.get_discovery_history(run_id=run.id)
    (send,) = before.invocations[0].requests[0].attempts
    assert send.replay.available
    assert send.outcome == "received"
    assert send.ceiling_bytes == ceiling
    assert (await model.resume_discovery(run_id=run.id)).status is dk.RunStatus.FAILED

    after = await (await reopen()).get_discovery_history(run_id=run.id)
    (request,) = after.invocations[0].requests
    (saved,) = request.attempts
    assert (tmp_path / "calls").read_text().splitlines() == ["schema-compact-draft"]
    assert after.limits is not None
    assert after.limits["inference.max_calls_per_run"].remaining == 1
    assert replace(saved, replay=send.replay) == send
    assert saved.replay.response == "removed"
    with closing(sqlite3.connect(database=journal)) as db:
        assert db.execute("SELECT payload FROM responses").fetchall() == [(None,)]
    assert "BENIGN-MALFORMED" not in repr(after)
    _check_validation(request, send=send, malformed=True)


@pytest.mark.parametrize("malformed", [False, True])
async def test_resume_reuses_authenticated_capture_without_rewriting_the_send(
    database_backend: DatabaseBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    malformed: bool,
) -> None:
    provider = V23Gateway(malformed=malformed)
    gateway = dk.LocalReplayGateway(
        path=tmp_path / "captured" / "journal.sqlite3",
        profile="depot/1",
        gateway=dk.LocalReplayGateway(
            path=tmp_path / "captured" / "nested.sqlite3",
            profile="inner",
            gateway=provider,
            retain_responses=True,
        )
        if malformed
        else provider,
        retain_responses=True,
    )
    config = database_backend.config.model_copy(
        update={
            "model_gateway": fixture_gateway(gateway),
            "retention": dk.DataRetentionPolicy(model_requests=True, model_responses=True),
        }
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    generate = dk.LocalReplayGateway.generate

    async def interrupt(
        self: dk.LocalReplayGateway, *, request: dk.ModelRequest
    ) -> dk.ModelResponse:
        response = await generate(self, request=request)
        if self.profile == "inner":
            return response
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(dk.LocalReplayGateway, "generate", interrupt)
        with pytest.raises(asyncio.CancelledError):
            _ = await model.discover(sources=[source], idempotency_key="depot")
    (run,) = (await model.list_discovery_runs()).items
    snapshot = await model.get_discovery_history(run_id=run.id)
    (original,) = snapshot.invocations
    (draft,) = original.requests
    (send,) = draft.attempts
    assert send.replay.available
    assert send.outcome == "cancelled"
    assert not draft.journal_reads
    assert len(provider.requests) == 1
    provider.malformed = False

    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    result = await reopened.resume_discovery(run_id=run.id)
    assert result.status is dk.RunStatus.NEEDS_REVIEW
    after = await reopened.get_discovery_history(run_id=run.id)
    (recovered,) = after.invocations
    assert (recovered.id, recovered.issuance) == (original.id, original.issuance)
    assert recovered.elapsed_seconds is None
    assert [item.provider_stage for item in provider.requests] == [
        "schema-compact-draft",
        *(["schema-compact-draft"] if malformed else []),
        "schema-compact-repair",
    ]
    first, review = recovered.requests
    assert first.id == draft.id
    if malformed:
        prior, retry = first.attempts
        assert prior.replay.response == "removed"
        assert replace(prior, replay=send.replay) == send
        assert retry.predecessor_id == prior.id
        assert retry.trigger == "resumption"
        assert retry.outcome == "success"
    else:
        assert first.attempts == (send,)
    assert review.attempts[0].lease_generation != send.lease_generation
    assert not after.outstanding_steps
    _check_validation(first, send=send, malformed=malformed)
    assert await reopened.get_discovery_history(run_id=run.id) == after


async def test_attempt_clock_and_unavailable_usage_never_add_to_zero(
    database_backend: DatabaseBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    utc = datetime(2026, 12, 21, 21, 15, 16, tzinfo=UTC)
    tick = 3.0
    elapsed = 0.125
    offset = timedelta(seconds=12)
    provider = V23Gateway()

    class Clock:
        @staticmethod
        def now(zone: tzinfo) -> datetime:
            assert zone == UTC
            return utc

    class Timed:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            nonlocal utc, tick
            tick += elapsed
            utc += offset
            response = await provider.generate(request=request)
            return replace(
                response, input_tokens=0, output_tokens=0 if len(provider.requests) == 1 else None
            )

    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=Timed(), config=database_backend.config
    )
    first = utc
    with monkeypatch.context() as patch:
        patch.setattr(request_recorder, "datetime", Clock)
        patch.setattr(request_recorder, "monotonic", lambda: tick)
        state = await model.discover(sources=[source])
    assert state.discovery_id is not None
    observed = await model.get_discovery_history(run_id=state.id)
    (owner,) = observed.invocations
    for index, request in enumerate(owner.requests):
        (send,) = request.attempts
        assert send.started_at == first + index * offset
        assert send.ended_at == first + (index + 1) * offset
        assert send.elapsed_seconds == elapsed
        assert send.report.input_tokens == 0
        assert send.report.output_tokens == (None if index else 0)
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        draft = await tx.extraction.draft(identifier=state.discovery_id, scope=state.scope)
    assert draft.provenance.input_tokens == 0
    assert draft.provenance.output_tokens is None


async def test_two_initial_registrations_share_one_key_run_and_invocation(
    tmp_path: Path, database_backend: DatabaseBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=gateway, config=database_backend.config
    )
    config = database_backend.config.model_copy(update={"model_gateway": fixture_gateway(gateway)})
    client = dk.Client(actor="editor", config=config)
    other = await (await client.get_project(name="recruitment")).get_model(name="locators")
    original = WorkspaceHistoryAccess.key
    barrier = asyncio.Barrier(2)
    versions: list[str] = []

    async def synchronize(
        self: WorkspaceHistoryAccess, *, version: str | None = None
    ) -> ExecutionKey:
        if version is None:
            _ = await barrier.wait()
        key = await original(self, version=version)
        if version is None:
            versions.append(key.version)
            _ = await barrier.wait()
        return key

    with monkeypatch.context() as patch:
        patch.setattr(WorkspaceHistoryAccess, "key", synchronize)
        async with asyncio.timeout(60):
            results = await asyncio.gather(
                model.discover(sources=[source], idempotency_key="cold-start"),
                other.discover(sources=[source], idempotency_key="cold-start"),
            )
    (stored,) = (await model.list_discovery_runs()).items
    assert stored.id == results[0].id == results[1].id
    assert stored.status == dk.RunStatus.NEEDS_REVIEW
    history = await other.get_discovery_history(run_id=stored.id)
    assert versions == [history.key_version, history.key_version]
    (reader,) = history.invocations
    assert len(gateway.requests) == len(reader.requests) > 0
    assert all(len(item.attempts) == 1 for item in reader.requests)
    assert not history.outstanding_steps


async def test_validated_stage_alone_cannot_mark_an_interrupted_reader_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    inspect = await dk.Client(
        actor="editor", config=dk.ClientConfiguration(base_dir=tmp_path)
    ).get_project(name="recruitment")
    observer = await inspect.get_model(name="locators")
    original = request_recorder.RequestRecorder.validated
    observed: list[dk.DiscoveryHistory] = []

    async def before_return(recorder: request_recorder.RequestRecorder, *, valid: bool) -> None:
        await original(recorder, valid=valid)
        if valid and recorder.logical.stage == "schema-compact-repair":
            observed.append(await observer.get_discovery_history(run_id=recorder.logical.run_id))

    monkeypatch.setattr(request_recorder.RequestRecorder, "validated", before_return)
    result = await model.discover(sources=[source])
    (unfinished,) = observed
    (reader,) = unfinished.invocations
    assert reader.outcome == "entered"
    assert reader.ended_at is None
    assert all(req.attempts[-1].outcome == "success" for req in reader.requests)
    (work,) = unfinished.outstanding_steps
    assert work.operation == "reader"
    assert work.invocation_id == reader.id
    assert work.dispatch == "local"
    assert not work.attempt_ids
    completed = await observer.get_discovery_history(run_id=result.id)
    assert not completed.outstanding_steps
    assert all(step in completed.completed_steps for step in unfinished.completed_steps)


@pytest.mark.parametrize("retry", [False, True])
async def test_surviving_pending_marker_contradicts_incomplete_attempt_history(
    database_backend: DatabaseBackend, tmp_path: Path, *, retry: bool
) -> None:
    calls: list[str] = []

    class Timeout:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            calls.append(request.request_id)
            if retry and len(calls) == 1:
                return dk.ModelResponse(model_id="fixture", output_json="{}")
            raise TimeoutError

    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=Timeout(), config=database_backend.config
    )
    result = await model.discover(sources=[source])
    count = 1 + int(retry)
    assert len(calls) == count
    original = await model.get_discovery_history(run_id=result.id)
    (request,) = original.invocations[0].requests
    assert request.complete_history
    assert len(request.attempts) == count
    assert request.attempts[-1].uncertain
    resources = database_backend.factory()
    # Hide the final reservation and its header in a disposable copy. The independently
    # committed pending operation still identifies its exact project, model and request.
    async with resources() as tx, tx.begin():
        run = await tx.discovery_runs.get(scope=result.scope, run_id=result.id)
        assert run.ledger is not None
        (record,) = run.ledger.invocations
        hidden = replace(
            request, reservation_ids=request.reservation_ids[:-1], attempts=request.attempts[:-1]
        )
        header = replace(record.header, requests=(hidden,))
        incomplete = replace(
            run,
            snapshot=replace(result, version=result.version + 1),
            ledger=replace(run.ledger, invocations=(replace(record, header=header),)),
        )
        await tx.discovery_runs.save(run=incomplete, expected_version=result.version)

    history = await _reopen_history(database_backend=database_backend, run_id=result.id)
    assert history == await _reopen_history(database_backend=database_backend, run_id=result.id)
    (step,) = (item for item in history.outstanding_steps if item.request_id == request.id)
    assert step.dispatch == step.measurement_source == "unknown"
    assert step.attempt_ids == request.reservation_ids
    assert step.last_attempt_id == request.attempts[-1].id
    assert step.outcome is None
    assert step.replay is None
    observed = history.invocations[0].requests[0]
    assert observed.reservation_ids == request.reservation_ids[:-1]
    assert observed.attempts == request.attempts[:-1]
    assert observed.unmatched_dispatch
    assert not observed.complete_history
    assert await model.get_discovery_history(run_id=result.id) == history
    with pytest.raises(dk.StaleStateError):
        _ = await model.resume_discovery(run_id=result.id)
    assert len(calls) == count
    async with resources() as tx, tx.begin(read_only=True):
        assert await tx.discovery_runs.get(scope=result.scope, run_id=result.id) == incomplete


@pytest.mark.parametrize("mask", ["chain", "request", "invocation", "pending", "second"])
async def test_dispatch_gap_survives_loss_of_the_request_header(
    tmp_path: Path, database_backend: DatabaseBackend, mask: str
) -> None:
    calls: list[str] = []
    interrupted = mask in {"invocation", "pending", "second"}

    class Controlled:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            calls.append(request.request_id)
            if interrupted and (mask != "second" or len(calls) > 1):
                raise TimeoutError
            return await V23Gateway().generate(request=request)

    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=Controlled(), config=database_backend.config
    )
    result = await model.discover(sources=[source], idempotency_key="receipt")
    before = await model.get_discovery_history(run_id=result.id)
    (reader,) = before.invocations
    missing = reader.requests[-1 if interrupted else 0]
    count = len(calls)
    assert count == len(reader.requests) > 0
    assert missing.attempts[-1].uncertain == interrupted
    resources = database_backend.factory()
    async with resources() as tx, tx.begin():
        stored = await tx.discovery_runs.get(scope=result.scope, run_id=result.id)
        assert stored.ledger is not None
        (record,) = stored.ledger.invocations
        requests = tuple(r for r in reader.requests if r.id != missing.id)
        if mask == "chain":
            requests = (replace(missing, reservation_ids=(), attempts=()), *requests)
        changed = replace(record, header=replace(record.header, requests=requests))
        damaged = replace(
            stored,
            snapshot=replace(result, version=result.version + 1),
            ledger=replace(stored.ledger, invocations=() if mask == "invocation" else (changed,)),
        )
        await tx.discovery_runs.save(run=damaged, expected_version=result.version)
    async with resources() as tx, tx.begin(read_only=True):
        assert isinstance(tx.operations, PendingDispatches)
        pending = await tx.operations.pending_attempts(
            scope=result.scope, keys=frozenset({missing.id})
        )
        assert pending == ({missing.id: missing.attempts[-1].id} if interrupted else {})

    history = await _reopen_history(database_backend=database_backend, run_id=result.id)
    assert await _reopen_history(database_backend=database_backend, run_id=result.id) == history
    (step,) = (s for s in history.outstanding_steps if s.request_id == missing.id)
    assert step.dispatch == step.measurement_source == "unknown"
    assert step.invocation_id == reader.id
    assert step.attempt_ids == missing.reservation_ids
    assert step.last_attempt_id == missing.attempts[-1].id
    assert step.outcome is None
    assert step.replay is None
    if mask == "chain":
        short = history.invocations[0].requests[0]
        assert not short.attempts
        assert not short.reservation_ids
        assert not short.complete_history
    assert all(s.dispatch != "unreserved" for s in history.outstanding_steps)
    for earlier in before.completed_steps:
        if earlier.request_id != missing.id:
            assert earlier in history.completed_steps
    if interrupted:
        with pytest.raises(dk.StaleStateError):
            _ = await model.resume_discovery(run_id=result.id)
    assert len(calls) == count
    async with resources() as tx, tx.begin(read_only=True):
        assert await tx.discovery_runs.get(scope=result.scope, run_id=result.id) == damaged
