"""Exercise the sole coordinated handoff and the public reconciliation guard."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel._database import SQLiteSettings, SQLiteUnitOfWorkFactory
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from tests.support.discovery.admission import confirm_after_takeover, snapshot_rows, stored_run
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Never

    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.application.protocols.transaction import Transaction

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_refuse_source_checkpoint_and_recover_exact_admission(tmp_path: Path) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    run = await model.discover(sources=[source], idempotency_key="single")
    assert run.discovery_id is not None
    assert run.reconciliation_id is not None
    path = tmp_path / ".domain-kernel/state.sqlite3"
    stored = stored_run(path, run)
    task = stored.tasks[0]
    assert task.draft_id is not None
    offline = await (
        await dk.Client(
            actor="editor", config=dk.ClientConfiguration(base_dir=tmp_path)
        ).get_project(name="recruitment")
    ).get_model(name="locators")
    before = snapshot_rows(path)
    with pytest.raises(dk.StaleStateError, match="admission"):
        _ = await offline.propose_alignment(discovery_id=task.draft_id, idempotency_key="source")
    assert snapshot_rows(path) == before
    (admission,) = stored.admissions
    assert admission.frame.draft_id == run.discovery_id
    assert admission.frame.issued[0].revision_id == source.revision_id
    cases = (await offline.list_review_cases(reconciliation_id=run.reconciliation_id)).items
    assert {item.definitions[0].id for item in cases} == {
        d for _, d in admission.identity.definitions
    }
    expected = await offline.get_alignment(alignment_id=run.reconciliation_id)
    for _ in range(2):
        assert (
            await offline.propose_alignment(
                discovery_id=run.discovery_id, idempotency_key="recover"
            )
            == expected
        )
    assert [r.provider_stage for r in gateway.requests] == [
        "schema-compact-draft",
        "schema-compact-repair",
    ]
    assert (await offline.list_definitions()).items == ()
    with closing(sqlite3.connect(database=path)) as conn, conn:
        changed = replace(stored, admissions=())
        _ = conn.execute(
            "UPDATE dk_discovery_run SET content=? WHERE id=?",
            (RecordCodec.encode(value=changed), run.id.value),
        )
    before = snapshot_rows(path)
    for key in ("recover", "fresh"):
        with pytest.raises(dk.StaleStateError, match="admission"):
            _ = await offline.propose_alignment(discovery_id=run.discovery_id, idempotency_key=key)
        assert snapshot_rows(path) == before
    assert await offline.get_alignment(alignment_id=run.reconciliation_id) == expected
    assert (await offline.list_review_cases(reconciliation_id=run.reconciliation_id)).items == cases


async def test_withdrawal_survives_takeover_and_lost_stop_reply(tmp_path: Path) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    result = await model.discover(sources=[source], idempotency_key="stop")
    assert result.discovery_id is not None
    assert result.reconciliation_id is not None
    path = tmp_path / ".domain-kernel/state.sqlite3"
    resources = SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
    run = stored_run(path, result)
    (admission,) = run.admissions
    frame = admission.frame
    initial = ExecutionAuthority.inspect(run=run, frame=frame)
    assert initial.state == "granted"
    expected = await model.get_alignment(alignment_id=result.reconciliation_id)
    async with resources() as tx, tx.begin():
        withdrawal = await ExecutionAuthority.withdraw(
            transaction=tx, run=run, frame=frame, grant=initial
        )
    assert ExecutionAuthority.inspect(run=withdrawal, frame=frame).state == "withdrawn"
    pending = (await model.get_discovery_run(run_id=result.id)).recovery
    assert pending[0].next_action is dk.RecoveryAction.STOP_RUN
    assert "unconfirmed" in pending[0].explanation
    before = snapshot_rows(path)
    with pytest.raises(dk.StaleStateError, match="unconfirmed"):
        _ = await model.propose_alignment(discovery_id=result.discovery_id, idempotency_key="new")
    assert snapshot_rows(path) == before
    assert await model.get_alignment(alignment_id=result.reconciliation_id) == expected
    current = await confirm_after_takeover(path=path, withdrawal=withdrawal, frame=frame)
    stopped = stored_run(path, result)
    assert stopped.admissions == run.admissions
    stop = ExecutionAuthority.inspect(run=stopped, frame=frame)
    assert stop.state == "stopped"
    confirmed = (await model.get_discovery_history(run_id=result.id)).recovery
    assert confirmed[0].next_action is dk.RecoveryAction.STOP_RUN
    assert "continuation" in confirmed[0].explanation
    before = snapshot_rows(path)
    async with resources() as tx, tx.begin():
        assert (
            await ExecutionAuthority.confirm(transaction=tx, frame=frame, owner=current) == stopped
        )
    with pytest.raises(dk.StaleStateError, match="continuation"):
        _ = await model.propose_alignment(discovery_id=result.discovery_id)
    assert snapshot_rows(path) == before
    with pytest.raises(dk.StaleStateError):
        async with resources() as tx, tx.begin():
            _ = await ExecutionAuthority.continue_work(
                transaction=tx, run=stopped, frame=frame, stop=initial, authorization="continue"
            )
    async with resources() as tx, tx.begin():
        continued = await ExecutionAuthority.continue_work(
            transaction=tx, run=stopped, frame=frame, stop=stop, authorization="continue"
        )
    assert tuple(item.state for item in continued.execution) == (
        "granted",
        "withdrawn",
        "stopped",
        "continued",
    )
    assert await model.propose_alignment(discovery_id=result.discovery_id) == expected
    assert stored_run(path, result).admissions == run.admissions
    assert [r.provider_stage for r in gateway.requests] == [
        "schema-compact-draft",
        "schema-compact-repair",
    ]


@pytest.mark.parametrize("withdraw", [False, True])
async def test_seal_survives_cancelled_commit(tmp_path: Path, *, withdraw: bool) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    admit = AdmissionService.admit

    async def cancel(
        *,
        transaction: Transaction,
        owner: _Worker,
        draft: dk.DiscoveryDraft,
        invocation: Invocation,
    ) -> DiscoveryRun:
        _ = await admit(transaction=transaction, owner=owner, draft=draft, invocation=invocation)
        raise asyncio.CancelledError

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AdmissionService, "admit", staticmethod(cancel))
        with pytest.raises(asyncio.CancelledError):
            _ = await model.discover(sources=[source], idempotency_key="capture")
    (interrupted,) = (await model.list_discovery_runs()).items
    path = tmp_path / ".domain-kernel/state.sqlite3"
    run = stored_run(path, interrupted)
    assert run.sealed is not None
    original = run.sealed
    assert not run.admissions
    assert not (await model.list_review_cases()).items
    with closing(sqlite3.connect(database=path)) as conn:
        assert conn.execute(
            "SELECT result FROM dk_extraction WHERE identity=?", (original.draft.id.value,)
        ).fetchall() == [(None,)]
    if withdraw:
        resources = SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
        frame = original.frame
        grant = ExecutionAuthority.inspect(run=run, frame=frame)
        async with resources() as tx, tx.begin():
            withdrawn = await ExecutionAuthority.withdraw(
                transaction=tx, run=run, frame=frame, grant=grant
            )
        _ = await confirm_after_takeover(path=path, withdrawal=withdrawn, frame=frame)
        blocked = await model.resume_discovery(run_id=interrupted.id)
        assert not blocked.discovery_id
        stopped = stored_run(path, interrupted)
        assert not stopped.admissions
        assert stopped.sealed == original
        stop = ExecutionAuthority.inspect(run=stopped, frame=frame)
        async with resources() as tx, tx.begin():
            _ = await ExecutionAuthority.continue_work(
                transaction=tx, run=stopped, frame=frame, stop=stop, authorization="fresh"
            )
    recovered = await model.resume_discovery(run_id=interrupted.id)
    assert recovered.discovery_id == original.draft.id
    terminal = stored_run(path, recovered)
    (admission,) = terminal.admissions
    assert admission.frame == original.frame
    assert terminal.sealed is None
    assert [r.provider_stage for r in gateway.requests] == [
        "schema-compact-draft",
        "schema-compact-repair",
    ]
    assert len((await model.list_review_cases()).items) == 1


@pytest.mark.parametrize("admitted", [False, True])
async def test_repeated_discovery_respects_revoked_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, admitted: bool
) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)

    async def interrupt(*_args: object, **_kwargs: object) -> Never:
        raise OSError("worker interrupted")

    with monkeypatch.context() as patch:
        if admitted:
            patch.setattr(dk.Model, "_align", interrupt)
        else:
            patch.setattr(AdmissionService, "admit", staticmethod(interrupt))
        with pytest.raises(OSError, match="worker interrupted"):
            _ = await model.discover(sources=[source], idempotency_key="single")

    (run,) = (await model.list_discovery_runs()).items
    path = tmp_path / ".domain-kernel/state.sqlite3"
    saved = stored_run(path, run)
    assert bool(saved.admissions) == admitted
    assert (saved.sealed is not None) != admitted
    sends = len(gateway.requests)

    class DenyProcessing:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return not (
                access.action is dk.DataAction.PROCESS
                and access.category is dk.DataCategory.MODEL_REQUEST
            )

    client = dk.Client(
        actor="editor",
        config=dk.ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(gateway)),
        integrations=dk.ClientIntegrations(data_authority=DenyProcessing()),
    )
    other = await (await client.get_project(name="recruitment")).get_model(name="locators")
    (step,) = (await other.get_discovery_history(run_id=run.id)).recovery
    assert step.next_action is dk.RecoveryAction.STOP_RUN
    with pytest.raises(dk.DispatchDeniedError, match="processing permission"):
        _ = await other.discover(sources=[source], idempotency_key="single")
    with pytest.raises(dk.DispatchDeniedError, match="processing permission"):
        _ = await other.resume_discovery(run_id=run.id)
    assert stored_run(path, run) == saved
    assert not (await model.list_review_cases(run_id=run.id)).items
    finished = await model.discover(sources=[source], idempotency_key="single")
    assert finished.reconciliation_id is not None
    assert len(gateway.requests) == sends
