"""Distinguish a live renewal from takeover and fence the expired discovery worker."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, final

import pytest

from domain_kernel import (
    ModelRequest,
    ModelResponse,
    RunStatus,
    StaleStateError,
)
from domain_kernel.discovery.application.services.execution_writer import ExecutionWriter
from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
from domain_kernel.discovery.application.services.run_discovery_service import RunDiscoveryService
from domain_kernel.shared.application.idempotency.lease_renewal import LeaseRenewal
from tests.support.discovery.create_discovery_workspace import (
    create_discovery_workspace,
)
from tests.support.discovery.receipt_oracle import Oracle
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import fixture_gateway
from tests.support.persistence.client import client_with_transactions

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine
    from pathlib import Path

    from domain_kernel import DiscoveryResult, Model
    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.value_objects.invocation_record import InvocationRecord
    from domain_kernel.discovery.domain.value_objects.source_checkpoint import SourceCheckpoint
    from domain_kernel.reconciliation.domain.models import Alignment
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.errors.domain_kernel_error import DomainKernelError
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("before", [True, False])
async def test_expired_discovery_worker_cannot_commit_after_takeover(
    tmp_path: Path,
    database_backend: DatabaseBackend,
    monkeypatch: pytest.MonkeyPatch,
    *,
    before: bool,
) -> None:
    _, revision = await create_discovery_workspace(
        path=tmp_path, gateway=None, config=database_backend.config
    )
    now = datetime.now(tz=UTC)
    started, finish = asyncio.Event(), asyncio.Event()

    sends: list[str] = []
    if before:
        handoff = RequestRecorder.handoff

        async def hold(self: RequestRecorder, *, request: ModelRequest) -> ModelRequest:
            started.set()
            _ = await finish.wait()
            return await handoff(self, request=request)

        monkeypatch.setattr(RequestRecorder, "handoff", hold)

    class SlowGateway:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            sends.append(request.request_id)
            started.set()
            _ = await finish.wait()
            return await V23Gateway().generate(request=request)

    def clock() -> datetime:
        return now

    client = client_with_transactions(
        config=database_backend.config.model_copy(
            update={"model_gateway": fixture_gateway(SlowGateway())}
        ),
        transactions=database_backend.factory(clock=clock),
    )
    worker_model = await (await client.get_project(name="recruitment")).get_model(name="locators")
    stale = asyncio.create_task(worker_model.discover(sources=(revision,)))
    try:
        # The injected clock determines lease expiry. Allow cold database setup before the gate.
        _ = await asyncio.wait_for(started.wait(), timeout=60)
        (interrupted,) = (await worker_model.list_discovery_runs()).items
        observed = await worker_model.get_discovery_history(run_id=interrupted.id)
        (original,) = observed.invocations
        (attempt,) = original.requests[0].attempts
        assert attempt.outcome == "possible"
        assert original.ended_at is None
        now += timedelta(minutes=2)
        provider = V23Gateway()
        successor = client_with_transactions(
            config=database_backend.config.model_copy(
                update={"model_gateway": fixture_gateway(provider)}
            ),
            transactions=database_backend.factory(clock=clock),
        )
        reopened = await (await successor.get_project(name="recruitment")).get_model(
            name="locators"
        )
        recovered = await reopened.resume_discovery(run_id=interrupted.id)
        current = await reopened.get_discovery_history(run_id=interrupted.id)
        finish.set()
        with pytest.raises(StaleStateError):
            _ = await asyncio.wait_for(stale, timeout=5)
        assert current.invocations == (original,)
        assert len(sends) == int(not before)
        assert current.limits
        assert current.limits["inference.max_calls_per_run"].used == 1
        assert not provider.requests
        assert await reopened.get_discovery_history(run_id=interrupted.id) == current
        assert recovered.status is RunStatus.FAILED
        assert "unresolved" in recovered.failures[0].issue.message
        assert await reopened.get_discovery_run(run_id=recovered.id) == recovered
        assert not (await reopened.list_review_cases(run_id=recovered.id)).items
    finally:
        if not stale.done():
            _ = stale.cancel()
            _ = await asyncio.gather(stale, return_exceptions=True)


@final
class _DiscoveryTakeoverGates:
    """Pause each caller just before its selected checkpoint transaction."""

    def __init__(self, *, timeout: int) -> None:
        self._timeout = timeout
        self.original_waiting = asyncio.Event()
        self.resume_waiting = asyncio.Event()
        self.release_original = asyncio.Event()
        self.release_resume = asyncio.Event()
        self.checkpoints: dict[str, tuple[str, int]] = {}
        self.original: asyncio.Task[DiscoveryResult] | None = None
        self.resumed: asyncio.Task[DiscoveryResult] | None = None

    def install(self, *, monkeypatch: pytest.MonkeyPatch) -> None:
        # Only control entry timing. Both callers still execute the real transaction.
        checkpoint = RunDiscoveryService._checkpoint  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001

        async def pause_checkpoint(  # noqa: PLR0913 - Forward the real checkpoint arguments unchanged.
            workflow: RunDiscoveryService,
            *,
            worker: _Worker,
            status: RunStatus,
            task: SourceCheckpoint | None = None,
            report: bool = True,
            consolidated: Alignment | None = None,
            modeling_error: DomainKernelError | None = None,
            modeling_errors: tuple[DomainKernelError, ...] = (),
        ) -> None:
            caller = asyncio.current_task()
            if caller is self.original and status is RunStatus.RECONCILING:
                self.checkpoints["original"] = (worker.lease.owner, worker.run.snapshot.version)
                self.original_waiting.set()
                _ = await asyncio.wait_for(self.release_original.wait(), timeout=self._timeout)
            elif caller is self.resumed and status is RunStatus.EXTRACTING:
                self.checkpoints["resumed"] = (worker.lease.owner, worker.run.snapshot.version)
                self.resume_waiting.set()
                _ = await asyncio.wait_for(self.release_resume.wait(), timeout=self._timeout)
            await checkpoint(
                workflow,
                worker=worker,
                status=status,
                task=task,
                report=report,
                consolidated=consolidated,
                modeling_error=modeling_error,
                modeling_errors=modeling_errors,
            )

        monkeypatch.setattr(RunDiscoveryService, "_checkpoint", pause_checkpoint)

    async def close(self) -> None:
        tasks = [caller for caller in (self.original, self.resumed) if caller is not None]
        for caller in tasks:
            if not caller.done():
                _ = caller.cancel()
        _ = await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True), timeout=self._timeout
        )


async def test_discovery_takeover_fences_original_checkpoint_at_same_version(
    tmp_path: Path, database_backend: DatabaseBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, revision = await create_discovery_workspace(
        path=tmp_path, gateway=None, config=database_backend.config
    )
    now = datetime.now(tz=UTC)
    timeout = 10
    gates = _DiscoveryTakeoverGates(timeout=timeout)

    async def open_model() -> Model:
        client = client_with_transactions(
            config=database_backend.config.model_copy(
                update={"model_gateway": fixture_gateway(V23Gateway())}
            ),
            transactions=database_backend.factory(clock=lambda: now),
        )
        project = await client.get_project(name="recruitment")
        return await project.get_model(name="locators")

    initial_model = await open_model()
    successor_model = await open_model()
    gates.install(monkeypatch=monkeypatch)
    original = asyncio.create_task(initial_model.discover(sources=(revision,)))
    gates.original = original
    try:
        _ = await asyncio.wait_for(gates.original_waiting.wait(), timeout=timeout)
        (interrupted,) = (await initial_model.list_discovery_runs()).items
        assert interrupted.status is RunStatus.EXTRACTING
        now += timedelta(minutes=2)
        resumed = asyncio.create_task(successor_model.resume_discovery(run_id=interrupted.id))
        gates.resumed = resumed
        _ = await asyncio.wait_for(gates.resume_waiting.wait(), timeout=timeout)
        original_owner, original_version = gates.checkpoints["original"]
        resumed_owner, resumed_version = gates.checkpoints["resumed"]
        assert original_owner != resumed_owner
        persisted = await successor_model.get_discovery_run(run_id=interrupted.id)
        assert persisted == interrupted
        assert original_version == resumed_version == persisted.version

        gates.release_original.set()
        rejected = False
        try:
            _ = await asyncio.wait_for(original, timeout=timeout)
        except StaleStateError:
            rejected = True
        assert await successor_model.get_discovery_run(run_id=interrupted.id) == persisted
        assert rejected

        gates.release_resume.set()
        recovered = await asyncio.wait_for(resumed, timeout=timeout)
        assert recovered.id == interrupted.id
        assert recovered.status is RunStatus.NEEDS_REVIEW
        assert await successor_model.get_discovery_run(run_id=recovered.id) == recovered
        assert len((await successor_model.list_review_cases(run_id=recovered.id)).items) == 1
    finally:
        await gates.close()


@pytest.mark.parametrize("renew_before_lock", [False, True])
async def test_renewing_active_leases_preserves_the_retry_trigger(
    tmp_path: Path,
    database_backend: DatabaseBackend,
    monkeypatch: pytest.MonkeyPatch,
    *,
    renew_before_lock: bool,
) -> None:
    """Rotate real grants at controlled barriers without resuming the reader."""
    renewals: list[Callable[[], Awaitable[None]]] = []
    grants: list[str] = []
    outstanding: list[Invocation] = []
    provider = V23Gateway(malformed=True)
    save = ExecutionWriter.save

    async def control[T](
        *, work: Coroutine[object, object, T], renew: Callable[[], Awaitable[None]], interval: float
    ) -> T:
        # Drive the actual heartbeat callbacks at barriers, without wall-clock sleeps.
        del interval
        renewals.append(renew)
        try:
            return await work
        finally:
            renewals.remove(renew)

    async def before_write(
        writer: ExecutionWriter,
        *,
        record: InvocationRecord,
        pending: Invocation | None = None,
        resolving: Invocation | None = None,
    ) -> None:
        if pending is not None:
            assert not outstanding
            outstanding.append(pending)
            if renew_before_lock and not grants:
                advance, _ = renewals
                await advance()
            pair = (writer.owner.lease.token, writer.extraction.lease.token)
            grants.append(Oracle(tmp_path).digest("lease", pair))
        if resolving is not None:
            assert resolving == outstanding.pop()
        await save(writer, record=record, pending=pending, resolving=resolving)

    class InvalidFirstDraft:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            response = await provider.generate(request=request)
            if provider.malformed:
                advance, extract = renewals
                await advance()
                await extract()
                provider.malformed = False
            return response

    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=InvalidFirstDraft(), config=database_backend.config
    )
    with monkeypatch.context() as patch:
        patch.setattr(LeaseRenewal, "run", staticmethod(control))
        patch.setattr(ExecutionWriter, "save", before_write)
        result = await model.discover(sources=[source])
    assert result.status is RunStatus.NEEDS_REVIEW
    assert not outstanding
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    draft, review = invocation.requests
    first, retry = draft.attempts
    (last,) = review.attempts
    original, repeated, checked = provider.requests
    assert repeated.request_id == original.request_id
    assert checked.request_id != original.request_id
    assert retry.predecessor_id == first.id
    assert first.lease_generation != retry.lease_generation
    attempts = (first, retry, last)
    assert [attempt.lease_generation for attempt in attempts] == grants
    assert [attempt.trigger for attempt in attempts] == ["initial", "retry", "review"]
    assert [attempt.outcome for attempt in attempts] == ["invalid", "success", "success"]
    assert await model.get_discovery_history(run_id=result.id) == history
