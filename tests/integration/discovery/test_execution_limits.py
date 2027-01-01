"""Count sends outside the SDK and compare durable release evidence through new clients."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from sqlalchemy.ext.asyncio import AsyncSession

import domain_kernel as dk
from domain_kernel._database import SQLiteUnitOfWorkFactory
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.services.execution_writer import ExecutionWriter
from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
from domain_kernel.discovery.application.state import execution_clock
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from tests.support.discovery.admission import stored_run
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.restoration import restored
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.maintenance.contracts import RestoredHold
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


class Receiver:
    """Hold only the first call until the independent observer sees the committed attempt."""

    discovery_profile: str | None = None
    processing_revoked: bool = False
    supports_schema_discovery: bool = True

    def __init__(self) -> None:
        """Create a fresh barrier and a separate send counter."""
        self.accepted: asyncio.Event = asyncio.Event()
        self.release: asyncio.Event = asyncio.Event()
        self.sends: list[dk.ModelRequest] = []
        self.reader: V23Gateway = V23Gateway()

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        """Simulate a timeout only after the observer sees the handoff."""
        self.sends.append(request)
        if len(self.sends) == 1:
            self.accepted.set()
            _ = await self.release.wait()
            raise TimeoutError
        return await self.reader.generate(request=request)


async def reopen(config: dk.ClientConfiguration, gateway: dk.ModelGateway) -> dk.Model:
    bound = config.model_copy(update={"model_gateway": fixture_gateway(gateway)})
    client = dk.Client(actor="editor", config=bound)
    return await (await client.get_project(name="recruitment")).get_model(name="locators")


@pytest.mark.parametrize("maximum", [1, 2])
async def test_timed_out_handoff_requires_one_exact_decision(
    tmp_path: Path, database_backend: DatabaseBackend, maximum: int
) -> None:
    receiver = Receiver()
    config = database_backend.config.model_copy(
        update={"inference": dk.InferencePolicy(max_calls_per_run=maximum)}
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    other, result = await _observe_handoff(model, source, receiver, config)
    run = await other.get_discovery_run(run_id=result.id)
    (step,) = run.recovery
    assert step.duplicate_risk is dk.DuplicateRisk.POSSIBLE
    plan = step.repeat_plan
    assert plan is not None
    original = await other.get_discovery_history(run_id=result.id)
    (previous,) = original.invocations[0].requests[0].attempts
    assert previous.uncertain
    assert previous.outcome == "timeout"
    assert not previous.slot_active
    assert previous.handoff == "observed"
    choice = dk.RecoveryDecision(disposition=dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK)
    if maximum == 1:
        assert step.next_action is dk.RecoveryAction.STOP_RUN
        with pytest.raises(dk.StaleStateError):
            _ = await other.record_recovery_decision(
                plan=plan, decision=choice, idempotency_key="spent"
            )
        _ = await other.resume_discovery(run_id=run.id)
        assert len(receiver.sends) == 1
        return
    assert step.next_action is dk.RecoveryAction.CHECK_PREVIOUS_ATTEMPT
    with pytest.raises(dk.StaleStateError):
        _ = await other.record_recovery_decision(
            plan=replace(plan, planned_attempt_id="other"), decision=choice, idempotency_key="wrong"
        )
    receipt = await other.record_recovery_decision(
        plan=plan, decision=choice, idempotency_key="repeat"
    )
    assert (
        await model.record_recovery_decision(plan=plan, decision=choice, idempotency_key="repeat")
        == receipt
    )
    for client in (model, other):
        report = await client.get_discovery_run(run_id=result.id)
        assert report.recovery_decisions == (receipt,)
        assert report.recovery[0].repeat_plan == replace(plan, version=report.version)
        assert report.recovery[0].next_action is dk.RecoveryAction.RETRY_WITHIN_POLICY
        assert not receipt.consumed
        assert report.limits is not None
        assert report.limits["inference.max_calls_per_run"].remaining == 1
    assert len(receiver.sends) == 1
    _ = await asyncio.gather(
        model.resume_discovery(run_id=result.id), other.resume_discovery(run_id=result.id)
    )
    final = await other.get_discovery_history(run_id=result.id)
    assert len(receiver.sends) == maximum
    old, new = final.invocations[0].requests[0].attempts
    assert old == previous
    assert new.predecessor_id == old.id
    assert receiver.sends[-1].request_id == new.id == plan.planned_attempt_id
    assert final.recovery_decisions == (replace(receipt, consumed=True),)
    assert final.limits is not None
    assert final.limits["inference.max_calls_per_run"].remaining == 0


@pytest.mark.parametrize("clock", ["stage", "run"])
async def test_reopen_does_not_restore_monotonic_spending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: str
) -> None:
    now = datetime(2026, 12, 30, tzinfo=UTC)
    tick = 0.0
    monkeypatch.setattr(execution_clock.ExecutionClock, "utc_now", lambda: now)
    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    receiver = Receiver()
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        inference=dk.InferencePolicy(
            run_timeout_seconds=60 if clock == "run" else None,
            stage_timeout_seconds=60 if clock == "stage" else None,
        ),
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    job = asyncio.create_task(model.discover(sources=[source]))
    async with asyncio.timeout(30):
        _ = await receiver.accepted.wait()
        tick += 55
        now += timedelta(seconds=20)
        receiver.release.set()
        result = await job
    tick = 0.0
    other = await reopen(config, receiver)
    report = await other.get_discovery_run(run_id=result.id)
    assert report.limits is not None
    path = f"inference.{clock}_timeout_seconds"
    assert report.limits[path].remaining == 60 - 55
    now += timedelta(seconds=5)
    expired = await other.get_discovery_run(run_id=result.id)
    assert expired.limits is not None
    assert expired.limits[path].remaining == 0
    assert expired.recovery[0].next_action is dk.RecoveryAction.STOP_RUN
    _ = await other.resume_discovery(run_id=result.id)
    assert len(receiver.sends) == 1


@pytest.mark.parametrize(
    "disposition",
    [dk.RecoveryDisposition.VERIFIED_NO_EFFECT, dk.RecoveryDisposition.VERIFIED_RESPONSE],
)
async def test_refusal_then_verified_resolution(
    tmp_path: Path, disposition: dk.RecoveryDisposition
) -> None:
    receiver = Receiver()
    receiver.release.set()
    config = dk.ClientConfiguration(base_dir=tmp_path)
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    run = await model.discover(sources=[source])
    other = await reopen(config, receiver)
    step = (await other.get_discovery_run(run_id=run.id)).recovery[0]
    plan = step.repeat_plan
    assert plan is not None
    refusal = await other.record_recovery_decision(
        plan=plan,
        decision=dk.RecoveryDecision(disposition=dk.RecoveryDisposition.REFUSE),
        idempotency_key="refuse",
    )
    stopped = await model.get_discovery_run(run_id=run.id)
    assert stopped.recovery[0].next_action is dk.RecoveryAction.STOP_RUN
    _ = await model.resume_discovery(run_id=run.id)
    assert len(receiver.sends) == 1
    current = await other.get_discovery_run(run_id=run.id)
    fresh = current.recovery[0].repeat_plan
    assert fresh
    assert fresh != plan
    supplied = None
    if disposition is dk.RecoveryDisposition.VERIFIED_RESPONSE:
        answer = await V23Gateway().generate(request=receiver.sends[0])
        supplied = dk.VerifiedResponse(
            request_id=fresh.request_id,
            attempt_id=fresh.previous_attempt_id,
            response=answer,
            digest=dk.VerifiedResponse.fingerprint(
                request_id=fresh.request_id, attempt_id=fresh.previous_attempt_id, response=answer
            ),
        )
        for bad in (
            replace(supplied, request_id="another"),
            replace(supplied, response=replace(answer, output_json="{}")),
        ):
            with pytest.raises(ValueError, match="intact"):
                _ = await other.record_recovery_decision(
                    plan=fresh,
                    decision=dk.RecoveryDecision(disposition=disposition, verified_response=bad),
                    idempotency_key="bad",
                )
        assert (await model.get_discovery_run(run_id=run.id)).recovery_decisions == (refusal,)
    receipt = await other.record_recovery_decision(
        plan=fresh,
        decision=dk.RecoveryDecision(disposition=disposition, verified_response=supplied),
        idempotency_key="resolve",
    )
    assert receipt.actor == "editor"
    advice = (await model.get_discovery_run(run_id=run.id)).recovery[0]
    assert advice.next_action is (
        dk.RecoveryAction.USE_SAVED_REPLY if supplied else dk.RecoveryAction.RETRY_WITHIN_POLICY
    )
    resumed = await model.resume_discovery(run_id=run.id, verified_response=supplied)
    history = await other.get_discovery_history(run_id=run.id)
    assert resumed.discovery_id is not None, resumed.failures
    assert history.recovery_decisions == (refusal, replace(receipt, consumed=True))
    assert history.invocations[0].requests[0].attempts[0].uncertain
    assert sum(r.provider_stage == "schema-compact-draft" for r in receiver.sends) == (
        1 if supplied else 2
    )


@pytest.mark.parametrize("journaled", [False, True])
async def test_external_timeout_precedes_active_sdk_deadlines(
    tmp_path: Path, database_backend: DatabaseBackend, *, journaled: bool
) -> None:
    sent: list[dk.ModelRequest] = []

    class Host:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            sent.append(request)
            async with asyncio.timeout(0.025):
                _ = await asyncio.Event().wait()
            raise AssertionError("Expected the independent host timer to expire.")

    policy = dk.InferencePolicy(
        call_timeout_seconds=300, stage_timeout_seconds=600, run_timeout_seconds=2400
    )
    config = database_backend.config.model_copy(
        update={
            "inference": policy,
            "retention": dk.DataRetentionPolicy(model_responses=journaled),
        }
    )
    gateway = (
        dk.LocalReplayGateway(
            path=tmp_path / "private" / "replies.db",
            profile="external",
            gateway=Host(),
            retain_responses=True,
        )
        if journaled
        else Host()
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=gateway)
    result = await model.discover(sources=[source])
    other = await reopen(config, gateway)
    history = await other.get_discovery_history(run_id=result.id)
    (request,) = sent
    (attempt,) = history.invocations[0].requests[0].attempts
    assert request.timeout_seconds == policy.call_timeout_seconds
    assert attempt.timeout_seconds == request.timeout_seconds
    assert attempt.controlling_timeout == "inference.call_timeout_seconds"
    assert attempt.outcome == "timeout"
    assert attempt.uncertain
    assert history.limits
    assert history.limits["inference.max_calls_per_run"].used == 1
    assert history.recovery[0].next_action is dk.RecoveryAction.CHECK_PREVIOUS_ATTEMPT
    _ = await other.resume_discovery(run_id=result.id)
    assert sent == [request]
    assert attempt.diagnostic
    assert "gateway timeout" in attempt.diagnostic
    assert "seconds" not in attempt.diagnostic
    assert "Inspect recovery" in attempt.diagnostic


async def _expire_handoff(
    model: dk.Model,
    source: dk.SourceRevision,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    expected: float | None,
) -> dk.DiscoveryResult:
    """Expire the real SDK timer after entry. Only the untimed case needs a host failure."""
    if expected is None:
        receiver.release.set()
        return await model.discover(sources=[source])

    timers: list[asyncio.Timeout] = []
    timeout = asyncio.timeout

    def observe(delay: float | None) -> asyncio.Timeout:
        timer = timeout(delay)
        if delay == expected:
            timers.append(timer)
        return timer

    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "timeout", observe)
        async with timeout(15), asyncio.TaskGroup() as group:
            job = group.create_task(model.discover(sources=[source]))
            _ = await receiver.accepted.wait()
            handoff = timers[-1]
            handoff.reschedule(asyncio.get_running_loop().time())
        assert handoff.expired()
        return job.result()


@pytest.mark.parametrize("mask", range(8))
async def test_independent_clocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mask: int
) -> None:
    receiver = Receiver()
    now = datetime(2026, 12, 30, tzinfo=UTC)
    monkeypatch.setattr(execution_clock.ExecutionClock, "utc_now", lambda: now)
    monkeypatch.setattr(execution_clock, "monotonic", lambda: 0.0)
    call, stage, run = (
        x if mask & (1 << index) else None for index, x in enumerate((90.0, 60.0, 30.0))
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        inference=dk.InferencePolicy(
            call_timeout_seconds=call, stage_timeout_seconds=stage, run_timeout_seconds=run
        ),
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    standalone = dk.inspect_limits(operation=model.extract_proposals)
    assert standalone.stage_timeout.state is dk.LimitState.INAPPLICABLE
    assert standalone.run_timeout.state is dk.LimitState.INAPPLICABLE
    assert standalone.call_timeout.effective == call
    assert standalone["inference.max_calls_per_run"].state is dk.LimitState.INAPPLICABLE
    configured = dk.inspect_limits(operation=model.discover)
    assert configured == dk.inspect_limits(operation=model.resume_discovery)
    assert not receiver.sends
    expected = run or stage or call
    result = await _expire_handoff(model, source, receiver, monkeypatch, expected)
    assert configured.call_timeout.effective == expected
    (request,) = receiver.sends
    assert request.timeout_seconds == expected
    other = await reopen(config, receiver)
    history = await other.get_discovery_history(run_id=result.id)
    assert history.limits
    assert history.limits["discovery.call_timeout"].effective == expected
    attempt = history.invocations[0].requests[0].attempts[0]
    assert attempt.timeout_seconds == expected
    assert attempt.outcome == "timeout"
    assert attempt.uncertain
    assert attempt.diagnostic
    if expected is None:
        assert "gateway" in attempt.diagnostic
        assert "seconds" not in attempt.diagnostic
        now += timedelta(days=1)
    else:
        assert f"{expected:g} seconds" in attempt.diagnostic
        setting = "run" if run else "stage" if stage else "call"
        assert f"inference.{setting}_timeout_seconds" in attempt.diagnostic
    _ = await other.resume_discovery(run_id=result.id)
    assert len(receiver.sends) == 1


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("omitted", 100), ("one", 1), ("explicit", 100), ("larger", 150), ("uncapped", 100)],
)
async def test_inclusive_call_boundary(tmp_path: Path, mode: str, expected: int) -> None:
    class Transport:
        supports_schema_discovery: bool = True
        entries: int = 0

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            self.entries += 1
            assert request.timeout_seconds is None
            # Explicit, safe no-send refusal. Stop at 100 on the uncapped path to reopen.
            raise dk.DispatchDeniedError(
                message="declined", retryable=mode != "uncapped" or self.entries < expected
            )

    gateway = Transport()
    policy = dk.InferencePolicy.model_validate(
        {
            "max_attempts": 151,
            "stage_timeout_seconds": None,
            "run_timeout_seconds": None,
            "call_timeout_seconds": None,
            **(
                {}
                if mode == "omitted"
                else {"max_calls_per_run": None if mode == "uncapped" else expected}
            ),
        }
    )
    config = dk.ClientConfiguration(base_dir=tmp_path, inference=policy)
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=gateway)
    result = await model.discover(sources=[source])
    assert gateway.entries == expected, result.failures
    other = await reopen(config, gateway)
    history = await other.get_discovery_history(run_id=result.id)
    assert history.limits
    limit = history.limits["inference.max_calls_per_run"]
    assert limit.used == expected
    assert limit.origin is (dk.LimitOrigin.DEFAULT if mode == "omitted" else dk.LimitOrigin.PYTHON)
    assert len(history.invocations[0].requests[0].attempts) == expected
    if mode == "uncapped":
        assert "No call limit" in limit.explanation
        assert limit.remaining is None
        _ = await other.resume_discovery(run_id=result.id)
        final = await model.get_discovery_run(run_id=result.id)
        assert final.limits
        assert final.limits["inference.max_calls_per_run"].used == gateway.entries == expected + 1
    else:
        assert limit.remaining == 0
        assert limit.state is dk.LimitState.EXHAUSTED
        assert history.recovery[0].next_action is dk.RecoveryAction.STOP_RUN
        raised = await reopen(
            config.model_copy(
                update={"inference": policy.model_copy(update={"max_calls_per_run": None})}
            ),
            gateway,
        )
        with pytest.raises(dk.StaleStateError):
            _ = await raised.resume_discovery(run_id=result.id)
        assert gateway.entries == expected


async def _observe_handoff(
    model: dk.Model, source: dk.SourceRevision, receiver: Receiver, config: dk.ClientConfiguration
) -> tuple[dk.Model, dk.DiscoveryResult]:
    task = asyncio.create_task(model.discover(sources=[source]))
    async with asyncio.timeout(30):
        _ = await receiver.accepted.wait()
        other = await reopen(config, receiver)
        (saved,) = (await other.list_discovery_runs()).items
        during = await other.get_discovery_history(run_id=saved.id)
        assert during.limits is not None
        assert during.limits["inference.max_calls_per_run"].used == 1
        assert during.invocations[0].requests[0].attempts[0].slot_active
        receiver.release.set()
        result = await task
    assert result.status is dk.RunStatus.FAILED
    assert len(receiver.sends) == 1
    return other, result


def _gateway_route(route: str, gateway: dk.ModelGateway, tmp_path: Path) -> dk.ModelGateway:
    if route == "replay":
        return dk.LocalReplayGateway(
            path=tmp_path / "private" / "replies.db",
            profile="controlled",
            gateway=gateway,
            retain_responses=True,
        )
    if route == "staged":
        return dk.LangGraphDiscoveryGateway(
            directory=tmp_path / "journal", gateway=gateway, profile="controlled"
        )
    return gateway


@pytest.mark.parametrize("route", ["direct", "replay", "staged"])
@pytest.mark.parametrize("condition", ["held", "decline-capability", "decline-profile"])
async def test_gateway_observations_through_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str, condition: str
) -> None:
    tick = 0.0
    entered: list[float] = []
    observed: list[str] = []
    check = ExecutionWriter.check_entry
    checks = 0
    final_check = 3

    class Host:
        @property
        def supports_schema_discovery(self) -> bool:
            if checks < final_check:
                return True
            observed.append("capability")
            return condition != "decline-capability"

        @property
        def discovery_profile(self) -> str:
            nonlocal tick
            if checks >= final_check:
                observed.append("profile")
                tick = 1.0
                if condition == "decline-profile":
                    raise OSError("PRIVATE-CONFIGURATION")
            return "stable"

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            assert request.request_id
            entered.append(tick)
            raise TimeoutError

    async def checkpoint(writer: ExecutionWriter, *, custom: bool = False) -> None:
        nonlocal checks
        await check(writer, custom=custom)
        checks += 1

    gateway = _gateway_route(route, Host(), tmp_path)
    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    monkeypatch.setattr(ExecutionWriter, "check_entry", checkpoint)
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    run = await model.discover(sources=[source])
    history = await model.get_discovery_history(run_id=run.id)
    assert "capability" in observed
    if condition != "decline-capability":
        assert "profile" in observed
    assert entered == ([1.0] if condition == "held" else [])
    (attempt,) = history.invocations[0].requests[0].attempts
    assert history.limits
    assert history.limits["inference.max_calls_per_run"].used == 1
    assert not attempt.slot_active
    if condition != "held":
        assert attempt.outcome == "denied"
        assert attempt.handoff == "not_sent"
        assert not attempt.uncertain
        assert attempt.diagnostic
        assert "PRIVATE-CONFIGURATION" not in repr(history)


@pytest.mark.parametrize("condition", ["capability", "profile", "refuse", "eligible"])
async def test_host_processing_through_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, condition: str
) -> None:
    receiver = Receiver()
    receiver.release.set()
    config = dk.ClientConfiguration(base_dir=tmp_path)
    _, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    tick = 0.0
    sampled = False
    expiry = 1.0
    check = ExecutionWriter.check_entry
    checks = 0
    final_check = 3

    def capability(_gateway: Receiver) -> bool:
        nonlocal sampled
        sampled = True
        return condition != "capability" or tick < expiry

    class Authority:
        def allows(self, *, access: dk.DataAccess) -> bool:
            nonlocal tick
            if sampled and access.action is dk.DataAction.PROCESS:
                tick = expiry
                if condition == "profile":
                    receiver.discovery_profile = "changed"
                return condition != "refuse"
            return True

    async def checkpoint(writer: ExecutionWriter, *, custom: bool = False) -> None:
        nonlocal checks
        await check(writer, custom=custom)
        checks += 1
        if checks == final_check:
            monkeypatch.setattr(Receiver, "supports_schema_discovery", property(capability))

    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    monkeypatch.setattr(ExecutionWriter, "check_entry", checkpoint)
    client = dk.Client(
        actor="editor",
        config=config.model_copy(update={"model_gateway": fixture_gateway(receiver)}),
        integrations=dk.ClientIntegrations(data_authority=Authority()),
    )
    model = await (await client.get_project(name="recruitment")).get_model(name="locators")
    run = await model.discover(sources=[source])
    history = await model.get_discovery_history(run_id=run.id)
    assert tick == expiry
    assert len(receiver.sends) == int(condition == "eligible")
    if condition != "eligible":
        (attempt,) = history.invocations[0].requests[0].attempts
        assert attempt.outcome == "denied"
        assert attempt.handoff == "not_sent"
        assert not attempt.uncertain
        assert not attempt.slot_active
        assert history.limits
        assert history.limits["inference.max_calls_per_run"].used == 1
        assert attempt.diagnostic
        assert {"capability": "capability", "profile": "policy", "refuse": "Authorize"}[
            condition
        ] in attempt.diagnostic


@pytest.mark.parametrize(
    "reason",
    [
        "cancel",
        "expire",
        "route",
        "callback-cancel",
        "callback-expire",
        "profile-revocation",
        "final-capability",
        "final-profile",
        "profile",
        "capability",
        "lookup",
    ],
)
async def test_last_check_keeps_charge_without_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    receiver = Receiver()
    receiver.release.set()
    config = dk.ClientConfiguration(base_dir=tmp_path)
    _, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    tick = 0.0
    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    committed = asyncio.Event()
    release = asyncio.Event()
    handoff = RequestRecorder.handoff

    class Authority:
        def allows(self, *, access: dk.DataAccess) -> bool:
            nonlocal tick
            if committed.is_set() and access.action is dk.DataAction.PROCESS:
                if reason == "callback-expire":
                    tick = 600.0
                if reason == "callback-cancel":
                    current = asyncio.current_task()
                    assert current
                    _ = current.cancel()
            return not (
                committed.is_set()
                and (reason == "route" or receiver.processing_revoked)
                and access.action is dk.DataAction.PROCESS
                and access.category is dk.DataCategory.MODEL_REQUEST
            )

    async def pause(self: RequestRecorder, *, request: dk.ModelRequest) -> dk.ModelRequest:
        committed.set()
        _ = await release.wait()
        return await handoff(self, request=request)

    _change_gateway_at_release(monkeypatch, receiver, reason)
    monkeypatch.setattr(RequestRecorder, "handoff", pause)
    client = dk.Client(
        actor="editor",
        config=config.model_copy(update={"model_gateway": fixture_gateway(receiver)}),
        integrations=dk.ClientIntegrations(data_authority=Authority()),
    )
    model = await (await client.get_project(name="recruitment")).get_model(name="locators")
    async with asyncio.timeout(30):
        task = asyncio.create_task(model.discover(sources=[source]))
        _ = await committed.wait()
        other = await reopen(config, receiver)
        (saved,) = (await other.list_discovery_runs()).items
        observed = await other.get_discovery_history(run_id=saved.id)
        assert observed.limits
        assert observed.limits["inference.max_concurrent_calls"].remaining == 0
        assert observed.limits["inference.max_calls_per_run"].used == 1
        receiver.discovery_profile = "changed" if reason == "profile" else None
        receiver.supports_schema_discovery = reason != "capability"
        if reason == "lookup":
            monkeypatch.setattr(Receiver, "supports_schema_discovery", property(_unavailable))
        if reason == "cancel":
            _ = task.cancel()
        else:
            if reason == "expire":
                tick = 600.0
            release.set()
        if reason.endswith("cancel"):
            with pytest.raises(asyncio.CancelledError):
                _ = await task
        else:
            _ = await task
    after = await other.get_discovery_history(run_id=saved.id)
    _verify_refusal(after, observed, receiver, reason)


def _change_gateway_at_release(
    monkeypatch: pytest.MonkeyPatch, receiver: Receiver, reason: str
) -> None:
    check = ExecutionWriter.check_entry
    checks = 0
    final_check = 3

    def profile(gateway: Receiver) -> None:
        gateway.processing_revoked = True

    async def checkpoint(self: ExecutionWriter, *, custom: bool = False) -> None:
        nonlocal checks
        await check(self, custom=custom)
        checks += 1
        if checks == final_check:
            if reason == "profile-revocation":
                monkeypatch.setattr(Receiver, "discovery_profile", property(profile))
            if reason == "final-capability":
                receiver.supports_schema_discovery = False
            if reason == "final-profile":
                receiver.discovery_profile = "changed"

    monkeypatch.setattr(ExecutionWriter, "check_entry", checkpoint)


def _unavailable(_self: Receiver) -> bool:
    raise OSError("PRIVATE-LOOKUP")


def _verify_refusal(
    after: dk.DiscoveryHistory, observed: dk.DiscoveryHistory, receiver: Receiver, reason: str
) -> None:
    (attempt,) = after.invocations[0].requests[0].attempts
    assert attempt.id == observed.invocations[0].requests[0].attempts[0].id
    assert not receiver.sends
    assert not attempt.slot_active
    assert attempt.handoff == "not_sent"
    assert not attempt.uncertain
    assert after.limits
    assert after.limits["inference.max_calls_per_run"].used == 1
    assert attempt.diagnostic
    assert "PRIVATE-LOOKUP" not in repr(after)
    assert {
        "lookup": "capability",
        "capability": "capability",
        "profile": "policy",
        "route": "Authorize",
        "profile-revocation": "Authorize",
        "expire": "expired",
        "cancel": "Cancelled",
    }[reason.removeprefix("callback-").removeprefix("final-")] in attempt.diagnostic
    if reason.endswith("cancel"):
        assert after.status is dk.RunStatus.CANCELLED
        assert after.recovery[0].next_action is dk.RecoveryAction.STOP_RUN


async def test_restored_hold_needs_both_dispositions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver = Receiver()
    receiver.release.set()
    config = dk.ClientConfiguration(
        base_dir=tmp_path, inference=dk.InferencePolicy(max_calls_per_run=2)
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    run = await model.discover(sources=[source])
    other = await reopen(config, receiver)
    history = await other.get_discovery_history(run_id=run.id)
    assert history.intent
    assert history.policy
    approved = restored(actor="editor", intent=history.intent, policy=history.policy)
    receipt = approved.receipt
    assert receipt
    plan = history.recovery[0].repeat_plan
    assert plan
    choice = dk.RecoveryDecision(disposition=dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK)
    active = approved

    async def restoration(_self: runs.SqlAlchemyDiscoveryRuns) -> RestoredHold:
        return active

    monkeypatch.setattr(runs.SqlAlchemyDiscoveryRuns, "restoration", restoration)
    assert approved.binding
    for held_copy in (
        restored(actor="other", intent=history.intent, policy=history.policy),
        restored(actor="editor", intent="other", policy=history.policy),
        restored(actor="editor", intent=history.intent, policy="other"),
        replace(approved, binding=replace(approved.binding, revision=2)),
        replace(approved, receipt=None),
        replace(approved, destination="other"),
        replace(approved, origin="other"),
        replace(approved, snapshot="other"),
        replace(approved, version=3),
        replace(
            approved,
            receipt=replace(receipt, decision=replace(receipt.decision, unknown="unresolved")),
        ),
        replace(
            approved, receipt=replace(receipt, decision=replace(receipt.decision, later="spent"))
        ),
    ):
        active = held_copy
        held = await other.get_discovery_run(run_id=run.id)
        assert held.recovery[0].next_action is dk.RecoveryAction.STOP_RUN
        with pytest.raises(dk.StaleStateError, match="restored"):
            _ = await model.record_recovery_decision(
                plan=plan, decision=choice, idempotency_key="replacement"
            )
        assert not held.recovery_decisions
        assert len(receiver.sends) == 1
    await _held_keyed_retry(model, source, receiver)
    active = approved
    authorization = await other.record_recovery_decision(
        plan=plan, decision=choice, idempotency_key="replacement"
    )
    active = replace(approved, applies=False)
    _ = await model.resume_discovery(run_id=run.id)
    blocked = await other.get_discovery_history(run_id=run.id)
    assert blocked.recovery_decisions == (authorization,)
    assert len(receiver.sends) == 1
    active = approved
    _ = await other.resume_discovery(run_id=run.id)
    final = await model.get_discovery_history(run_id=run.id)
    assert final.limits
    assert final.limits["inference.max_calls_per_run"].remaining == 0
    assert final.recovery_decisions == (replace(authorization, consumed=True),)
    assert receiver.sends[-1].request_id == plan.planned_attempt_id


@pytest.mark.parametrize("direction", ["backward", "unavailable", "utc_first"])
async def test_untrusted_or_elapsed_run_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    receiver = Receiver()
    anchor = datetime(2026, 12, 30, tzinfo=UTC)
    now: datetime | None = anchor
    monkeypatch.setattr(execution_clock.ExecutionClock, "utc_now", lambda: now)
    monkeypatch.setattr(execution_clock, "monotonic", lambda: 0.0)
    config = dk.ClientConfiguration(
        base_dir=tmp_path, inference=dk.InferencePolicy(run_timeout_seconds=60)
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    job = asyncio.create_task(model.discover(sources=[source]))
    async with asyncio.timeout(30):
        _ = await receiver.accepted.wait()
        if direction == "utc_first":
            now = anchor + timedelta(seconds=55)
        receiver.release.set()
        result = await job
    other = await reopen(config, receiver)
    if direction == "utc_first":
        inspected = await other.get_discovery_history(run_id=result.id)
        assert inspected.limits
        assert inspected.limits.run_timeout.remaining == 60 - 55
        now = anchor + timedelta(seconds=60)
    else:
        now = None if direction == "unavailable" else anchor - timedelta(seconds=1)
    view = await other.get_discovery_run(run_id=result.id)
    assert view.limits
    assert view.limits.run_timeout.state is (
        dk.LimitState.EXHAUSTED if direction == "utc_first" else dk.LimitState.UNKNOWN
    )
    assert view.recovery[0].next_action is dk.RecoveryAction.STOP_RUN
    _ = await other.resume_discovery(run_id=result.id)
    assert len(receiver.sends) == 1


@pytest.mark.parametrize(("seconds", "expected"), [(120, 45), (300, 45), (30, 30), (None, 45)])
async def test_gateway_clock_matches_handoff_on_reopen(
    tmp_path: Path, seconds: int | None, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver = Receiver()
    gateway = dk.LangGraphDiscoveryGateway(
        directory=tmp_path / "journal",
        gateway=fixture_gateway(receiver),
        profile="controlled",
        stage_timeout_seconds=45.0,
        retain_responses=False,
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        inference=dk.InferencePolicy(
            call_timeout_seconds=seconds, stage_timeout_seconds=None, run_timeout_seconds=None
        ),
        model_gateway=gateway,
    )
    settings = dk.Client(config=config).inspect_configuration()
    assert settings.limits["discovery.call_timeout"].effective == expected
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=gateway)
    run = await _expire_handoff(model, source, receiver, monkeypatch, expected)
    other = await reopen(config, gateway)
    history = await other.get_discovery_history(run_id=run.id)
    (request,) = receiver.sends
    assert request.timeout_seconds == expected
    assert history.limits
    limit = history.limits["discovery.call_timeout"]
    assert limit.effective == expected
    (attempt,) = history.invocations[0].requests[0].attempts
    assert attempt.timeout_seconds == expected
    assert attempt.controlling_timeout in limit.controlling
    assert attempt.diagnostic
    assert ("gateway" if expected != seconds else "call_timeout_seconds") in attempt.diagnostic
    _ = await other.resume_discovery(run_id=run.id)
    assert len(receiver.sends) == 1


@pytest.mark.parametrize("committed", [False, True])
async def test_loss_on_either_side_of_decision_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    database_backend: DatabaseBackend,
    *,
    committed: bool,
) -> None:
    receiver = Receiver()
    receiver.release.set()
    config = database_backend.config
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    result = await model.discover(sources=[source])
    other = await reopen(config, receiver)
    plan = (await other.get_discovery_history(run_id=result.id)).recovery[0].repeat_plan
    assert plan
    choice = dk.RecoveryDecision(disposition=dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK)
    saving = False
    save = runs.SqlAlchemyDiscoveryRuns.save
    commit = AsyncSession.commit

    async def observe(
        self: runs.SqlAlchemyDiscoveryRuns, *, run: DiscoveryRun, expected_version: int
    ) -> None:
        nonlocal saving
        await save(self, run=run, expected_version=expected_version)
        saving = True

    async def interrupt(self: AsyncSession) -> None:
        if not saving or committed:
            await commit(self)
        if saving:
            raise OSError("Unconfirmed decision")

    with monkeypatch.context() as patch:
        patch.setattr(runs.SqlAlchemyDiscoveryRuns, "save", observe)
        patch.setattr(AsyncSession, "commit", interrupt)
        with pytest.raises(OSError, match="Unconfirmed decision"):
            _ = await model.record_recovery_decision(
                plan=plan, decision=choice, idempotency_key="depot"
            )
    recovered = await other.get_discovery_run(run_id=result.id)
    assert len(recovered.recovery_decisions) == int(committed)
    receipt = await other.record_recovery_decision(
        plan=plan, decision=choice, idempotency_key="depot"
    )
    if committed:
        assert recovered.recovery_decisions == (receipt,)
    with pytest.raises(dk.StaleStateError):
        _ = await other.record_recovery_decision(
            plan=plan, decision=choice, idempotency_key="stale"
        )
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await model.record_recovery_decision(
            plan=plan,
            decision=dk.RecoveryDecision(disposition=dk.RecoveryDisposition.REFUSE),
            idempotency_key="depot",
        )
    assert (await model.get_discovery_run(run_id=result.id)).recovery_decisions == (receipt,)
    assert len(receiver.sends) == 1


@pytest.mark.parametrize("removed", ["limits", "budget", "expiry", "stage"])
async def test_missing_pinned_evidence_cannot_enable_a_grant(
    tmp_path: Path, database_backend: DatabaseBackend, removed: str
) -> None:
    receiver = Receiver()
    receiver.release.set()
    config = database_backend.config
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=receiver)
    run = await model.discover(sources=[source])
    plan = (await model.get_discovery_history(run_id=run.id)).recovery[0].repeat_plan
    assert plan
    receipt = await model.record_recovery_decision(
        plan=plan,
        decision=dk.RecoveryDecision(disposition=dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK),
        idempotency_key="one",
    )
    # Change just one fact in a disposable copy using the actual WS-1 codec.
    factory = database_backend.factory()
    async with factory() as tx, tx.begin():
        current = await tx.discovery_runs.get(scope=run.scope, run_id=run.id)
        original = current.ledger
        assert original
        budget = original.budget
        assert budget
        choices = {
            "limits": replace(original, profile=replace(original.profile, limits=None)),
            "budget": replace(original, budget=None),
            "expiry": replace(
                original, budget=replace(budget, run=replace(budget.run, expires=None))
            ),
            "stage": replace(original, budget=replace(budget, stages=())),
        }
        version = current.snapshot.version
        await tx.discovery_runs.save(
            run=replace(
                current,
                snapshot=replace(current.snapshot, version=version + 1),
                ledger=choices[removed],
            ),
            expected_version=version,
        )
    other = await reopen(config, receiver)
    observed = await other.get_discovery_history(run_id=run.id)
    (item,) = observed.recovery
    assert item.next_action is dk.RecoveryAction.STOP_RUN
    if removed in ("limits", "budget"):
        with pytest.raises(dk.StaleStateError):
            _ = await other.resume_discovery(run_id=run.id)
    else:
        _ = await other.resume_discovery(run_id=run.id)
    assert (await other.get_discovery_run(run_id=run.id)).recovery_decisions == (receipt,)
    assert len(receiver.sends) == 1


async def test_four_call_depot_inspection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    receiver = Receiver()
    receiver.release.set()
    refused: list[dk.ModelRequest] = []

    class Depot:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            if len(refused) < refusals:
                refused.append(request)
                raise dk.DispatchDeniedError(message="declined", retryable=True)
            return await receiver.generate(request=request)

    refusals = 2
    gateway = Depot()
    config = dk.ClientConfiguration(
        base_dir=tmp_path, inference=dk.InferencePolicy(max_calls_per_run=4)
    )
    model, source = await create_discovery_workspace(path=tmp_path, config=config, gateway=gateway)
    reserve = WorkspaceInferenceAccess.reserve

    async def interrupt(
        self: WorkspaceInferenceAccess,
        *,
        request: dk.ModelRequest,
        key: str,
        content: bytes | None = None,
        client_request_id: str | None = None,
    ) -> Invocation:
        if len(refused) == refusals:
            raise dk.DispatchDeniedError(message="Not dispatched")
        return await reserve(
            self, request=request, key=key, content=content, client_request_id=client_request_id
        )

    with monkeypatch.context() as patch:
        patch.setattr(WorkspaceInferenceAccess, "reserve", interrupt)
        run = await model.discover(sources=[source])
    other = await reopen(config, gateway)
    first = await other.get_discovery_history(run_id=run.id)
    (safe,) = first.recovery
    assert safe.limits
    assert safe.limits["inference.max_calls_per_run"].remaining == len(refused) == refusals
    assert safe.next_action is dk.RecoveryAction.RETRY_WITHIN_POLICY
    assert safe.duplicate_risk is dk.DuplicateRisk.RULED_OUT
    assert not receiver.sends
    _ = await other.resume_discovery(run_id=run.id)
    (step,) = (await model.get_discovery_run(run_id=run.id)).recovery
    assert step.limits
    assert step.limits["inference.max_calls_per_run"].remaining == 1
    assert step.next_action is dk.RecoveryAction.CHECK_PREVIOUS_ATTEMPT
    assert step.repeat_plan
    choice = dk.RecoveryDecision(disposition=dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK)
    receipt = await other.record_recovery_decision(
        plan=step.repeat_plan, decision=choice, idempotency_key="fourth"
    )
    for reader in (model, other):
        report = await reader.get_discovery_history(run_id=run.id)
        assert report.recovery_decisions == (receipt,)
        assert not receipt.consumed
        assert report.recovery[0].next_action is dk.RecoveryAction.RETRY_WITHIN_POLICY
        assert report.recovery[0].duplicate_risk is dk.DuplicateRisk.POSSIBLE
        assert report.limits
        assert report.limits["inference.max_calls_per_run"].remaining == 1
        assert report.limits["discovery.max_attempts"].used == len(refused) + len(receiver.sends)
        assert report.limits["discovery.max_attempts"].remaining == 1
        assert len(receiver.sends) == 1


async def test_generated_recovery_traces_share_the_slot_and_count(tmp_path: Path) -> None:
    """Start with an observed timeout and vary subsequent guarded reservation outcomes."""
    receiver = Receiver()
    receiver.release.set()
    cap = 3
    config = dk.ClientConfiguration(
        base_dir=tmp_path, inference=dk.InferencePolicy(max_calls_per_run=cap)
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=receiver, config=config)
    result = await model.discover(sources=[source])
    base = stored_run(tmp_path / ".domain-kernel/state.sqlite3", result)
    assert len(receiver.sends) == 1

    @settings(max_examples=80, deadline=None)
    @example(["orphan", "wrong", "rollback", "cancel", "retry", "timeout", "timeout"])
    @given(
        st.lists(
            st.sampled_from(["orphan", "wrong", "rollback", "cancel", "retry", "timeout"]),
            min_size=1,
            max_size=9,
        )
    )
    def trace(events: list[str]) -> None:
        run = base
        entries = 1
        for event in events:
            run = RecordCodec.decode(content=RecordCodec.encode(value=run), expected=type(base))
            ledger = run.ledger
            assert ledger
            assert ledger.spent == entries
            (row,) = ledger.invocations
            (request,) = row.header.requests
            assert len(request.reservation_ids) == entries
            assert sum(item.consumed for item in ledger.decisions) == entries - 1
            plan = DispatchPolicy.plan(run=run, request=request)
            if event != "retry":
                choice = dk.RecoveryReceipt(
                    plan=plan,
                    actor="editor",
                    key_digest=str(entries),
                    disposition=dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK,
                )
                ledger = replace(ledger, decisions=(*ledger.decisions, choice))
            identifier = "different" if event == "wrong" else plan.planned_attempt_id
            if entries == cap or event in ("wrong", "retry"):
                with pytest.raises(dk.InferenceError):
                    _ = DispatchPolicy.reserve(
                        ledger=ledger, request=request, planned_id=identifier
                    )
                continue
            consumed = DispatchPolicy.reserve(ledger=ledger, request=request, planned_id=identifier)
            assert consumed.decisions[-1].consumed
            if event == "rollback":
                continue
            previous = request.attempts[-1]
            attempt = replace(
                previous,
                id=identifier,
                predecessor_id=previous.id,
                ordinal=entries + 1,
                slot_active=event == "orphan",
                outcome="cancelled"
                if event == "cancel"
                else "possible"
                if event == "orphan"
                else "timeout",
            )
            updated = replace(
                request,
                attempts=(*request.attempts[:-1], replace(previous, slot_active=False), attempt),
                reservation_ids=(*request.reservation_ids, identifier),
            )
            run = replace(
                run, ledger=consumed.checkpoint(invocations=(row.with_request(request=updated),))
            )
            entries += 1
            assert run.ledger
            assert run.ledger.spent == entries
            assert sum(item.slot_active for item in updated.attempts) <= 1

    trace()


@pytest.mark.parametrize(
    ("checkpoint_number", "action"),
    [(n, a) for n in (2, 3) for a in (dk.DataAction.PROCESS, dk.DataAction.TRANSMIT, None)]
    + [(3, "after-transmit"), (3, "through-entry"), (3, "cannot-hold")],
)
async def test_release_permission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: dk.DataAction | str | None,
    checkpoint_number: int,
) -> None:
    received: list[bytes] = []
    observed = False
    tick = 0.0
    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    check = ExecutionWriter.check_entry

    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if data := await reader.read(1024):
            received.append(data)
        writer.close()

    class Authority:
        def allows(self, *, access: dk.DataAccess) -> bool:
            nonlocal observed, tick
            if (
                action in {"after-transmit", "through-entry", "cannot-hold"}
                and len(received_checks) == checkpoint_number
                and access.destination is not None
            ):
                if access.action is dk.DataAction.TRANSMIT:
                    observed = True
                    return action != "cannot-hold"
                if observed and access.action is dk.DataAction.PROCESS:
                    tick = 1.0
                    return action != "after-transmit"
                return True
            return not (observed and access.action is action and access.destination is not None)

    async def checkpoint(self: ExecutionWriter, *, custom: bool = False) -> None:
        nonlocal observed
        await check(self, custom=custom)
        if (
            action not in {"after-transmit", "through-entry", "cannot-hold"}
            and len(received_checks) + 1 == checkpoint_number
        ):
            observed = True
        received_checks.append(custom)

    received_checks: list[bool] = []
    _, source = await create_discovery_workspace(path=tmp_path, gateway=None)
    async with await asyncio.start_server(receive, host="127.0.0.1", port=0) as server:
        destination = dk.InferenceDestination(
            url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/send", deployment="test"
        )
        client = dk.Client(
            actor="editor",
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                model_gateway=dk.ManagedInferenceGateway(
                    destination=destination, api_key="fixture"
                ),
                inference=dk.InferencePolicy(
                    authorized_local_destinations=(destination,), allow_loopback_http=True
                ),
            ),
            integrations=dk.ClientIntegrations(data_authority=Authority()),
        )
        assert client.inspect_configuration().inference.permitted_destinations == (destination,)
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        monkeypatch.setattr(ExecutionWriter, "check_entry", checkpoint)
        run = await model.discover(sources=[source])
        history = await model.get_discovery_history(run_id=run.id)
        assert observed
        assert tick == float(action in {"after-transmit", "through-entry"})
        assert len(received) == int(action in {None, "through-entry"})
        (attempt,) = history.invocations[0].requests[0].attempts
        if action and action != "through-entry":
            assert attempt.outcome == "denied"
            assert attempt.handoff == "not_sent"
            assert not attempt.uncertain
            assert not attempt.slot_active
            assert history.limits
            assert history.limits["inference.max_calls_per_run"].used == 1


@pytest.mark.parametrize("release_check", [2, 3])
async def test_lease_expires_in_final_authorization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_check: int
) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr(SQLiteUnitOfWorkFactory, "_utc_now", staticmethod(lambda: now))
    receiver = Receiver()
    receiver.release.set()
    _, source = await create_discovery_workspace(path=tmp_path, gateway=receiver)
    check = ExecutionWriter.check_entry
    checks = 0

    async def checkpoint(self: ExecutionWriter, *, custom: bool = False) -> None:
        nonlocal checks
        await check(self, custom=custom)
        checks += 1

    class Authority:
        def allows(self, *, access: dk.DataAccess) -> bool:
            nonlocal now
            if checks == release_check and access.action is dk.DataAction.PROCESS:
                now += timedelta(minutes=2)
            return True

    monkeypatch.setattr(ExecutionWriter, "check_entry", checkpoint)
    client = dk.Client(
        actor="editor",
        config=dk.ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(receiver)),
        integrations=dk.ClientIntegrations(data_authority=Authority()),
    )
    model = await (await client.get_project(name="recruitment")).get_model(name="locators")
    with pytest.raises(dk.StaleStateError):
        _ = await model.discover(sources=[source])
    assert not receiver.sends


async def _held_keyed_retry(model: dk.Model, source: dk.SourceRevision, receiver: Receiver) -> None:
    fresh = await model.discover(sources=[source], idempotency_key="fresh")
    assert fresh.failures[0].code == "dispatch_denied"
    assert not fresh.discovery_id
    assert not (await model.list_review_cases(run_id=fresh.id)).items
    assert len(receiver.sends) == 1
    interrupted: list[dk.DiscoveryRunId] = []

    def stop(progress: dk.DiscoveryProgress) -> None:
        interrupted.append(progress.run_id)
        raise OSError("interrupted")

    with pytest.raises(OSError, match="interrupted"):
        _ = await model.discover(sources=[source], idempotency_key="held", on_progress=stop)
    (identity,) = interrupted
    before = await model.get_discovery_run(run_id=identity)
    assert len(receiver.sends) == 1
    retry = await model.discover(sources=[source], idempotency_key="held")
    assert retry.id == identity
    assert retry.version > before.version
    assert retry.failures[0].code == "dispatch_denied"
    assert not retry.discovery_id
    assert not (await model.list_review_cases(run_id=identity)).items
    assert len(receiver.sends) == 1
