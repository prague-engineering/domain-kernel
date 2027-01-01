"""Exercise the sole coordinated handoff and the public reconciliation guard."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel._database import SQLiteSettings, SQLiteUnitOfWorkFactory
from domain_kernel.discovery.application.guidance_access import GuidanceAccess
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.discovery.application.state import execution_clock
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from tests.support.discovery.admission import confirm_after_takeover, snapshot_rows, stored_run
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.restoration import restored
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Never

    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame
    from domain_kernel.maintenance.contracts import RestoredHold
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
    if admitted:
        with pytest.raises(dk.DispatchDeniedError, match="processing permission"):
            _ = await other.propose_alignment(discovery_id=saved.admissions[0].frame.draft_id)
    assert stored_run(path, run) == saved
    assert not (await model.list_review_cases(run_id=run.id)).items
    finished = await model.discover(sources=[source], idempotency_key="single")
    assert finished.reconciliation_id is not None
    assert len(gateway.requests) == sends


@pytest.mark.parametrize("admitted", [False, True])
async def test_restored_seal_and_alignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, admitted: bool
) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    path = tmp_path / ".domain-kernel/state.sqlite3"
    active: RestoredHold | None = None
    admit = AdmissionService.admit

    async def restore(_self: runs.SqlAlchemyDiscoveryRuns) -> RestoredHold | None:
        return active

    async def interrupt(
        *,
        transaction: Transaction,
        owner: _Worker,
        draft: dk.DiscoveryDraft,
        invocation: Invocation,
    ) -> tuple[DiscoveryRun, dk.DiscoveryDraft]:
        nonlocal active
        assert owner.run.sealed
        assert stored_run(path, owner.run.snapshot).sealed == owner.run.sealed
        ledger = owner.run.ledger
        assert ledger
        clearance = restored(
            actor=owner.run.actor, intent=ledger.intent, policy=ledger.profile.identity
        )
        if not admitted:
            active = replace(clearance, receipt=None)
        result = await admit(
            transaction=transaction, owner=owner, draft=draft, invocation=invocation
        )
        active = replace(clearance, receipt=None)
        return result

    monkeypatch.setattr(runs.SqlAlchemyDiscoveryRuns, "restoration", restore)
    with monkeypatch.context() as patch:
        patch.setattr(AdmissionService, "admit", staticmethod(interrupt))
        run = await model.discover(sources=[source], idempotency_key="held")
    saved = stored_run(path, run)
    assert bool(saved.admissions) == admitted
    assert (saved.sealed is not None) != admitted
    assert run.failures[0].code == "dispatch_denied"
    assert not (await model.list_review_cases()).items
    assert saved.ledger
    clearance = restored(
        actor=saved.actor, intent=saved.ledger.intent, policy=saved.ledger.profile.identity
    )
    offline = await (
        await dk.Client(
            actor="editor", config=dk.ClientConfiguration(base_dir=tmp_path)
        ).get_project(name="recruitment")
    ).get_model(name="locators")
    await _verify_held_work(path, offline, saved)
    active = replace(clearance, version=3)
    blocked = await model.resume_discovery(run_id=run.id)
    assert blocked.failures[0].code == "dispatch_denied"
    held = stored_run(path, run)
    assert held.sealed == saved.sealed
    assert held.admissions == saved.admissions
    assert not (await offline.list_review_cases()).items
    active = clearance
    done = await model.resume_discovery(run_id=run.id)
    assert done.discovery_id
    (admission,) = stored_run(path, run).admissions
    assert admission.frame == (saved.sealed.frame if saved.sealed else saved.admissions[0].frame)
    if admitted:
        assert (admission,) == saved.admissions
    alignment = await model.propose_alignment(
        discovery_id=done.discovery_id, idempotency_key="reuse"
    )
    (case,) = (await model.list_review_cases()).items
    assert case.status is dk.CaseStatus.PENDING
    active = replace(clearance, snapshot="other")
    await _held_reads(path, offline, done, alignment, case)
    assert [r.provider_stage for r in gateway.requests] == [
        "schema-compact-draft",
        "schema-compact-repair",
    ]


async def _verify_held_work(path: Path, offline: dk.Model, saved: DiscoveryRun) -> None:
    assert (await offline.get_discovery_history(run_id=saved.snapshot.id)).recovery[
        0
    ].next_action is dk.RecoveryAction.STOP_RUN
    if saved.sealed:
        _verify_sealed_draft(path, saved)
    else:
        with pytest.raises(dk.DispatchDeniedError, match="restored"):
            _ = await offline.propose_alignment(discovery_id=saved.admissions[0].frame.draft_id)


async def _held_reads(
    path: Path,
    offline: dk.Model,
    done: dk.DiscoveryResult,
    alignment: dk.Alignment,
    case: dk.ReviewCase,
) -> None:
    assert done.discovery_id
    assert done.reconciliation_id
    before = snapshot_rows(path)
    assert (
        await offline.get_discovery_run(run_id=done.id)
    ).reconciliation_id == done.reconciliation_id
    assert (await offline.get_discovery_history(run_id=done.id)).invocations
    assert await offline.get_alignment(alignment_id=done.reconciliation_id) == alignment
    assert (await offline.list_review_cases()).items == (case,)
    for key in ("reuse", "fresh"):
        with pytest.raises(dk.DispatchDeniedError, match="restored"):
            _ = await offline.propose_alignment(discovery_id=done.discovery_id, idempotency_key=key)
    assert snapshot_rows(path) == before


@pytest.mark.parametrize(
    "reason",
    ["permission", "deadline", "alignment", "second", "lease", "cancelled", "expired", "pending"],
)
async def test_matching_clearance_cannot_override_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr(SQLiteUnitOfWorkFactory, "_utc_now", staticmethod(lambda: now))
    model, source = await create_discovery_workspace(path=tmp_path, gateway=V23Gateway())
    path = tmp_path / ".domain-kernel/state.sqlite3"
    sealed = reason in {"permission", "deadline", "lease"}

    async def interrupt(*_args: object, **_kwargs: object) -> Never:
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        if sealed:
            patch.setattr(AdmissionService, "admit", staticmethod(interrupt))
        else:
            patch.setattr(dk.Model, "_align", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            _ = await model.discover(sources=[source])
    (run,) = (await model.list_discovery_runs()).items
    saved = stored_run(path, run)
    ledger = saved.ledger
    assert ledger
    assert ledger.budget
    clearance = restored(actor=saved.actor, intent=ledger.intent, policy=ledger.profile.identity)

    async def restore(_self: runs.SqlAlchemyDiscoveryRuns) -> RestoredHold:
        return clearance

    monkeypatch.setattr(runs.SqlAlchemyDiscoveryRuns, "restoration", restore)
    pins = AdmissionService.pins
    tick = 0.0
    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)

    calls = 0
    second_check = 2

    def expire(_self: GuidanceAccess, _reference: str) -> bool:
        nonlocal now
        now += timedelta(minutes=2)
        return True

    def revoked(_self: GuidanceAccess, _reference: str) -> bool:
        return False

    async def validate(
        *, transaction: Transaction, draft: dk.DiscoveryDraft, frame: AdmissionFrame
    ) -> None:
        nonlocal tick, calls
        calls += 1
        await pins(transaction=transaction, draft=draft, frame=frame)
        if reason in {"permission", "alignment", "lease"} or (
            reason == "second" and calls == second_check
        ):
            monkeypatch.setattr(
                GuidanceAccess, "may_process", expire if reason == "lease" else revoked
            )
        if reason == "deadline":
            tick = 2400.0

    monkeypatch.setattr(AdmissionService, "pins", staticmethod(validate))
    if sealed:
        await _refuse_seal(path, model, saved, reason)
    else:
        await _refuse_alignment(path, model, saved, reason)
    assert not (await model.list_review_cases()).items


async def _refuse_seal(path: Path, model: dk.Model, saved: DiscoveryRun, reason: str) -> None:
    assert saved.sealed
    if reason == "lease":
        with pytest.raises(dk.StaleStateError):
            _ = await model.resume_discovery(run_id=saved.snapshot.id)
    else:
        refused = await model.resume_discovery(run_id=saved.snapshot.id)
        assert refused.failures[0].code == "dispatch_denied"
    current = stored_run(path, saved.snapshot)
    assert current.sealed == saved.sealed
    assert not current.admissions
    _verify_sealed_draft(path, saved)


async def _refuse_alignment(path: Path, model: dk.Model, saved: DiscoveryRun, reason: str) -> None:
    ledger = saved.ledger
    assert ledger
    assert ledger.budget
    state = saved.snapshot
    with closing(sqlite3.connect(database=path)) as conn, conn:
        if reason == "pending":
            _ = conn.execute(
                """INSERT INTO dk_operation (project_id, model_key, operation, request_key,
                request_hash) VALUES (?, ?, 'pending_model_dispatch', ?, ?)""",
                (
                    state.scope.project_id.value,
                    state.scope.model_id.value,
                    ledger.index[0].requests[0].id,
                    "sha256:" + "a" * 64,
                ),
            )
        if reason == "cancelled":
            saved = replace(saved, snapshot=replace(state, status=dk.RunStatus.CANCELLED))
        if reason == "expired":
            budget = replace(ledger.budget, run=replace(ledger.budget.run, remaining=0.0))
            saved = replace(saved, ledger=replace(ledger, budget=budget))
        _ = conn.execute(
            "UPDATE dk_discovery_run SET content=? WHERE id=?",
            (RecordCodec.encode(value=saved), state.id.value),
        )
    before = snapshot_rows(path)
    with pytest.raises((dk.StaleStateError, dk.DispatchDeniedError)):
        _ = await model.propose_alignment(discovery_id=saved.admissions[0].frame.draft_id)
    assert snapshot_rows(path) == before


def _verify_sealed_draft(path: Path, saved: DiscoveryRun) -> None:
    assert saved.sealed
    with closing(sqlite3.connect(database=path)) as conn:
        assert conn.execute(
            "SELECT result FROM dk_extraction WHERE identity=?", (saved.sealed.draft.id.value,)
        ).fetchall() == [(None,)]


@pytest.mark.parametrize("key", ["reuse", "fresh"])
async def test_direct_deadline_after_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    model, source = await create_discovery_workspace(path=tmp_path, gateway=V23Gateway())
    done = await model.discover(sources=[source])
    assert done.discovery_id
    _ = await model.propose_alignment(discovery_id=done.discovery_id, idempotency_key="reuse")
    path = tmp_path / ".domain-kernel/state.sqlite3"
    before = snapshot_rows(path)
    now = datetime.now(UTC)
    monkeypatch.setattr(execution_clock.ExecutionClock, "utc_now", staticmethod(lambda: now))
    calls = 0
    second_check = 2

    def expire(_self: GuidanceAccess, _reference: str) -> bool:
        nonlocal now, calls
        calls += 1
        if calls == second_check:
            now += timedelta(days=1)
        return True

    monkeypatch.setattr(GuidanceAccess, "may_process", expire)
    with pytest.raises(dk.DispatchDeniedError, match="expired"):
        _ = await model.propose_alignment(discovery_id=done.discovery_id, idempotency_key=key)
    assert snapshot_rows(path) == before


@pytest.mark.parametrize("existing", [False, True])
async def test_direct_claim_expires_during_final_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, existing: bool
) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr(SQLiteUnitOfWorkFactory, "_utc_now", staticmethod(lambda: now))
    model, source = await create_discovery_workspace(path=tmp_path, gateway=V23Gateway())

    async def interrupt(*_args: object, **_kwargs: object) -> Never:
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(dk.Model, "_align", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            _ = await model.discover(sources=[source])
    (run,) = (await model.list_discovery_runs()).items
    path = tmp_path / ".domain-kernel/state.sqlite3"
    draft = stored_run(path, run).admissions[0].frame.draft_id
    if existing:
        _ = await model.propose_alignment(discovery_id=draft)
    before = snapshot_rows(path)
    calls = 0
    final_check = 3 if existing else 4

    def expire(_self: GuidanceAccess, _reference: str) -> bool:
        nonlocal now, calls
        calls += 1
        if calls == final_check:
            now += timedelta(seconds=61)
        return True

    monkeypatch.setattr(GuidanceAccess, "may_process", expire)
    with pytest.raises(dk.StaleStateError):
        _ = await model.propose_alignment(discovery_id=draft, idempotency_key="fresh")
    assert calls == final_check
    assert snapshot_rows(path) == before
