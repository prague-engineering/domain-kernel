"""Capture the #86 inventory through the real reader, lease, writer and reviewer."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

import domain_kernel as dk
from domain_kernel._composition import source_runtime
from domain_kernel._database import SQLiteSettings, SQLiteUnitOfWorkFactory
from domain_kernel._settings import load_settings
from domain_kernel.discovery.api.proposal_invocation import ProposalInvocation
from domain_kernel.discovery.application.commands.resume_discovery_command import (
    ResumeDiscoveryCommand,
)
from domain_kernel.discovery.application.commands.start_discovery_command import (
    StartDiscoveryCommand,
)
from domain_kernel.discovery.application.policies import proposal_constraint_policy
from domain_kernel.discovery.application.policies.proposal_constraint_policy import (
    ProposalConstraintPolicy,
)
from domain_kernel.discovery.application.services.execution_writer import ExecutionWriter
from domain_kernel.discovery.application.services.extract_proposals_service import (
    ExtractProposalsService,
)
from domain_kernel.discovery.application.services.proposal_service import ProposalService
from domain_kernel.discovery.application.services.read_evidence_service import ReadEvidenceService
from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
from domain_kernel.discovery.application.services.run_discovery_service import RunDiscoveryService
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.discovery.application.state import execution_clock
from domain_kernel.discovery.application.state.evidence_lease import EvidenceLease
from domain_kernel.discovery.application.value_objects.capture_selection import CaptureSelection
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.unsupported_capability_error import UnsupportedCapabilityError
from domain_kernel.sources.application.service import Sources
from tests.support.discovery.admission import snapshot_rows, stored_run
from tests.support.discovery.pipeline import conformance
from tests.support.discovery.pipeline.fixtures import QUALIFICATION, QUESTION, batch, propose
from tests.support.discovery.reader_scenario import ReaderScenario
from tests.support.discovery.restoration import restored
from tests.support.discovery.transaction_observation import calibrate, observe_transactions
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.evidence_reader import LIMITS, OfflineResolver, ingest, prose
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from domain_kernel.discovery.application.commands.extract_captured_proposals_command import (
        ExtractCapturedProposalsCommand,
    )
    from domain_kernel.discovery.application.requests.extraction_request import ExtractionRequest
    from domain_kernel.discovery.application.requests.inference_input import InferenceInput
    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.value_objects.proposal_scope import ProposalScope
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.maintenance.contracts import RestoredHold
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def _proposals(
    *,
    request: dk.DiscoveryInput,
    scope: ProposalScope,
    scenario: ReaderScenario | None,
) -> dk.ProposalBatch:
    token = (await request.reader.page(byte_limit=4096)).entries[0].witness_id
    if scenario is not None:
        scenario.witnesses.append(token)
        if scenario.mode == "witness":
            token = dk.IssuedWitnessId("foreign-policy")

    def local(key: str) -> dk.DefinitionId:
        if scenario is not None and scenario.mode == "local":
            return dk.DefinitionId("foreign-local-reference")
        return request.local(key=key)

    with pytest.MonkeyPatch.context() as symbols:
        symbols.setattr(conformance, "local", local)
        _, rows = conformance.inventory()
    ready = batch(
        *(propose(row.key, row.valid, witness=token) for row in reversed(rows)),
        scope=scope,
    )
    return ready if scenario is None else scenario.provide(ready)


async def _connected(
    tmp_path: Path,
    *,
    scenario: ReaderScenario | None = None,
    backend: DatabaseBackend | None = None,
) -> tuple[dk.Model, dk.DiscoveryResult]:
    base = dk.ClientConfiguration(base_dir=tmp_path) if backend is None else backend.config
    config = base.model_copy(
        update={
            "retention": dk.DataRetentionPolicy(extracted_text=True),
            "model_gateway": fixture_gateway(
                V23Gateway() if scenario is None else scenario.provider
            ),
        }
    )
    integrations = dk.ClientIntegrations(
        parsed_source_providers=[dk.ParsedSourceProvider(name="test", resolver=OfflineResolver())]
    )
    project = await dk.Client(
        config=config, integrations=integrations, actor="reviewer"
    ).create_project(name="depot")
    original = await ingest(
        project=project,
        name="receiving",
        parts=prose("Weigh the received order in kilograms. Domestic only."),
    )
    model = await project.create_model(
        name="receiving", kind=dk.ModelKind.OBSERVED, description="Describe purchasing."
    )
    path = tmp_path / ".domain-kernel/state.sqlite3"
    resources = (
        SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
        if backend is None
        else backend.factory()
    )
    sources = Sources(
        project_id=model.scope.project_id,
        resources=resources,
        runtime=source_runtime(settings=load_settings(config=config), integrations=integrations),
    )
    workers: list[_Worker] = []
    extract = ExtractProposalsService.extract_captured
    schema = ExtractProposalsService.discover_schema

    async def observe(
        self: ExtractProposalsService, *, command: ExtractCapturedProposalsCommand
    ) -> dk.DiscoveryDraft:
        workers[:] = [] if command.owner is None else [command.owner]
        return await extract(self, command=command)

    async def capture(
        self: ExtractProposalsService,
        *,
        request: ExtractionRequest,
        intent: ExtractionIntent,
        inputs: tuple[InferenceInput, ...],
        recorder: ReaderRecorder | None,
    ) -> dk.DiscoveryDraft | ProposalSubmission:
        if request.schema_sources is None:
            return await schema(self, request=request, intent=intent, inputs=inputs)
        (worker,) = workers
        lease = EvidenceLease(resources=resources, operation=worker.invocation, lease=worker.lease)
        template, _ = conformance.inventory()
        if scenario is not None:
            template = replace(
                template,
                descriptor=replace(template.descriptor, reinvocation_safety=scenario.declaration),
            )
        context = SubmissionService.context(
            run=worker.run, descriptor=template.descriptor, approved=template.context
        )
        async with ReadEvidenceService.open_evidence(
            lease=lease,
            sources=sources,
            selections=(CaptureSelection(inspected=original, role="policy"),),
            limits=LIMITS,
            context=context,
        ) as service:
            scope = replace(template, manifest=service.manifest)
            owner = ProposalService(scope=scope, reader=service)

            class Reader:
                descriptor: dk.PipelineDescriptor = scope.descriptor

                async def discover(self, *, request: dk.DiscoveryInput) -> dk.ProposalBatch:
                    if scenario is not None:
                        await scenario.enter(request=request, model=model, project=project)
                        assert recorder is not None
                        await scenario.observe_calls(recorder=recorder, inputs=inputs)
                    return await _proposals(request=request, scope=scope, scenario=scenario)

            assert recorder is not None
            submitted = await ProposalInvocation.execute(
                owner=owner,
                pipeline=Reader(),
                recorder=recorder,
            )
            if scenario is not None:
                await scenario.verify_receipt(recorder=recorder, sealed=submitted)
            with pytest.raises(dk.EvidenceReadError):
                _ = await ProposalInvocation.request(owner=owner).reader.page(byte_limit=4096)
            return submitted

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ExtractProposalsService, "extract_captured", observe)
        patch.setattr(ExtractProposalsService, "discover_schema", capture)
        result = await model.discover(sources=[original.revision], idempotency_key="connected")
        if scenario is not None and result.status is dk.RunStatus.FAILED:
            original_entry = await model.get_discovery_history(run_id=result.id)
            result = await model.resume_discovery(run_id=result.id)
            after = await model.get_discovery_history(run_id=result.id)
            assert original_entry.invocations == after.invocations
            return model, result
    assert result.discovery_id is not None, result.failures
    assert result.reconciliation_id is not None, result.failures
    return model, result


async def test_connected_source_cases(tmp_path: Path) -> None:
    model, result = await _connected(tmp_path)
    assert result.discovery_id
    assert result.reconciliation_id
    before = stored_run(tmp_path / ".domain-kernel/state.sqlite3", result)
    (admission,) = before.admissions
    assert admission.frame.submission is not None
    ids = dict(admission.identity.definitions)
    _, rows = conformance.inventory()
    assert set(ids) == {row.key for row in rows}
    cases = (await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items
    assert {case.definitions[0].id for case in cases} == set(ids.values())
    for case in cases:
        assert case.status is dk.CaseStatus.PENDING
        assert case.proposed_support
        assert case.proposed_support.qualifications == (QUALIFICATION,)
        assert case.evidence == case.definitions[0].evidence
    offline = await dk.Client(
        config=dk.ClientConfiguration(base_dir=tmp_path), actor="reviewer"
    ).get_project(name="depot")
    reopened = await offline.get_model(name="receiving")
    assert (
        await reopened.propose_alignment(discovery_id=result.discovery_id)
    ).id == result.reconciliation_id
    assert stored_run(tmp_path / ".domain-kernel/state.sqlite3", result) == before


_APPROVE = dk.AcceptChanges(
    reason="Verified the receiving procedure and every inspected reference."
)


async def _reopen(path: Path) -> dk.Model:
    project = await dk.Client(
        config=dk.ClientConfiguration(base_dir=path), actor="reviewer"
    ).get_project(name="depot")
    return await project.get_model(name="receiving")


async def _group(
    *, model: dk.Model, cases: tuple[dk.ReviewCase, ...], mapping: dk.Definition | None = None
) -> dk.ReviewCase:
    return await model.propose_change_set(
        expected_workspace_revision=model.info.revision,
        decisions=tuple(
            dk.CaseDecision(
                case_id=case.id,
                expected_version=case.version,
                decision=case.same_as(definition=mapping, reason="This is our inspected kilogram.")
                if mapping and case.definitions[0].name == "kilo"
                else _APPROVE,
            )
            for case in cases
        ),
        reason="Review the receiving procedure, its decisions and units together.",
    )


async def test_whole_review(tmp_path: Path) -> None:
    _, result = await _connected(tmp_path)
    model = await _reopen(tmp_path)
    cases = tuple((await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items)
    parent = await _group(model=model, cases=cases)
    preview = await model.preview_decision(case=parent, decision=_APPROVE)
    assert not preview.blockers
    assert preview.closure
    assert {d.id for d in preview.closure.definitions} == {c.definitions[0].id for c in cases}
    receipt = await model.record_decision(preview=preview, idempotency_key="all")
    assert len(receipt.member_decision_ids) == len(cases)
    assert (
        await (await _reopen(tmp_path)).record_decision(preview=preview, idempotency_key="all")
        == receipt
    )
    for case in cases:
        proposed = case.definitions[0]
        approved = await model.get_definition(name=proposed.name)
        assert approved.id == proposed.id
        assert approved.body == proposed.body
        assert approved.evidence == proposed.evidence
        assert approved.support
        assert approved.support.qualifications == (QUALIFICATION,)

    prepared = await model.prepare_publication()
    release = await model.publish(
        publication=prepared,
        version="1",
        reason="Independently publish the approved receiving model.",
    )
    payload = release.serialize()
    reopened = dk.DomainModelBundle.deserialize(payload=payload)
    assert reopened.serialize() == payload
    assert len(reopened.content.definitions) == len(cases)
    for definition in reopened.content.definitions:
        approved = await model.get_definition(name=definition.name)
        assert definition.body == approved.body
        assert definition.id == approved.id
        assert definition.support == approved.support


async def _kilogram(model: dk.Model) -> dk.Definition:
    case = await model.propose_definition(
        name="kilogram",
        display_name="Kilogram",
        meaning="The approved receiving unit.",
        body=dk.UnitDefinition(symbol="kg"),
        reason="Approve before aligning the observed unit.",
    )
    _ = await model.record_decision(case=case, decision=_APPROVE)
    return await model.get_definition(name="kilogram")


async def test_map_unit_across_reviewed_closure(tmp_path: Path) -> None:
    current, result = await _connected(tmp_path)
    target = await _kilogram(current)
    model = await _reopen(tmp_path)
    cases = tuple((await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items)
    pending = next(c for c in cases if c.definitions[0].name == "kilo")
    parent = await _group(model=model, cases=cases, mapping=target)
    preview = await model.preview_decision(case=parent, decision=_APPROVE)
    assert not preview.blockers
    assert preview.closure
    inspected = {d.name: d for d in preview.closure.definitions}
    assert inspected["kilogram"] == target
    assert pending.definitions[0].id not in {d.id for d in inspected.values()}
    body = inspected["units"].body
    assert isinstance(body, dk.ValueSetDefinition)
    assert body.members[0].unit == target.id
    receipt = await model.record_decision(preview=preview, idempotency_key="mapped")
    assert len(receipt.member_decision_ids) == len(cases)
    reopened = await _reopen(tmp_path)
    approved = await reopened.get_definition(name="units")
    assert approved.body == body
    assert approved.support
    assert approved.support.qualifications == (QUALIFICATION,)
    assert await reopened.get_definition(name="kilogram") == target


async def test_unit_revision_after_preview(tmp_path: Path) -> None:
    current, result = await _connected(tmp_path)
    target = await _kilogram(current)
    model = await _reopen(tmp_path)
    cases = tuple((await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items)
    parent = await _group(model=model, cases=cases, mapping=target)
    preview = await model.preview_decision(case=parent, decision=_APPROVE)
    other = await _reopen(tmp_path)
    revision = await other.propose_definition_revision(
        definition_id=target.id,
        expected_revision=target.revision,
        display_name=target.display_name,
        meaning="Net mass at receiving.",
        body=target.body,
        reason="Exclude packaging from the accepted weight.",
    )
    _ = await other.record_decision(case=revision, decision=_APPROVE)
    with pytest.raises(dk.StaleStateError):
        _ = await model.record_decision(preview=preview, idempotency_key="stale")
    assert (await other.get_review_case(case_id=parent.id)).status is dk.CaseStatus.PENDING
    assert (await other.get_definition(name="kilogram")).revision == target.revision + 1
    assert len((await other.list_definitions()).items) == 1


async def test_missing_validator_then_recovered_review(tmp_path: Path) -> None:
    _, result = await _connected(tmp_path)
    model = await _reopen(tmp_path)
    cases = tuple((await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items)
    parent = await _group(model=model, cases=cases)
    preview = await model.preview_decision(case=parent, decision=_APPROVE)
    assert preview.obligations
    assert all(item.code == "unqualified_obligation" for item in preview.obligations)

    def unavailable(**_params: object) -> None:
        raise UnsupportedCapabilityError

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ProposalConstraintPolicy, "_expression", staticmethod(unavailable))
        blocked = await model.preview_decision(case=parent, decision=_APPROVE)
        assert any(issue.code == "unsupported_constraint_profile" for issue in blocked.blockers)
        with pytest.raises(dk.StaleStateError):
            _ = await model.record_decision(preview=preview, idempotency_key="validator")
        with pytest.raises(dk.InvalidDecisionError):
            _ = await model.record_decision(preview=blocked, idempotency_key="validator")
        assert not (await model.list_definitions()).items
    refreshed = await model.preview_decision(case=parent, decision=_APPROVE)
    assert not refreshed.blockers
    _ = await model.record_decision(preview=refreshed, idempotency_key="validator")


@contextmanager
def _observe_shape_parser() -> Generator[list[bytes]]:
    """Count real parser calls and reject use under a SQL transaction."""
    in_transaction: set[object] = set()
    parsed: list[bytes] = []

    def observe(*, document: dk.OntologyDocument, limits: dk.OntologyLimits) -> dk.OntologyClosure:
        assert not in_transaction
        parsed.append(document.payload)
        return dk.load_ontology(document=document, limits=limits)

    def begin(connection: object) -> None:
        in_transaction.add(connection)

    def end(connection: object) -> None:
        in_transaction.discard(connection)

    event.listen(Engine, "begin", begin)
    event.listen(Engine, "commit", end)
    event.listen(Engine, "rollback", end)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(proposal_constraint_policy, "load_ontology", observe)
            yield parsed
    finally:
        event.remove(Engine, "begin", begin)
        event.remove(Engine, "commit", end)
        event.remove(Engine, "rollback", end)


@pytest.mark.parametrize("grouped", [True, False])
async def test_review_edited_shape_outside_transaction(tmp_path: Path, *, grouped: bool) -> None:
    _, result = await _connected(tmp_path)
    model = await _reopen(tmp_path)
    cases = (await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items
    case = next(c for c in cases if c.definitions[0].name == "parent")
    definition = case.definitions[0]
    assert isinstance(definition.body, dk.RuleDefinition)
    prefix = "@prefix sh: <http://www.w3.org/ns/shacl#> . "
    shape = replace(
        conformance.restriction(),
        language=dk.ConstraintLanguage.SHACL,
        expression=prefix + "<urn:test> a sh:NodeShape ; sh:targetClass <urn:Order> .",
    )
    body = replace(
        definition.body,
        constraints=(shape,),
        cardinality=definition.body.cardinality if grouped else None,
    )
    edit = dk.EditDefinition(
        target=definition,
        reason="Clarify the required order shape.",
        body=body,
        qualifications=(replace(QUALIFICATION, clause="Domestic orders only."),),
    )
    if grouped:
        parent = await model.propose_change_set(
            expected_workspace_revision=model.info.revision,
            decisions=tuple(
                dk.CaseDecision(
                    case_id=c.id,
                    expected_version=c.version,
                    decision=edit if c == case else _APPROVE,
                )
                for c in cases
            ),
            reason="Review the order shape with its dependencies.",
        )
    else:
        parent = case
        malformed = replace(shape, expression=prefix + "invalid Turtle")
        refused = await model.preview_decision(
            case=case, decision=replace(edit, body=replace(body, constraints=(malformed,)))
        )
        assert {issue.code for issue in refused.blockers} == {"unsafe_constraint"}
        with pytest.raises(dk.InvalidDecisionError):
            _ = await model.record_decision(preview=refused)
        assert not (await model.list_definitions()).items
    decision = _APPROVE if grouped else edit

    def unavailable(*, document: dk.OntologyDocument, limits: dk.OntologyLimits) -> None:
        assert document.payload == shape.expression.encode()
        assert limits.max_documents == 1
        raise UnsupportedCapabilityError

    with _observe_shape_parser() as parsed:
        preview = await model.preview_decision(case=parent, decision=decision)
        assert not preview.blockers
        assert parsed == [shape.expression.encode()]
        with pytest.MonkeyPatch.context() as offline:
            offline.setattr(proposal_constraint_policy, "load_ontology", unavailable)
            blocked = await model.preview_decision(case=parent, decision=decision)
            assert {i.code for i in blocked.blockers} == {"unsupported_constraint_profile"}
            with pytest.raises(dk.StaleStateError):
                _ = await model.record_decision(preview=preview, idempotency_key="shape")
            assert not (await model.list_definitions()).items
        refreshed = await model.preview_decision(case=parent, decision=decision)
        _ = await model.record_decision(preview=refreshed, idempotency_key="shape")
        assert parsed == [shape.expression.encode()] * 3
    assert (await model.get_definition(name="parent")).body == body


async def test_cancel_group_after_second_insert(tmp_path: Path) -> None:
    _, result = await _connected(tmp_path)
    model = await _reopen(tmp_path)
    cases = tuple((await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items)
    parent = await _group(model=model, cases=cases)
    preview = await model.preview_decision(case=parent, decision=_APPROVE)
    path = tmp_path / ".domain-kernel/state.sqlite3"
    baseline = snapshot_rows(path)
    decisions: list[str] = []
    interrupt_after = 2

    def interrupt(_connection: object, _cursor: object, statement: str, *_args: object) -> None:
        if statement.startswith("INSERT INTO dk_decision "):
            decisions.append(statement)
            if len(decisions) == interrupt_after:
                raise asyncio.CancelledError

    event.listen(Engine, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(asyncio.CancelledError):
            _ = await model.record_decision(preview=preview, idempotency_key="group")
    finally:
        event.remove(Engine, "after_cursor_execute", interrupt)
    assert len(decisions) == interrupt_after
    assert snapshot_rows(path) == baseline
    recovered = await _reopen(tmp_path)
    accepted = await recovered.record_decision(preview=preview, idempotency_key="group")
    final = snapshot_rows(path)
    assert await model.record_decision(preview=preview, idempotency_key="group") == accepted
    assert snapshot_rows(path) == final
    for case in cases:
        (history,) = (await model.get_review_history(case_id=case.id)).items
        assert history.action.reason == _APPROVE.reason
        assert history.actor == "reviewer"
        assert history.id in accepted.member_decision_ids
    with closing(sqlite3.connect(database=path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM dk_bundle").fetchone() == (0,)


async def test_one_stale_mapping_at_a_time(tmp_path: Path) -> None:
    model, result = await _connected(tmp_path)
    assert result.discovery_id
    path = tmp_path / ".domain-kernel/state.sqlite3"
    original = stored_run(path, result)
    (admission,) = original.admissions
    expected = await model.propose_alignment(
        discovery_id=result.discovery_id, idempotency_key="eligible"
    )
    support = admission.support
    for key, source in admission.identity.definitions:
        substituted = tuple(
            (name, DefinitionId(value="substituted") if name == key else target)
            for name, target in admission.identity.definitions
        )
        position = (
            next(
                i
                for i, proposal in enumerate(admission.frame.submission.batch.proposals)
                if proposal.key == key
            )
            if admission.frame.submission
            else -1
        )
        assert position >= 0
        assert support[position].qualifications
        assert source != DefinitionId(value="substituted")
        for changed in (
            replace(admission, identity=replace(admission.identity, definitions=substituted)),
            replace(
                admission,
                support=(
                    *support[:position],
                    replace(support[position], qualifications=()),
                    *support[position + 1 :],
                ),
            ),
        ):
            with closing(sqlite3.connect(database=path)) as conn, conn:
                _ = conn.execute(
                    "UPDATE dk_discovery_run SET content=? WHERE id=?",
                    (
                        RecordCodec.encode(value=replace(original, admissions=(changed,))),
                        result.id.value,
                    ),
                )
            baseline = snapshot_rows(path)
            with pytest.raises(dk.StaleStateError, match="admission"):
                _ = await model.propose_alignment(
                    discovery_id=result.discovery_id, idempotency_key="eligible"
                )
            assert snapshot_rows(path) == baseline
    with closing(sqlite3.connect(database=path)) as conn, conn:
        _ = conn.execute(
            "UPDATE dk_discovery_run SET content=? WHERE id=?",
            (RecordCodec.encode(value=original), result.id.value),
        )
    assert (
        await model.propose_alignment(discovery_id=result.discovery_id, idempotency_key="eligible")
        == expected
    )


async def test_missing_admission_cannot_commit_preview(tmp_path: Path) -> None:
    _, result = await _connected(tmp_path)
    model = await _reopen(tmp_path)
    cases = tuple((await model.list_review_cases(reconciliation_id=result.reconciliation_id)).items)
    parent = await _group(model=model, cases=cases)
    preview = await model.preview_decision(case=parent, decision=_APPROVE)
    path = tmp_path / ".domain-kernel/state.sqlite3"
    original = stored_run(path, result)
    (admission,) = original.admissions
    for changed in (
        replace(original, admissions=()),
        replace(original, admissions=(replace(admission, binding=admission.batch_digest),)),
        replace(original, execution=()),
    ):
        with closing(sqlite3.connect(database=path)) as conn, conn:
            _ = conn.execute(
                "UPDATE dk_discovery_run SET content=? WHERE id=?",
                (RecordCodec.encode(value=changed), result.id.value),
            )
        before = snapshot_rows(path)
        with pytest.raises(dk.StaleStateError):
            _ = await model.record_decision(preview=preview, idempotency_key="held")
        assert snapshot_rows(path) == before
    with closing(sqlite3.connect(database=path)) as conn, conn:
        _ = conn.execute(
            "UPDATE dk_discovery_run SET content=? WHERE id=?",
            (RecordCodec.encode(value=original), result.id.value),
        )
    _ = await model.record_decision(preview=preview, idempotency_key="held")


@pytest.mark.parametrize("safety", [*dk.ReinvocationSafety, None])
@pytest.mark.parametrize("mode", ["ordinary", "interrupted"])
async def test_custom_reader_declaration_alone_never_reinvokes(
    tmp_path: Path,
    safety: dk.ReinvocationSafety | None,
    mode: str,
    database_backend: DatabaseBackend,
) -> None:
    with observe_transactions() as active:
        scene = ReaderScenario(declaration=safety, report=None, mode=mode, active=active)
        model, state = await _connected(tmp_path, scenario=scene, backend=database_backend)
        await calibrate(backend=database_backend, active=active, state=state)
    history = await model.get_discovery_history(run_id=state.id)
    (reader,) = history.invocations
    assert scene.entries == [reader.id]
    assert reader.outcome == ("returned" if mode == "ordinary" else "failed")
    assert reader.declares_safe is (safety is dk.ReinvocationSafety.SAFE)
    assert reader.declaration_source == ("absent" if safety is None else "descriptor")
    assert reader.declaration is safety
    assert reader.boundary == "custom"
    template, _ = conformance.inventory()
    assert reader.descriptor == replace(template.descriptor, reinvocation_safety=safety)
    assert reader.strategy.startswith("hmac-sha256:")
    assert reader.self_report is None
    assert not reader.requests
    assert not scene.provider.requests
    assert "PRIVATE-SYNTHETIC-CUSTOM-FAILURE" not in repr(state)
    assert "PRIVATE-SYNTHETIC-CUSTOM-FAILURE" not in repr(history)
    if mode == "interrupted":
        assert state.status is dk.RunStatus.FAILED
        (pending,) = history.outstanding_steps
        assert pending.dispatch == "opaque"
        (item,) = history.recovery
        assert item.duplicate_risk is dk.DuplicateRisk.POSSIBLE
        assert item.next_action is (
            dk.RecoveryAction.CHECK_PREVIOUS_ATTEMPT
            if reader.declares_safe
            else dk.RecoveryAction.STOP_RUN
        )
        assert item.repeat_plan
        assert item.repeat_plan.previous_attempt_id == reader.id.value
        assert item.repeat_plan.planned_attempt_id != reader.id.value
        assert pending.invocation_id == reader.id
        assert not pending.attempt_ids


@pytest.mark.parametrize("mode", ["observed", "foreign", "witness", "local"])
async def test_custom_report_belongs_to_one_sealed_issuance(tmp_path: Path, mode: str) -> None:
    report = dk.ReportedUsage(requests=19, input_tokens=0, elapsed_seconds=0.0)
    with observe_transactions() as active:
        scenario = ReaderScenario(
            declaration=dk.ReinvocationSafety.SAFE, report=report, mode=mode, active=active
        )
        model, state = await _connected(tmp_path, scenario=scenario)
    history = await model.get_discovery_history(run_id=state.id)
    (entry,) = history.invocations
    assert scenario.entries == [entry.id]
    assert all(item.value not in repr(history) for item in scenario.witnesses)
    if mode == "observed":
        assert state.status is dk.RunStatus.NEEDS_REVIEW
        assert entry.outcome == "returned"
        assert entry.self_report is not None
        assert entry.self_report == report
        assert entry.self_report.output_tokens is None
        first, second = entry.requests
        failed, retry = first.attempts
        (review,) = second.attempts
        assert failed.outcome == "invalid"
        assert retry.predecessor_id == failed.id
        assert retry.outcome == review.outcome == "success"
        sends = (failed, retry, review)
        assert len(scenario.provider.requests) == len(sends)
        assert all(send.report.input_tokens is None for send in sends)
        assert first.issuance == second.issuance == entry.issuance
        assert first.invocation_id == second.invocation_id == entry.id
        assert len({send.id for send in sends}) == len(sends)
        assert not history.outstanding_steps
    else:
        assert state.status is dk.RunStatus.FAILED
        assert entry.outcome == "invalid"
        assert entry.self_report is None
        assert not entry.requests
    reopened = await _reopen(tmp_path)
    assert await reopened.get_discovery_history(run_id=state.id) == history


@pytest.mark.parametrize("disposition", ["absent", "wrong", "stale", "unknown", "current"])
async def test_restored_custom_entry_uses_host_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disposition: str
) -> None:
    custom = ReaderRecorder.custom
    hold: RestoredHold | None = None

    async def restore(_self: runs.SqlAlchemyDiscoveryRuns) -> RestoredHold | None:
        return hold

    async def select(self: ReaderRecorder, *, owner: ProposalService) -> None:
        nonlocal hold
        ledger = self.writer.ledger
        match = restored(actor="reviewer", intent=ledger.intent, policy=ledger.profile.identity)
        receipt = match.receipt
        assert receipt
        hold = {
            "current": match,
            "absent": replace(match, receipt=None),
            "wrong": replace(match, origin="other"),
            "stale": replace(match, version=match.version + 1),
            "unknown": replace(
                match,
                receipt=replace(receipt, decision=replace(receipt.decision, unknown="unresolved")),
            ),
        }[disposition]
        await custom(self, owner=owner)

    monkeypatch.setattr(runs.SqlAlchemyDiscoveryRuns, "restoration", restore)
    monkeypatch.setattr(ReaderRecorder, "custom", select)
    with observe_transactions() as active:
        scene = ReaderScenario(declaration=dk.ReinvocationSafety.SAFE, report=None, active=active)
        model, state = await _connected(tmp_path, scenario=scene)
    initial = len(scene.entries)
    history = await model.get_discovery_history(run_id=state.id)
    snapshot = await model.get_discovery_run(run_id=state.id)
    assert not scene.provider.requests
    assert len(scene.entries) == initial == int(disposition == "current")
    if disposition == "current":
        assert state.discovery_id
        assert history.invocations[0].declares_safe
    else:
        assert not state.discovery_id
        assert not history.invocations
        assert snapshot.recovery[0].next_action is dk.RecoveryAction.STOP_RUN
        assert "Restored" in snapshot.recovery[0].explanation


def _observe_projection(
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    backend: DatabaseBackend,
    now: datetime,
    projected: list[dk.DiscoveryInput],
) -> None:
    request = ProposalInvocation.request

    def lease_time() -> datetime:
        return now + timedelta(minutes=2) if projected and outcome == "projection-lease" else now

    monkeypatch.setattr(type(backend.factory()), "_utc_now", staticmethod(lease_time))

    def prepare(*, owner: ProposalService) -> dk.DiscoveryInput:
        value = request(owner=owner)
        projected.append(value)
        if outcome == "projection-deadline":
            loop = asyncio.get_running_loop()
            clock = loop.time
            offset = value.deadline - clock()
            monkeypatch.setattr(loop, "time", lambda: clock() + offset)
        if outcome == "projection-stage":
            monkeypatch.setattr(execution_clock, "monotonic", lambda: 600.0)
        return value

    monkeypatch.setattr(ProposalInvocation, "request", staticmethod(prepare))


def _change_entry(
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    reader: dk.DiscoveryPipeline,
    backend: DatabaseBackend,
    projected: list[dk.DiscoveryInput],
) -> dk.DataAuthority:
    custom = ReaderRecorder.custom
    now = datetime.now(UTC)
    monkeypatch.setattr(type(backend.factory()), "_utc_now", staticmethod(lambda: now))
    tick = 0.0
    hold: RestoredHold | None = None

    authority = _ReaderAuthority()
    if outcome.startswith("projection-"):
        _observe_projection(monkeypatch, outcome, backend, now, projected)

    async def restore(_self: runs.SqlAlchemyDiscoveryRuns) -> RestoredHold | None:
        return hold

    async def checkpoint(self: ReaderRecorder, *, owner: ProposalService) -> None:
        nonlocal tick, hold
        if outcome == "held":
            ledger = self.writer.ledger
            match = restored(actor="reviewer", intent=ledger.intent, policy=ledger.profile.identity)
            hold = replace(match, receipt=None) if hold is None else match
        await custom(self, owner=owner)
        _after_custom_check(monkeypatch, outcome, reader, authority)
        if outcome in {"lookup", "lease"}:
            descriptor = reader.descriptor

            def lookup(_self: object) -> dk.PipelineDescriptor:
                if outcome == "lookup":
                    raise OSError("PRIVATE-LOOKUP")
                nonlocal now
                now += timedelta(minutes=2)
                return descriptor

            monkeypatch.setattr(type(reader), "descriptor", property(lookup))
        if outcome == "version":
            monkeypatch.setattr(reader, "descriptor", replace(reader.descriptor, version="2"))
        if outcome == "kinds":
            monkeypatch.setattr(
                reader, "descriptor", replace(reader.descriptor, kinds=(dk.DefinitionKind.UNIT,))
            )
        authority.allowed = outcome != "permission"
        tick = 600.0 if outcome == "expired" else 0.0

    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    monkeypatch.setattr(runs.SqlAlchemyDiscoveryRuns, "restoration", restore)
    monkeypatch.setattr(ReaderRecorder, "custom", checkpoint)
    return authority


class _ReaderAuthority:
    allowed: bool = True

    def allows(self, *, access: dk.DataAccess) -> bool:
        return self.allowed or access.action is not dk.DataAction.PROCESS


def _slow_descriptor(
    monkeypatch: pytest.MonkeyPatch,
    reader: dk.DiscoveryPipeline,
    authority: _ReaderAuthority,
    outcome: str,
) -> None:
    descriptor = reader.descriptor
    granted = False

    def grant(*, access: dk.DataAccess) -> bool:
        nonlocal granted
        if access.action is dk.DataAction.PROCESS:
            granted = outcome == "through-entry"
            return granted
        return True

    def lookup(_reader: object) -> dk.PipelineDescriptor:
        if granted:
            monkeypatch.setattr(execution_clock, "monotonic", lambda: 1.0)
        return descriptor

    monkeypatch.setattr(authority, "allows", grant)
    monkeypatch.setattr(type(reader), "descriptor", property(lookup))


def _after_custom_check(
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    reader: dk.DiscoveryPipeline,
    authority: _ReaderAuthority,
) -> None:
    check = ExecutionWriter.check_entry

    async def final(writer: ExecutionWriter, *, custom: bool = False) -> None:
        await check(writer, custom=custom)
        if outcome == "final-permission":
            authority.allowed = False
        if outcome in {"through-entry", "cannot-hold"}:
            _slow_descriptor(monkeypatch, reader, authority, outcome)
        if outcome == "callback-version":

            def change(*, access: dk.DataAccess) -> bool:
                if access.action is dk.DataAction.PROCESS:
                    monkeypatch.setattr(
                        reader, "descriptor", replace(reader.descriptor, version="2")
                    )
                return True

            monkeypatch.setattr(authority, "allows", change)
        if outcome == "final-version":
            monkeypatch.setattr(reader, "descriptor", replace(reader.descriptor, version="2"))

    monkeypatch.setattr(ExecutionWriter, "check_entry", final)


async def _verify_refused(
    database_backend: DatabaseBackend, other: dk.Model, result: dk.DiscoveryResult
) -> None:
    assert not result.discovery_id
    assert not result.reconciliation_id
    await _verify_no_admission(database_backend, other, result.id)
    assert "PRIVATE-LOOKUP" not in repr(result)
    (failure,) = result.failures
    assert failure.code in {"stale_state", "dispatch_denied"}


async def _verify_no_admission(
    database_backend: DatabaseBackend, other: dk.Model, run_id: dk.DiscoveryRunId
) -> None:
    assert not (await other.list_review_cases(run_id=run_id)).items
    async with database_backend.factory()() as tx, tx.begin(read_only=True):
        saved = await tx.discovery_runs.get(scope=other.scope, run_id=run_id)
        assert not saved.snapshot.discovery_id
        assert not saved.snapshot.reconciliation_id
        assert not saved.admissions
        assert saved.sealed is None


@pytest.mark.parametrize(
    "outcome",
    [
        "returned",
        "invalid",
        "failed",
        "version",
        "final-version",
        "callback-version",
        "through-entry",
        "cannot-hold",
        "final-permission",
        "kinds",
        "permission",
        "expired",
        "held",
        "lookup",
        "lease",
        "projection-deadline",
        "projection-lease",
        "projection-stage",
        "projection-eligible",
    ],
)
async def test_gateway_free_coordinated_reader(
    database_backend: DatabaseBackend, outcome: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    kinds = (dk.DefinitionKind.CONCEPT,)
    if outcome != "invalid":
        kinds += (dk.DefinitionKind.UNIT,)
    projected: list[dk.DiscoveryInput] = []
    entries: list[dk.DiscoveryInput] = []
    witnesses: list[dk.EvidenceEntry] = []

    class Reader:
        descriptor: dk.PipelineDescriptor = dk.PipelineDescriptor(
            name="warehouse", version="1", kinds=kinds
        )

        async def discover(self, *, request: dk.DiscoveryInput) -> dk.ProposalBatch:
            entries.append(request)
            if outcome == "through-entry":
                assert execution_clock.ExecutionClock().tick == 1.0
            assert not active
            current = await other.get_discovery_history(run_id=request.manifest.run_id)
            (observed,) = current.invocations
            assert observed.id == request.manifest.invocation_id
            assert observed.outcome == "entered"
            _ = await independent.create_model(
                name="writer", kind=dk.ModelKind.PROPOSED, description="Concurrent write."
            )
            assert not active
            (entry,) = (await request.reader.page(byte_limit=4096)).entries
            witnesses.append(entry)
            if outcome == "failed":
                raise RuntimeError("PRIVATE-READER-FAILURE")
            return replace(
                batch(
                    propose("order", dk.ConceptDefinition(), witness=entry.witness_id),
                    propose("mass", dk.UnitDefinition(symbol="g"), witness=entry.witness_id),
                ),
                invocation_id=request.manifest.invocation_id,
            )

    reader = Reader()
    config = database_backend.config.model_copy(
        update={"retention": dk.DataRetentionPolicy(extracted_text=True)}
    )
    client = dk.Client(
        config=config,
        actor="reviewer",
        integrations=dk.ClientIntegrations(
            discovery_pipeline=reader,
            data_authority=_change_entry(monkeypatch, outcome, reader, database_backend, projected),
            parsed_source_providers=[
                dk.ParsedSourceProvider(name="test", resolver=OfflineResolver())
            ],
        ),
    )
    project = await client.create_project(name="warehouse")
    original = await ingest(project=project, name="orders", parts=prose("Weigh orders in grams."))
    model = await project.create_model(
        name="orders", kind=dk.ModelKind.OBSERVED, description="Describe orders."
    )
    approved = await _kilogram(model)
    independent = await dk.Client(config=config, actor="reviewer").get_project(name="warehouse")
    other = await independent.get_model(name="orders")
    with (
        observe_transactions() as active,
        patch(
            "domain_kernel.discovery.application.services.extract_proposals_service.CompactDiscovery"
        ) as compact,
        patch("domain_kernel._history_access.bind_gateway") as bind,
    ):
        # C2 deliberately exercises private composition while public execution stays gated.
        extraction = project._extraction(coordinated=True)  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001
        assert extraction is not None, "A configured reader needs gateway-free extraction"
        workflow = RunDiscoveryService(
            scope=model.scope,
            resources=database_backend.factory(),
            extraction=extraction.for_discovery(),
            guidance=model._guidance,  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001
            align=model._align,  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001
        )
        command = StartDiscoveryCommand(
            actor=client.actor,
            context=await model._interpretation_context(),  # pyright: ignore[reportPrivateUsage]  # noqa: SLF001
            sources=(original.revision,),
            additional_instructions=None,
            prompt_override=None,
            idempotency_key="warehouse",
            on_progress=None,
            schema_options=dk.SchemaDiscoveryOptions(competency_questions=(QUESTION,)),
        )
        if outcome in {"lease", "projection-lease"}:
            with pytest.raises(dk.StaleStateError):
                _ = await workflow.discover(command=command)
            assert not entries
            if outcome == "projection-lease":
                (prepared,) = projected
                await _verify_no_admission(database_backend, other, prepared.manifest.run_id)
            return
        result = await workflow.discover(command=command)
        await calibrate(backend=database_backend, active=active, state=result)
        compact.assert_not_called()
        bind.assert_not_called()
    outcome = _verify_projection(outcome, projected, entries)
    if outcome not in {"returned", "invalid", "failed", "through-entry"}:
        assert not entries
        await _verify_refused(database_backend, other, result)
        if outcome != "held":
            return
        result = await workflow.resume(
            command=ResumeDiscoveryCommand(
                actor=client.actor, run_id=result.id, idempotency_key=None, on_progress=None
            )
        )

    (request,) = entries
    (witness,) = witnesses
    assert (
        request.descriptor == client.inspect_configuration().discovery_reader == reader.descriptor
    )
    await _verify_request(
        request=request,
        witness=witness,
        revision_id=original.revision.revision_id,
        model=model,
        approved=approved,
    )
    _ = await project.get_model(name="writer")
    reopened = await independent.get_model(name="orders")
    await _verify_reader_result(
        database_backend=database_backend,
        result=result,
        reopened=reopened,
        request=request,
        witness=witness,
        outcome="returned" if outcome in {"held", "through-entry"} else outcome,
        approved=approved,
    )


def _verify_projection(
    outcome: str, projected: list[dk.DiscoveryInput], entries: list[dk.DiscoveryInput]
) -> str:
    if outcome.startswith("projection-"):
        (prepared,) = projected
        if outcome == "projection-eligible":
            (entered,) = entries
            assert entered is prepared
            return "returned"
    return outcome


async def _verify_request(
    *,
    request: dk.DiscoveryInput,
    witness: dk.EvidenceEntry,
    revision_id: dk.SourceRevisionId,
    model: dk.Model,
    approved: dk.Definition,
) -> None:
    (capture,) = request.manifest.captures
    assert capture.id == witness.capture_id
    assert capture.revision_id == witness.revision_id == revision_id
    assert request.questions == (QUESTION,)
    assert request.purpose == model.info.description
    (alias,) = request.context.definitions
    assert alias.reference != approved.id
    assert alias.content.name == approved.name
    with pytest.raises(dk.EvidenceReadError) as revoked:
        _ = await request.reader.page(byte_limit=4096)
    assert revoked.value.reason is dk.EvidenceReadReason.INVOCATION_REVOKED


async def _verify_reader_result(  # noqa: PLR0913 - Compare the independent observations on reopen.
    *,
    database_backend: DatabaseBackend,
    result: dk.DiscoveryResult,
    reopened: dk.Model,
    request: dk.DiscoveryInput,
    witness: dk.EvidenceEntry,
    outcome: str,
    approved: dk.Definition,
) -> None:
    history = await reopened.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    assert invocation.id == request.manifest.invocation_id
    assert invocation.run_id == request.manifest.run_id == result.id
    assert invocation.boundary == "custom"
    assert invocation.outcome == outcome
    assert invocation.descriptor == request.descriptor
    assert not invocation.requests
    async with database_backend.factory()() as tx, tx.begin(read_only=True):
        saved = await tx.discovery_runs.get(scope=reopened.scope, run_id=result.id)
        assert saved.ledger
        assert len(saved.ledger.invocations) == 1
        if result.discovery_id:
            draft = await tx.extraction.draft(identifier=result.discovery_id, scope=reopened.scope)
            assert {p.definition.name for p in draft.proposals} == {"order", "mass"}
    assert [d.id for d in (await reopened.list_definitions()).items] == [approved.id]
    assert not (await reopened.list_versions()).items
    cases = (await reopened.list_review_cases(run_id=result.id)).items
    if outcome != "returned":
        assert result.status is dk.RunStatus.FAILED
        assert not result.discovery_id
        assert not result.reconciliation_id
        assert not saved.admissions
        assert saved.sealed is None
        assert not cases
        (failure,) = result.failures
        if outcome == "invalid":
            assert "undeclared_kind at ('proposals', 1, 'content', 'body')" in failure.message
        else:
            assert "independent reader" in failure.message
            assert "PRIVATE-READER-FAILURE" not in repr((saved, history, result))
        return
    assert result.status is dk.RunStatus.NEEDS_REVIEW, result.failures
    assert result.discovery_id
    assert result.reconciliation_id
    (admission,) = saved.admissions
    frame = admission.frame
    submission = frame.submission
    assert submission
    assert frame.draft_id == result.discovery_id
    assert frame.invocation_id == admission.identity.invocation_id == invocation.id
    assert submission.receipt.invocation_id == submission.batch.invocation_id == invocation.id
    assert submission.scope.manifest == request.manifest
    assert submission.scope.descriptor == request.descriptor
    assert all(p.citations[0].witness_id == witness.witness_id for p in submission.batch.proposals)
    assert {e.id for e in submission.evidence} == {witness.evidence_id}
    ids = dict(admission.identity.definitions)
    assert set(ids) == {"order", "mass"}
    assert len(cases) == len(ids)
    assert {case.definitions[0].id for case in cases} == set(ids.values())
    assert all(case.status is dk.CaseStatus.PENDING and case.evidence for case in cases)
