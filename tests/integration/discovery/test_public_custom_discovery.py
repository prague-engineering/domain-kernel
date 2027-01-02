"""Exercise both public discovery selectors against durable workspaces."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from unittest.mock import PropertyMock, patch

import pytest

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.managed_transport import Release
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from tests.support.discovery.create_discovery_workspace import DISCOVERY_STATEMENT
from tests.support.discovery.pipeline.fixtures import QUESTION, batch, propose
from tests.support.discovery.restoration import restored
from tests.support.discovery.transaction_observation import calibrate, observe_transactions
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.evidence_reader import OfflineResolver, ingest, prose
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_OPTIONS = dk.SchemaDiscoveryOptions(competency_questions=(QUESTION,))
_STAGES = ["schema-compact-draft", "schema-compact-repair"]


class _Interrupted(BaseException):
    """Leave a run in flight without requesting cancellation."""


@dataclass
class _Boundary:
    descriptor: dk.PipelineDescriptor = field(
        default_factory=lambda: dk.PipelineDescriptor(
            name="orders",
            version="1",
            kinds=(dk.DefinitionKind.CONCEPT,),
            reinvocation_safety=dk.ReinvocationSafety.SAFE,
        )
    )
    calls: list[dk.DiscoveryInput] = field(default_factory=list)
    gateway: V23Gateway = field(default_factory=V23Gateway)
    entered: asyncio.Event = field(default_factory=asyncio.Event)
    pause: asyncio.Event | None = None
    outcome: str = "returned"
    allowed: bool = True
    supports_schema_discovery: bool = True
    discovery_profile: str | None = None

    def allows(self, *, access: dk.DataAccess) -> bool:
        return self.allowed or access.action is not dk.DataAction.PROCESS

    async def wait(self) -> None:
        self.entered.set()
        if self.pause:
            _ = await self.pause.wait()

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        await self.wait()
        return await self.gateway.generate(request=request)

    async def discover(self, *, request: dk.DiscoveryInput) -> dk.ProposalBatch:
        self.calls.append(request)
        await self.wait()
        (entry,) = (await request.reader.page(byte_limit=4096)).entries
        (capture,) = request.manifest.captures
        assert capture.id == entry.capture_id
        assert capture.revision_id == entry.revision_id
        if self.outcome == "failed":
            raise OSError
        if self.outcome == "interrupted":
            raise _Interrupted
        body = (
            dk.UnitDefinition(symbol="g") if self.outcome == "invalid" else dk.ConceptDefinition()
        )
        return replace(
            batch(propose("order", body, witness=entry.witness_id)),
            invocation_id=request.invocation_id,
        )


@dataclass
class _Workspace:
    client: dk.Client
    created: dk.Model
    source: dk.SourceRevision
    host: _Boundary
    custom: bool

    async def reopen(self) -> dk.Model:
        return await (await self.client.get_project(name="shop")).get_model(name="orders")

    async def start(
        self, key: str, *, model: dk.Model | None = None, parent: dk.DiscoveryResult | None = None
    ) -> dk.DiscoveryResult:
        current = model or await self.reopen()
        return await current.discover(
            sources=(self.source,),
            idempotency_key=key,
            experiment_from=parent,
            schema_options=_OPTIONS if self.custom else None,
        )


async def _workspace(
    backend: DatabaseBackend,
    *,
    custom: bool = True,
    ceiling: int = 10,
    managed: dk.InferenceDestination | None = None,
) -> _Workspace:
    host = _Boundary()
    gateway = None if custom else fixture_gateway(host)
    policy = dk.InferencePolicy(max_calls_per_run=ceiling)
    if managed:
        gateway = dk.ManagedInferenceGateway(destination=managed, api_key="fixture")
        policy = dk.InferencePolicy(
            authorized_local_destinations=(managed,), allow_loopback_http=True
        )
    client = dk.Client(
        actor="editor",
        config=backend.config.model_copy(
            update={
                "retention": dk.DataRetentionPolicy(extracted_text=True),
                "model_gateway": gateway,
                "inference": policy,
            }
        ),
        integrations=dk.ClientIntegrations(
            discovery_pipeline=host if custom else None,
            data_authority=host,
            parsed_source_providers=[
                dk.ParsedSourceProvider(name="test", resolver=OfflineResolver())
            ],
        ),
    )
    project = await client.create_project(name="shop")
    source = await ingest(project=project, name="code", parts=prose(DISCOVERY_STATEMENT))
    model = await project.create_model(
        name="orders", kind=dk.ModelKind.OBSERVED, description="Describe application codes."
    )
    return _Workspace(client, model, source.revision, host, custom)


@pytest.mark.parametrize("custom", [True, False])
async def test_public_reader_selection(database_backend: DatabaseBackend, *, custom: bool) -> None:
    work = await _workspace(database_backend, custom=custom)
    selected = work.client.inspect_configuration().discovery_reader
    assert selected
    assert selected.name == ("orders" if custom else "domain-kernel/schema-discovery")
    with patch.object(Release, "post") as send:
        for index, handle in enumerate((work.created, await work.reopen()), 1):
            result = await work.start(str(index), model=handle)
            assert result.status is dk.RunStatus.NEEDS_REVIEW, result.failures
            other = await work.reopen()
            (case,) = (await other.list_review_cases(run_id=result.id)).items
            assert case.status is dk.CaseStatus.PENDING
            async with database_backend.factory()() as tx, tx.begin(read_only=True):
                saved = await tx.discovery_runs.get(scope=other.scope, run_id=result.id)
                assert len(saved.admissions) == 1
            (entry,) = (await other.get_discovery_history(run_id=result.id)).invocations
            assert entry.boundary == ("custom" if custom else "compact")
            assert entry.strategy
            assert entry.outcome == "returned"
            assert entry.descriptor == (selected if custom else None)
            assert bool(entry.requests) != custom
            assert len(work.host.calls) == (index if custom else 0)
            assert [r.provider_stage for r in work.host.gateway.requests] == (
                [] if custom else _STAGES * index
            )
            if custom:
                request = work.host.calls[-1]
                assert request.manifest.captures[0].revision_id == work.source.revision_id
                assert request.invocation_id == entry.id
                with pytest.raises(dk.EvidenceReadError):
                    _ = await request.reader.page(byte_limit=4096)
        send.assert_not_called()


@pytest.mark.parametrize("custom", [True, False])
async def test_public_reader_transactions(
    database_backend: DatabaseBackend, *, custom: bool
) -> None:
    work = await _workspace(database_backend, custom=custom)
    work.host.pause = asyncio.Event()
    other = await dk.Client(config=database_backend.config).get_project(name="shop")
    observer = await other.get_model(name="orders")
    with observe_transactions() as active:
        task = asyncio.create_task(work.start("pause"))
        try:
            async with asyncio.timeout(30):
                _ = await work.host.entered.wait()
                assert not active
                (state,) = (await observer.list_discovery_runs()).items
                await calibrate(backend=database_backend, active=active, state=state)
                _ = await other.create_model(
                    name="writer", kind=dk.ModelKind.PROPOSED, description="Concurrent write."
                )
                assert not active
                assert not task.done()
        finally:
            work.host.pause.set()
            result = await task
    assert result.id == state.id
    assert result.status is dk.RunStatus.NEEDS_REVIEW


@pytest.mark.parametrize("outcome", ["failed", "invalid"])
async def test_public_reader_failure_and_admission(
    database_backend: DatabaseBackend, outcome: str
) -> None:
    work = await _workspace(database_backend)
    work.host.outcome = outcome
    with patch.object(Release, "post") as send:
        result = await work.start("failure")
        send.assert_not_called()
    assert result.status is dk.RunStatus.FAILED
    assert ("undeclared_kind" if outcome == "invalid" else "independent reader") in result.failures[
        0
    ].message
    model = await work.reopen()
    (entry,) = (await model.get_discovery_history(run_id=result.id)).invocations
    assert entry.outcome == outcome
    assert not entry.requests
    assert len(work.host.calls) == 1
    assert not work.host.gateway.requests
    assert not (await model.list_review_cases()).items
    async with database_backend.factory()() as tx, tx.begin(read_only=True):
        saved = await tx.discovery_runs.get(scope=model.scope, run_id=result.id)
        assert not saved.admissions
        assert not saved.sealed


_TARGET = dk.InferenceDestination(url="http://127.0.0.1:8081/send", deployment="local")


@pytest.mark.parametrize(
    "change", ["permission", "destination", "profile", "capability", "allowance"]
)
async def test_public_execution_rechecks(database_backend: DatabaseBackend, change: str) -> None:
    custom = change == "permission"
    work = await _workspace(
        database_backend,
        custom=custom,
        ceiling=1 if change == "allowance" else 10,
        managed=_TARGET if change == "destination" else None,
    )
    report = work.client.inspect_configuration()
    assert report.discovery_reader
    host = work.host
    if custom:
        host.allowed = False
        denied = await work.start("denied")
        assert denied.failures[0].code == "dispatch_denied"
        assert not host.calls
        host.allowed = True
        assert (await work.start("allowed")).status is dk.RunStatus.NEEDS_REVIEW
        assert len(host.calls) == 1
    elif change == "destination":
        assert report.inference.permitted_destinations == (_TARGET,)
        other = _TARGET.model_copy(update={"deployment": "other"})
        with patch.object(Release, "post", side_effect=TimeoutError) as send:
            with patch.object(
                dk.ManagedInferenceGateway,
                "destination",
                PropertyMock(return_value=other),
                create=True,
            ):
                denied = await work.start("wrong")
            assert denied.status is dk.RunStatus.FAILED
            send.assert_not_called()
            _ = await work.start("correct")
            _ = send.assert_awaited_once()
    elif change == "capability":
        host.supports_schema_discovery = False
        with pytest.raises(dk.MissingCapabilityError, match="structured"):
            _ = await work.start("unsupported")
        assert not host.gateway.requests
        host.supports_schema_discovery = True
        assert (await work.start("supported")).status is dk.RunStatus.NEEDS_REVIEW
    else:
        host.gateway.malformed = change == "profile"
        first = await work.start("original")
        assert first.status is dk.RunStatus.FAILED
        before = tuple(host.gateway.requests)
        assert before
        if change == "profile":
            host.discovery_profile = "changed"
            with pytest.raises(dk.StaleStateError, match="profile"):
                _ = await work.created.resume_discovery(run_id=first.id)
            host.discovery_profile = None
        else:
            history = await work.created.get_discovery_history(run_id=first.id)
            assert history.limits
            assert history.limits["inference.max_calls_per_run"].remaining == 0
            _ = await work.created.resume_discovery(run_id=first.id)
        assert tuple(host.gateway.requests) == before
        host.gateway.malformed = False
        _ = await work.start("fresh")
        assert len(host.gateway.requests) > len(before)


@pytest.mark.parametrize("retry", [True, False])
async def test_public_custom_recovery(database_backend: DatabaseBackend, *, retry: bool) -> None:
    work = await _workspace(database_backend)
    work.host.outcome = "interrupted"
    with pytest.raises(_Interrupted):
        _ = await work.start("recover")
    model = await work.reopen()
    (original,) = work.host.calls
    history = await model.get_discovery_history(run_id=original.run_id)
    plan = history.recovery[0].repeat_plan
    assert plan
    receipt = await model.record_recovery_decision(
        plan=plan,
        decision=dk.RecoveryDecision(disposition=dk.RecoveryDisposition.VERIFIED_NO_EFFECT),
        idempotency_key="permission",
    )
    assert len(work.host.calls) == 1
    work.host.outcome = "returned"
    with patch.object(Release, "post") as send:
        result = (
            await work.start("recover")
            if retry
            else await model.resume_discovery(run_id=plan.run_id)
        )
        assert result.status is dk.RunStatus.NEEDS_REVIEW
        assert result.id == original.run_id
        assert await work.start("recover") == result
        send.assert_not_called()
    first, second = work.host.calls
    final = await (await work.reopen()).get_discovery_history(run_id=plan.run_id)
    assert [row.id for row in final.invocations] == [first.invocation_id, second.invocation_id]
    assert final.recovery_decisions == (replace(receipt, consumed=True),)


@pytest.mark.parametrize("custom", [True, False])
async def test_public_restored_hold(database_backend: DatabaseBackend, *, custom: bool) -> None:
    work = await _workspace(database_backend, custom=custom, managed=None if custom else _TARGET)
    model = work.created
    missing = replace(restored(actor="editor", intent="unknown", policy="unknown"), receipt=None)
    with (
        patch.object(Release, "post", side_effect=TimeoutError) as send,
        patch.object(runs.SqlAlchemyDiscoveryRuns, "restoration", return_value=missing) as restore,
    ):
        interrupted: list[dk.DiscoveryRunId] = []

        def stop(progress: dk.DiscoveryProgress) -> None:
            interrupted.append(progress.run_id)
            raise _Interrupted

        with pytest.raises(_Interrupted):
            _ = await model.discover(
                sources=(work.source,),
                idempotency_key="retry",
                on_progress=stop,
                schema_options=_OPTIONS if custom else None,
            )
        retry = await work.start("retry")
        assert interrupted == [retry.id]
        assert retry.failures[0].code == "dispatch_denied"
        fresh = await work.start("held")
        assert fresh.failures[0].code == "dispatch_denied"
        history = await model.get_discovery_history(run_id=fresh.id)
        assert history.intent
        assert history.policy
        clear = restored(actor="editor", intent=history.intent, policy=history.policy)
        receipt = clear.receipt
        assert receipt
        for hold in (
            missing,
            replace(clear, snapshot="other"),
            replace(clear, version=3),
            replace(
                clear,
                receipt=replace(receipt, decision=replace(receipt.decision, unknown="unresolved")),
            ),
        ):
            restore.return_value = hold
            assert (await work.start("held")).id == fresh.id
            blocked = await model.resume_discovery(run_id=fresh.id)
            assert blocked.failures[0].code == "dispatch_denied"
            linked = await work.start(hold.reason + str(blocked.version), parent=blocked)
            assert linked.experiment_from_id == fresh.id
            assert linked.failures[0].code == "dispatch_denied"
            assert not linked.discovery_id
            async with database_backend.factory()() as tx, tx.begin(read_only=True):
                for run in (retry, blocked, linked):
                    saved = await tx.discovery_runs.get(scope=model.scope, run_id=run.id)
                    assert not saved.admissions
                    assert not saved.sealed
            assert not (await model.list_review_cases()).items
            assert not work.host.calls
            assert not send.called
        restore.return_value = clear
        result = await model.resume_discovery(run_id=fresh.id)
        assert len(work.host.calls) == int(custom)
        assert send.await_count == int(not custom)
        if custom:
            assert result.status is dk.RunStatus.NEEDS_REVIEW
            restore.return_value = missing
            offline = await dk.Client(
                actor="editor",
                config=database_backend.config,
                integrations=dk.ClientIntegrations(data_authority=work.host),
            ).get_project(name="shop")
            reader = await offline.get_model(name="orders")
            assert (
                await reader.get_discovery_run(run_id=fresh.id)
            ).discovery_id == result.discovery_id
            assert (await reader.list_review_cases(run_id=fresh.id)).items
