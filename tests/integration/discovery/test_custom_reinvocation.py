"""Exercise private coordinated recovery while public reader selection remains gated."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
import pytest_asyncio

import domain_kernel as dk
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.infrastructure.managed_transport import Release
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from tests.support.discovery.pipeline.fixtures import QUESTION, batch, propose
from tests.support.discovery.restoration import restored
from tests.support.evidence_reader import OfflineResolver, ingest, prose

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_TWO_ENTRIES = 2
_ACCEPT = dk.RecoveryDisposition.ACCEPT_DUPLICATE_RISK
_VERIFIED = dk.RecoveryDisposition.VERIFIED_NO_EFFECT


@dataclass
class _Reader:
    descriptor: dk.PipelineDescriptor
    calls: list[dk.DiscoveryInput] = field(default_factory=list)
    witnesses: list[dk.IssuedWitnessId] = field(default_factory=list)
    competitor: dk.Model | None = None
    allowed: bool = True
    reuse: bool = False

    def allows(self, *, access: dk.DataAccess) -> bool:
        return self.allowed or access.action is not dk.DataAction.PROCESS

    async def discover(self, *, request: dk.DiscoveryInput) -> dk.ProposalBatch:
        self.calls.append(request)
        (entry,) = (await request.reader.page(byte_limit=4096)).entries
        self.witnesses.append(entry.witness_id)
        if len(self.calls) == 1:
            raise OSError
        if self.competitor is not None:
            _ = await self.competitor.resume_discovery(run_id=request.run_id)
            raise asyncio.CancelledError
        return replace(
            batch(
                propose(
                    "order",
                    dk.ConceptDefinition(),
                    witness=self.witnesses[0] if self.reuse else entry.witness_id,
                )
            ),
            invocation_id=request.invocation_id,
        )


@dataclass
class _Case:
    project: dk.Project
    reader: _Reader
    source: dk.SourceRevision

    async def reopen(self) -> dk.Model:
        model = await self.project.get_model(name="orders")
        # Use the private coordinated composition until public execution is enabled.
        extraction = self.project._extraction(coordinated=True)  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001
        assert extraction is not None
        vars(model).update(_extraction=extraction, _discovery_pipeline=None)
        return model

    async def start(self, key: str = "read") -> dk.DiscoveryResult:
        return await (await self.reopen()).discover(
            sources=(self.source,),
            idempotency_key=key,
            schema_options=dk.SchemaDiscoveryOptions(competency_questions=(QUESTION,)),
        )

    async def plan(self) -> dk.RepeatPlan:
        result = await self.start()
        assert result.status is dk.RunStatus.FAILED
        history = await (await self.reopen()).get_discovery_history(run_id=result.id)
        (item,) = history.recovery
        assert item.repeat_plan is not None
        return item.repeat_plan

    async def decide(
        self, plan: dk.RepeatPlan, choice: dk.RecoveryDisposition = _ACCEPT
    ) -> dk.RecoveryReceipt:
        return await (await self.reopen()).record_recovery_decision(
            plan=plan,
            decision=dk.RecoveryDecision(disposition=choice),
            idempotency_key=choice.value,
        )


@pytest.fixture
def identity() -> tuple[str, str]:
    return "orders", "1"


@pytest_asyncio.fixture
async def case(
    database_backend: DatabaseBackend, request: pytest.FixtureRequest, identity: tuple[str, str]
) -> AsyncIterator[_Case]:
    reader = _Reader(
        dk.PipelineDescriptor(
            name=identity[0],
            version=identity[1],
            kinds=(dk.DefinitionKind.CONCEPT,),
            reinvocation_safety=getattr(request, "param", dk.ReinvocationSafety.SAFE),
        )
    )
    client = dk.Client(
        config=database_backend.config.model_copy(
            update={"retention": dk.DataRetentionPolicy(extracted_text=True)}
        ),
        actor="reviewer",
        integrations=dk.ClientIntegrations(
            discovery_pipeline=reader,
            data_authority=reader,
            parsed_source_providers=[
                dk.ParsedSourceProvider(name="test", resolver=OfflineResolver())
            ],
        ),
    )
    project = await client.create_project(name="warehouse")
    original = await ingest(project=project, name="orders", parts=prose("Weigh orders in grams."))
    _ = await project.create_model(
        name="orders", kind=dk.ModelKind.OBSERVED, description="Describe orders."
    )
    with patch.object(Release, "post") as send:
        yield _Case(project, reader, original.revision)
        send.assert_not_called()


@pytest.mark.parametrize(
    "case", [None, dk.ReinvocationSafety.UNKNOWN, dk.ReinvocationSafety.UNSAFE], indirect=True
)
async def test_repeat_preflight(case: _Case) -> None:
    plan = await case.plan()
    model = await case.reopen()
    with pytest.raises(dk.ProposalValidationError, match="reinvocation_safety"):
        _ = await case.start()
    with pytest.raises(dk.ProposalValidationError, match="reinvocation_safety"):
        _ = await model.resume_discovery(run_id=plan.run_id)
    assert [r.id for r in (await model.list_discovery_runs()).items] == [plan.run_id]
    assert len(case.reader.calls) == 1
    assert (await case.start("fresh")).id != plan.run_id
    assert len(case.reader.calls) == _TWO_ENTRIES


@pytest.mark.parametrize("identity", [("orders", "1"), ("Warehouse Reader", "1")])
async def test_repeat_refusals(case: _Case, database_backend: DatabaseBackend) -> None:
    plan = await case.plan()
    model = await case.reopen()
    for changed in (
        replace(plan, version=plan.version - 1),
        replace(plan, planned_attempt_id="foreign"),
    ):
        with pytest.raises(dk.StaleStateError):
            _ = await case.decide(changed)
    assert (await model.resume_discovery(run_id=plan.run_id)).status is dk.RunStatus.FAILED
    plan = await case.plan()
    _ = await case.decide(plan, dk.RecoveryDisposition.REFUSE)
    assert (await model.resume_discovery(run_id=plan.run_id)).status is dk.RunStatus.FAILED
    _ = await case.decide(await case.plan())
    async with database_backend.factory()() as tx, tx.begin(read_only=True):
        stored = await tx.discovery_runs.get(scope=model.scope, run_id=plan.run_id)
    assert stored.ledger
    incomplete = replace(stored, ledger=replace(stored.ledger, invocations=()))
    with (
        patch.object(runs.SqlAlchemyDiscoveryRuns, "get", return_value=incomplete),
        pytest.raises(dk.StaleStateError, match="history"),
    ):
        _ = await model.resume_discovery(run_id=plan.run_id)
    case.reader.descriptor = replace(case.reader.descriptor, version="2")
    assert (await model.resume_discovery(run_id=plan.run_id)).status is dk.RunStatus.FAILED
    assert len(case.reader.calls) == 1


@pytest.mark.parametrize("choice", [_ACCEPT, _VERIFIED])
@pytest.mark.parametrize(
    ("identity", "redacted"),
    [(("orders", "1"), False), (("Warehouse Reader", "1"), True), (("orders", "release 1"), True)],
)
async def test_authorized_repeat(
    case: _Case,
    database_backend: DatabaseBackend,
    choice: dk.RecoveryDisposition,
    *,
    redacted: bool,
) -> None:
    plan = await case.plan()
    model = await case.reopen()
    (first,) = (await model.get_discovery_history(run_id=plan.run_id)).invocations
    assert first.descriptor == (None if redacted else case.reader.descriptor)
    receipt = await case.decide(plan, choice)
    assert len(case.reader.calls) == 1
    result = await model.resume_discovery(run_id=plan.run_id)
    assert result.status is dk.RunStatus.NEEDS_REVIEW, result.failures
    assert result.id == plan.run_id
    original, repeated = case.reader.calls
    with pytest.raises(dk.EvidenceReadError):
        _ = await original.reader.page(byte_limit=4096)
    assert case.reader.witnesses[0] != case.reader.witnesses[1]
    history = await (await case.reopen()).get_discovery_history(run_id=result.id)
    previous, current = history.invocations
    assert any(
        item.duplicate_risk is dk.DuplicateRisk.POSSIBLE and item.step_id == first.id.value
        for item in history.recovery
    )
    assert previous == first
    assert current.descriptor == first.descriptor
    assert current.strategy == first.strategy
    assert previous.outcome == "failed"
    assert current.predecessor_id == first.id
    assert current.id == repeated.manifest.invocation_id
    assert current.id.value == plan.planned_attempt_id
    assert history.recovery_decisions == (replace(receipt, consumed=True),)
    async with database_backend.factory()() as tx, tx.begin(read_only=True):
        run = await tx.discovery_runs.get(scope=model.scope, run_id=result.id)
        assert run.ledger
        assert tuple(row.header for row in run.ledger.invocations) == (previous, current)
        (admission,) = run.admissions
        submission = admission.frame.submission
        assert submission
        assert submission.batch.invocation_id == submission.receipt.invocation_id == current.id
    assert await case.start() == result
    assert len(case.reader.calls) == _TWO_ENTRIES


@pytest.mark.parametrize("outcome", ["cancelled", "invalid"])
async def test_repeat_replay_and_interruption(case: _Case, outcome: str) -> None:
    plan = await case.plan()
    _ = await case.decide(plan)
    model = await case.reopen()
    if outcome == "invalid":
        case.reader.reuse = True
        rejected = await model.resume_discovery(run_id=plan.run_id)
        assert rejected.status is dk.RunStatus.FAILED
        assert rejected.discovery_id is None
    else:
        case.reader.competitor = await case.reopen()
        with pytest.raises(asyncio.CancelledError):
            _ = await model.resume_discovery(run_id=plan.run_id)
    assert (await case.decide(plan)).consumed
    reopened = await case.reopen()
    assert (await reopened.resume_discovery(run_id=plan.run_id)).status is dk.RunStatus.FAILED
    history = await reopened.get_discovery_history(run_id=plan.run_id)
    assert [item.outcome for item in history.invocations] == ["failed", outcome]
    assert len(case.reader.calls) == _TWO_ENTRIES


async def test_repeat_live_guards(case: _Case) -> None:
    plan = await case.plan()
    _ = await case.decide(plan)
    model = await case.reopen()
    case.reader.allowed = False
    with pytest.raises(dk.DomainKernelError, match="processing permission"):
        _ = await model.resume_discovery(run_id=plan.run_id)
    assert len(case.reader.calls) == 1
    case.reader.allowed = True
    hold = restored(actor="reviewer", intent=plan.intent, policy=plan.policy)
    with patch.object(
        runs.SqlAlchemyDiscoveryRuns, "restoration", return_value=replace(hold, receipt=None)
    ):
        held = await model.resume_discovery(run_id=plan.run_id)
        assert held.status is dk.RunStatus.FAILED
        assert "hold" in held.failures[0].message
    assert len(case.reader.calls) == 1
    assert not (await case.decide(plan)).consumed
    with (
        patch.object(AdmissionService, "admit", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        _ = await model.resume_discovery(run_id=plan.run_id)
    assert len(case.reader.calls) == _TWO_ENTRIES
    model = await case.reopen()
    assert (await model.resume_discovery(run_id=plan.run_id)).status is dk.RunStatus.NEEDS_REVIEW
    assert len(case.reader.calls) == _TWO_ENTRIES
