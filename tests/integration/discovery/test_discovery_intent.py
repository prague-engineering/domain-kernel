"""Identify the same job from separate clients before any new gateway call."""

from __future__ import annotations

import asyncio
import inspect
import secrets
from contextlib import asynccontextmanager, nullcontext, suppress
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from development.public_api.document_ledger import report_pdf
from domain_kernel._composition import source_runtime
from domain_kernel._settings import load_settings
from domain_kernel.configuration import FilesystemReader
from domain_kernel.discovery.application.policies.logical_request_policy import LogicalRequestPolicy
from domain_kernel.discovery.application.services.execution_authority import ExecutionAuthority
from domain_kernel.discovery.application.services.extract_proposals_service import (
    ExtractProposalsService,
)
from domain_kernel.discovery.application.services.read_evidence_service import ReadEvidenceService
from domain_kernel.discovery.application.services.run_discovery_service import RunDiscoveryService
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.discovery.application.state.evidence_lease import EvidenceLease
from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
from domain_kernel.discovery.infrastructure.persistence.repositories import (
    sqlalchemy_discovery_runs as runs,
)
from domain_kernel.shared.application.idempotency.lease import Lease
from domain_kernel.shared.canonical_json import CanonicalJson
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.infrastructure.persistence.record_key import RecordKey
from domain_kernel.sources.application.capture_access import CaptureRepository
from domain_kernel.sources.application.service import Sources
from tests.support.discovery.create_discovery_workspace import (
    DISCOVERY_STATEMENT,
    create_discovery_workspace,
)
from tests.support.discovery.pipeline.fixtures import SCOPE
from tests.support.discovery.receipt_oracle import Oracle, Value, wire
from tests.support.discovery.restoration import restored
from tests.support.discovery.transaction_observation import calibrate, observe_transactions
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.evidence_reader import LIMITS
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Iterator
    from pathlib import Path

    from domain_kernel.discovery.application.commands.start_discovery_command import (
        StartDiscoveryCommand,
    )
    from domain_kernel.discovery.application.requests.extraction_request import ExtractionRequest
    from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.maintenance.contracts import RestoredHold
    from domain_kernel.sources.application.capture_access import CapturePin
    from domain_kernel.sources.domain.models import RetainedExcerpt
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_conflicting_execution_policy_cannot_recover_the_same_job(tmp_path: Path) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    first = await model.discover(sources=[source], idempotency_key="read")
    calls = len(gateway.requests)
    assert calls > 0
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(gateway),
        inference=dk.InferencePolicy(max_output_bytes=65536),
    )
    other = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    changed = await other.get_model(name="locators")

    with pytest.raises(dk.IdempotencyConflictError):
        _ = await changed.discover(sources=[source], idempotency_key="read")

    assert len(gateway.requests) == calls
    assert (await model.list_discovery_runs()).items == (first,)


async def test_retry_ordinal_is_not_part_of_the_effective_context(tmp_path: Path) -> None:
    gateway = V23Gateway(malformed=True)
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    result = await model.discover(sources=[source])

    assert result.status is dk.RunStatus.FAILED
    assert len(gateway.requests) > 1
    assert len({request.context_json for request in gateway.requests}) == 1
    assert all('"attempt"' not in (req.context_json or "") for req in gateway.requests)


async def test_experiment_requires_the_exact_parent_but_inherits_no_work(tmp_path: Path) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    first = await model.discover(sources=[source], idempotency_key="a")
    second = await model.discover(sources=[source], idempotency_key="b")
    inspected = await model.get_discovery_run(run_id=first.id)
    assert first == inspected
    calls = len(gateway.requests)
    prompt = "Include the signatory."
    experiment = await model.discover(
        sources=[source], prompt_override=prompt, experiment_from=inspected, idempotency_key="c"
    )
    assert experiment.experiment_from_id == first.id
    assert experiment.parent_run_id is None
    assert experiment.id not in (first.id, second.id)
    assert len(gateway.requests) > calls
    assert experiment.discovery_id not in (first.discovery_id, second.discovery_id)
    calls = len(gateway.requests)
    assert (
        await model.discover(
            sources=[source], prompt_override=prompt, experiment_from=inspected, idempotency_key="c"
        )
        == experiment
    )
    for parent in (second, None):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await model.discover(
                sources=[source],
                prompt_override=prompt,
                experiment_from=parent,
                idempotency_key="c",
            )
    with pytest.raises(dk.StaleStateError):
        _ = await model.discover(
            sources=[source], experiment_from=replace(inspected, version=inspected.version + 1)
        )
    assert len(gateway.requests) == calls
    assert {item.id for item in (await model.list_discovery_runs()).items} == {
        first.id,
        second.id,
        experiment.id,
    }
    # Even loss of the private key cannot turn an old experiment key into new work.
    key = tmp_path / ".domain-kernel/inference/receipt-key.sqlite3"
    await asyncio.to_thread(key.unlink)
    for parent in (second, None, inspected):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await model.discover(
                sources=[source],
                prompt_override=prompt,
                experiment_from=parent,
                idempotency_key="c",
            )
        assert not await asyncio.to_thread(key.exists)
    assert len(gateway.requests) == calls
    assert await model.get_discovery_run(run_id=experiment.id) == experiment


async def test_approved_definition_change_is_a_conflict(tmp_path: Path) -> None:
    gateway = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    run = await model.discover(sources=[source], idempotency_key="approved")
    (case,) = (await model.list_review_cases(run_id=run.id)).items
    _ = await model.record_decision(case=case, decision=dk.AcceptChanges(reason="Verified."))
    count = len(gateway.requests)

    with pytest.raises(dk.IdempotencyConflictError):
        _ = await model.discover(sources=[source], idempotency_key="approved")
    assert len(gateway.requests) == count
    assert await model.get_discovery_run(run_id=run.id) == run


class _Parent:
    """Give the first job alone a distinctive proposal and coverage manifest."""

    supports_schema_discovery: bool = True

    def __init__(self) -> None:
        self.provider: V23Gateway = V23Gateway()
        self.original: bool = True

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        response = await self.provider.generate(request=request)
        if self.original:
            return replace(
                response,
                output_json=response.output_json.replace("A lookup code", "An original depot code"),
            )
        return response


async def test_experiment_starts_over_and_only_continuation_reads_deferred_span(
    tmp_path: Path,
    database_backend: DatabaseBackend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _Parent()
    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=gateway, config=database_backend.config
    )
    discover = ExtractProposalsService.discover_schema
    split = DISCOVERY_STATEMENT.index("a provision")
    deferred = DISCOVERY_STATEMENT[split:]

    async def fixture_coverage(
        self: ExtractProposalsService,
        *,
        request: ExtractionRequest,
        intent: ExtractionIntent,
        inputs: tuple[dk.InferenceInput, ...],
        recorder: ReaderRecorder | None = None,
    ) -> dk.DiscoveryDraft | ProposalSubmission:
        # v23 no longer originates omission windows. Supply a controlled manifest before
        # the ordinary immutable source checkpoint and exercise the real continuation.
        draft = await discover(
            self, request=request, intent=intent, inputs=inputs, recorder=recorder
        )
        if request.schema_sources is not None:
            return draft
        assert isinstance(draft, dk.DiscoveryDraft)
        evidence = inputs[0].evidence[0]
        manifest = dk.DiscoveryCoverage(
            source=source,
            windows=(
                dk.DiscoveryWindow(evidence=evidence, start=0, end=split, completed=True),
                dk.DiscoveryWindow(
                    evidence=evidence,
                    start=split,
                    end=len(DISCOVERY_STATEMENT),
                    completed=False,
                    reason="Deferred by the controlled reader.",
                ),
            ),
        )
        return replace(draft, coverage=(manifest,))

    with monkeypatch.context() as patch:
        patch.setattr(ExtractProposalsService, "discover_schema", fixture_coverage)
        parent = await model.discover(sources=[source], idempotency_key="parent")
    assert parent.status is dk.RunStatus.PARTIALLY_FAILED
    parent_coverage = await model.get_discovery_coverage(run_id=parent.id, source=source)
    assert parent_coverage is not None
    assert parent_coverage.has_deferred
    _outstanding_coverage(await model.get_discovery_history(run_id=parent.id), source)
    gateway.original = False
    requests = gateway.provider.requests
    start = len(requests)
    child = await model.discover(
        sources=[source],
        experiment_from=parent,
        prompt_override="Include signatories.",
        idempotency_key="child",
    )
    split_at = len(requests)
    control = await model.discover(
        sources=[source], prompt_override="Include signatories.", idempotency_key="control"
    )
    assert child.experiment_from_id == parent.id
    assert control.experiment_from_id is None
    assert child.parent_run_id is None
    assert control.parent_run_id is None
    assert child.status is control.status is dk.RunStatus.NEEDS_REVIEW
    assert await model.get_discovery_coverage(run_id=child.id, source=source) is None
    for first, second in zip(requests[start:split_at], requests[split_at:], strict=True):
        assert first.inputs == second.inputs
        assert first.inputs[0].text.endswith(DISCOVERY_STATEMENT)
        assert first.instructions == second.instructions
        assert first.context_json == second.context_json
    for run in (parent, child, control):
        (case,) = (await model.list_review_cases(run_id=run.id)).items
        assert ("original depot" in case.definitions[0].meaning) is (run == parent)
    before = len(requests)
    continued = await _held_continuation(model, parent, requests)
    assert continued.parent_run_id == parent.id
    assert continued.prompt == parent.prompt
    assert continued.experiment_from_id is None
    assert len(requests) > before
    for item in requests[before:]:
        assert [part.text.removeprefix("[E1.1] ") for part in item.inputs] == [deferred]
    assert await model.get_discovery_coverage(run_id=parent.id, source=source) == parent_coverage
    assert await model.get_discovery_run(run_id=parent.id) == parent
    count = len(requests)
    assert (
        await model.continue_discovery(run_id=parent.id, idempotency_key="continuation")
        == continued
    )
    await _refuse_missing_continuation_key(
        model=model, parent=parent, child=continued, path=tmp_path
    )
    assert len(requests) == count


async def _held_continuation(
    model: dk.Model, parent: dk.DiscoveryResult, requests: list[dk.ModelRequest]
) -> dk.DiscoveryResult:
    before = len(requests)
    active = restored(actor="editor", intent="unrelated", policy="unrelated")

    async def restore(_self: runs.SqlAlchemyDiscoveryRuns) -> RestoredHold:
        return active

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runs.SqlAlchemyDiscoveryRuns, "restoration", restore)
        held = await model.continue_discovery(run_id=parent.id, idempotency_key="continuation")
        assert held.parent_run_id == parent.id
        assert not held.discovery_id
        assert not (await model.list_review_cases(run_id=held.id)).items
        assert len(requests) == before
        history = await model.get_discovery_history(run_id=held.id)
        assert history.intent
        assert history.policy
        active = restored(actor="editor", intent=history.intent, policy=history.policy)
        return await model.resume_discovery(run_id=held.id)


async def _refuse_missing_continuation_key(
    *, model: dk.Model, parent: dk.DiscoveryResult, child: dk.DiscoveryResult, path: Path
) -> None:
    key = path / ".domain-kernel" / "inference" / "receipt-key.sqlite3"
    backup = key.with_name("original.sqlite3")
    before = await model.get_audit_history()
    runs = await model.list_discovery_runs()
    _ = await asyncio.to_thread(key.rename, backup)
    for alias in ("continuation", "another-alias", None):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await model.continue_discovery(run_id=parent.id, idempotency_key=alias)
        assert not await asyncio.to_thread(key.exists)
        assert await model.get_audit_history() == before
        assert await model.list_discovery_runs() == runs
    _ = await asyncio.to_thread(backup.rename, key)
    assert (
        await model.continue_discovery(run_id=parent.id, idempotency_key="another-alias") == child
    )


def _outstanding_coverage(history: dk.DiscoveryHistory, source: dk.SourceRevision) -> None:
    (remaining,) = history.outstanding_steps
    assert remaining.operation == "coverage"
    assert remaining.dispatch == "local"
    assert remaining.draft_id is not None
    assert remaining.source_id == source.source_id
    assert remaining.revision_id == source.revision_id
    assert any(step.operation == "alignment" for step in history.completed_steps)


class _SinglePage:
    """Supply stable synthetic text under two actual file processing selections."""

    parser_id: str = "fixture"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        assert isinstance(descriptor, dk.PDF)
        assert content.byte_length <= limits.max_source_bytes
        page = descriptor.pages[0] if descriptor.pages else 1
        assert isinstance(page, int)
        yield dk.ParsedText(
            text=DISCOVERY_STATEMENT,
            locator=dk.DocumentSpan(page=page, start=0, end=len(DISCOVERY_STATEMENT)),
        )


def _expected_intent(
    *,
    oracle: Oracle,
    state: dk.DiscoveryResult,
    inventory: tuple[tuple[dk.SourceRevision, str], ...],
    policy: str,
    link: Value = None,
) -> str:
    approved = state.context
    return oracle.digest(
        "intent",
        (
            state.scope.project_id.value,
            state.scope.model_id.value,
            wire(
                (
                    approved.model_description,
                    tuple(approved.approved_definitions),
                    approved.reference_pack,
                    approved.baseline,
                    approved.dependencies,
                )
            ),
            tuple((wire(source), (processing,)) for source, processing in inventory),
            wire(state.prompt),
            "schema-discovery-v23",
            None,
            policy,
            link,
        ),
    )


async def test_two_sources_exact_processing_and_independent_intent(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for name in ("guide", "terms"):
        _ = (inputs / f"{name}.pdf").write_bytes(f"%PDF-1.7\n% {name}\n%%EOF".encode())
    gateway = V23Gateway()
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        readers=[FilesystemReader(name="inputs", root="inputs")],
        model_gateway=fixture_gateway(gateway),
        retention=dk.DataRetentionPolicy(extracted_text=True),
    )
    client = dk.Client(
        actor="editor",
        config=config,
        integrations=dk.ClientIntegrations(format_parsers={"pdf": _SinglePage()}),
    )
    project = await client.create_project(name="depot")
    model = await project.create_model(
        name="policy", kind=dk.ModelKind.PROPOSED, description="Delivery in České Budějovice."
    )
    first = await project.ingest_source(source=dk.PDF(path="guide.pdf", pages=[1]), name="guide")
    second = await project.ingest_source(source=dk.PDF(path="terms.pdf"), name="terms")
    sources = (first.revision, second.revision)
    questions = (
        dk.CompetencyQuestion(id="purpose", text="What code applies?"),
        dk.CompetencyQuestion(id="location", text="Where is the delivery?"),
    )
    options = dk.SchemaDiscoveryOptions(competency_questions=questions)
    state = await model.discover(
        sources=sources,
        schema_options=options,
        additional_instructions="Read both terms.",
        idempotency_key="read",
    )
    assert state.prompt.schema_options == options
    history = await model.get_discovery_history(run_id=state.id)
    assert gateway.requests
    oracle = Oracle(tmp_path)
    profile = ("host", "synthetic", None)
    delivery = oracle.digest(
        "delivery",
        (
            "schema-discovery-v23",
            profile,
            (False, False, (), ()),
            4,
            wire(
                dk.LimitReport(
                    records=tuple(
                        r
                        for r in client.inspect_configuration().limits
                        if r.path.startswith(("discovery.", "inference.", "gateway."))
                        and r.path != "inference.max_input_bytes"
                    )
                )
            ),
            524288,
            128,
        ),
    )
    policy = oracle.digest("policy", (delivery, 2097152))
    assert history.policy == policy
    assert history.key_version == oracle.version
    assert history.mechanism == "DKEX1/HMAC-SHA256"
    selected = (
        (first.revision, first.processing_fingerprint),
        (second.revision, second.processing_fingerprint),
    )
    assert history.intent == _expected_intent(
        oracle=oracle,
        state=state,
        inventory=selected,
        policy=policy,
    )
    observed = gateway.requests[0]
    assert (
        tuple(
            (part.evidence[0].source, part.evidence[0].processing.fingerprint)
            for part in observed.inputs
        )
        == selected
    )
    oracle.compare(
        request=observed,
        logical=history.invocations[0].requests[0],
        profile=profile,
        body=None,
        phase="primary",
    )
    _refuse_rebinding(owner=history.invocations[0], observed=observed)
    calls = len(gateway.requests)
    assert (
        await model.discover(
            sources=list(sources),
            schema_options=dk.SchemaDiscoveryOptions(
                competency_questions=tuple(replace(item) for item in questions),
                source_context=(),
                as_of=None,
            ),
            additional_instructions="Read both terms.",
            idempotency_key="read",
        )
        == state
    )
    for changed in (
        replace(options, competency_questions=questions[::-1]),
        replace(
            options,
            competency_questions=(replace(questions[0], text="Which code applies?"), questions[1]),
        ),
        replace(options, as_of=date(2026, 1, 1)),
    ):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await model.discover(
                sources=sources,
                schema_options=changed,
                additional_instructions="Read both terms.",
                idempotency_key="read",
            )
    for revisions, instructions in (
        (sources[::-1], "Read both terms."),
        (sources[:1], "Read both terms."),
        (sources, "Read both terms!"),
    ):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await model.discover(
                sources=revisions,
                schema_options=options,
                additional_instructions=instructions,
                idempotency_key="read",
            )
    other = await project.ingest_source_revision(
        source_id=first.source_id, source=dk.PDF(path="guide.pdf")
    )
    assert first.revision == other.revision
    assert first.processing_fingerprint != other.processing_fingerprint
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await model.discover(
            sources=sources,
            schema_options=options,
            additional_instructions="Read both terms.",
            idempotency_key="read",
        )
    assert len(gateway.requests) == calls
    assert await model.get_discovery_history(run_id=state.id) == history
    newer = await model.discover(
        sources=sources,
        schema_options=options,
        additional_instructions="Read both terms.",
        idempotency_key="different",
    )
    current = await model.get_discovery_history(run_id=newer.id)
    assert current.intent != history.intent
    assert current.intent == _expected_intent(
        oracle=oracle,
        state=newer,
        inventory=((first.revision, other.processing_fingerprint), selected[1]),
        policy=policy,
    )


def _refuse_rebinding(*, owner: dk.ReaderInvocation, observed: dk.ModelRequest) -> None:
    """Vary effective fields with fixed issuance, while trying to retain an existing ID."""
    key = ExecutionKey(version="control", secret=secrets.token_bytes(32))
    original = replace(observed, context_json='{"order":["A","B"]}')
    empty = replace(owner, requests=())

    def identity(
        request: dk.ModelRequest,
        *,
        phase: str = "primary",
        policy: str = owner.policy,
        profile: str = "depot/1",
    ) -> dk.LogicalRequest:
        return LogicalRequestPolicy.identify(
            key=key,
            owner=empty,
            request=request,
            profile=profile,
            stage_pass=phase,
            policy=policy,
            content=None,
        )

    initial = identity(original)
    saved = replace(owner, requests=(initial,))
    assert identity(replace(original, request_id="other-delivery", timeout_seconds=1.5)) == initial
    variations = (
        identity(replace(original, instructions=original.instructions + "!")),
        identity(replace(original, provider_stage="schema-compact-repair")),
        identity(replace(original, response_schema_json=original.response_schema_json + " ")),
        identity(replace(original, context_json='{"order":["B","A"]}')),
        identity(replace(original, context_json='{"order":["A","B"],"attempt":1}')),
        identity(replace(original, approved_concept_pins=(("label", "external", 1),))),
        identity(replace(original, discovery_pending_concepts=(("new", "claim", "meaning"),))),
        identity(replace(original, discovery_continuation=((1, 0, 1),))),
        identity(replace(original, inputs=tuple(reversed(original.inputs)))),
        identity(replace(original, max_output_tokens=1)),
        identity(original, phase="targeted"),
        identity(original, profile="depot/2"),
        identity(original, policy="changed"),
    )
    assert len({initial.id, *(item.id for item in variations)}) == len(variations) + 1
    for changed in variations:
        with pytest.raises(dk.IdempotencyConflictError):
            _ = LogicalRequestPolicy.bind(owner=saved, prepared=changed, expected_id=initial.id)
        with pytest.raises(dk.IdempotencyConflictError):
            _ = LogicalRequestPolicy.bind(owner=saved, prepared=replace(changed, id=initial.id))
        assert saved.requests == (initial,)
    first, second = original.inputs
    together = replace(
        first,
        evidence=(*first.evidence, *second.evidence),
    )
    swapped = replace(together, evidence=tuple(reversed(together.evidence)))
    assert identity(replace(original, inputs=(together,))) != identity(
        replace(original, inputs=(swapped,))
    )
    assert identity(replace(original, instructions="ab", response_schema_json="c")) != identity(
        replace(original, instructions="a", response_schema_json="bc")
    )


async def test_experiments_cannot_read_or_recover_across_scopes(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    gateway = V23Gateway()
    config = database_backend.config.model_copy(update={"model_gateway": fixture_gateway(gateway)})
    client = dk.Client(actor="editor", config=config)
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    first = await model.discover(
        sources=[source], prompt_override="Track the depot.", idempotency_key="read"
    )
    elsewhere = await client.create_project(name="retail")
    other = await elsewhere.create_model(
        name="locators", kind=dk.ModelKind.PROPOSED, description="Retail references."
    )
    receipt = await elsewhere.ingest_source(
        name="application-code-interview",
        source=dk.Statement(
            text=DISCOVERY_STATEMENT,
            speaker=dk.Person(id=dk.PersonId(value="developer"), name="Ari", role="Developer"),
            context="Application codes",
            form=dk.StatementForm.QUOTATION,
            intent=dk.StatementIntent.ASSERTION,
        ),
    )
    second = await other.discover(
        sources=[receipt.revision], prompt_override="Track the depot.", idempotency_key="read"
    )
    assert second.id != first.id
    assert (await other.get_discovery_history(run_id=second.id)).intent != (
        await model.get_discovery_history(run_id=first.id)
    ).intent
    first_audit = await model.get_audit_history()
    second_audit = await other.get_audit_history()
    calls = len(gateway.requests)
    with pytest.raises(dk.ScopeMismatchError):
        _ = await model.discover(
            sources=[source], idempotency_key="foreign", experiment_from=second
        )

    class DenyRead:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return not (
                access.action is dk.DataAction.READ
                and access.category is dk.DataCategory.DISCOVERY_GUIDANCE
            )

    restricted = dk.Client(
        actor="editor", config=config, integrations=dk.ClientIntegrations(data_authority=DenyRead())
    )
    limited = await (await restricted.get_project(name="recruitment")).get_model(name="locators")
    key = tmp_path / ".domain-kernel/inference/receipt-key.sqlite3"
    await asyncio.to_thread(key.unlink)
    with pytest.raises(dk.RetentionDeniedError):
        _ = await limited.discover(
            sources=[source], idempotency_key="inaccessible", experiment_from=first
        )
    assert not await asyncio.to_thread(key.exists)
    with pytest.raises(dk.StaleStateError):
        _ = await model.discover(
            sources=[source], experiment_from=replace(first, version=first.version + 1)
        )
    assert not await asyncio.to_thread(key.exists)
    for operation in (model.resume_discovery, model.continue_discovery):
        with pytest.raises(TypeError):
            _ = inspect.signature(operation).bind(run_id=first.id, experiment_from=first)
    assert (await model.list_discovery_runs()).items == (first,)
    assert (await other.list_discovery_runs()).items == (second,)
    assert first_audit == await model.get_audit_history()
    assert second_audit == await other.get_audit_history()
    assert len(gateway.requests) == calls
    fresh = await model.discover(sources=[source], idempotency_key="new")
    assert fresh.id != first.id
    assert fresh.status is dk.RunStatus.NEEDS_REVIEW
    assert await asyncio.to_thread(key.is_file)


async def test_profile_changes_refused_before_resume_or_same_key_mutation(tmp_path: Path) -> None:
    gateway = V23Gateway(malformed=True)
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    first = await model.discover(sources=[source], idempotency_key="read")
    calls = len(gateway.requests)
    original = await model.get_discovery_history(run_id=first.id)
    events = await model.get_audit_history()
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=dk.HostManagedGateway(integration_id="changed", gateway=gateway),
    )
    client = dk.Client(actor="editor", config=config)
    changed = await (await client.get_project(name="recruitment")).get_model(name="locators")
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await changed.discover(sources=[source], idempotency_key="read")
    with pytest.raises(dk.StaleStateError):
        _ = await changed.resume_discovery(run_id=first.id, idempotency_key="wrong-host")
    assert len(gateway.requests) == calls
    assert await model.get_discovery_history(run_id=first.id) == original
    assert await model.get_audit_history() == events


class _DeferredPage:
    """Defer one unit under the same processing configuration as the completed capture."""

    parser_id: str = "fixture"
    parser_version: str = "1"

    def __init__(self, *, empty: bool) -> None:
        self.empty: bool = empty

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.CoverageUnit]:
        if not self.empty:
            yield from _SinglePage().parse(content=content, descriptor=descriptor, limits=limits)
        yield dk.CoverageUnit(
            locator=dk.DocumentSpan(page=2, start=0, end=1), status=dk.CoverageStatus.DEFERRED
        )


@pytest.mark.parametrize("empty", [False, True])
async def test_resume_binds_only_completion_of_the_original_capture(
    tmp_path: Path, database_backend: DatabaseBackend, *, empty: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "guide.pdf").write_bytes(b"%PDF-1.7\n% delivery\n%%EOF")
    gateway = V23Gateway()
    config = database_backend.config.model_copy(
        update={
            "readers": (FilesystemReader(name="inputs", root="inputs"),),
            "model_gateway": fixture_gateway(gateway),
            "retention": dk.DataRetentionPolicy(extracted_text=True),
        }
    )

    def client(parser: dk.FormatParser) -> dk.Client:
        return dk.Client(
            actor="editor",
            config=config,
            integrations=dk.ClientIntegrations(format_parsers={"pdf": parser}),
        )

    project = await client(_DeferredPage(empty=empty)).create_project(name="depot")
    model = await project.create_model(
        name="policy", kind=dk.ModelKind.PROPOSED, description="Delivery terms."
    )
    descriptor = dk.PDF(path="guide.pdf")
    first = await project.ingest_source(source=descriptor, name="guide")
    start = await model.discover(sources=[first.revision], idempotency_key="read")
    history = await model.get_discovery_history(run_id=start.id)
    assert start.status is dk.RunStatus.FAILED
    assert "deferred units" in start.failures[0].message
    assert not history.invocations
    changed = _SinglePage()
    changed.parser_version = "2"
    for parser, selection in (
        (_SinglePage(), dk.PDF(path="guide.pdf", pages=[1])),
        (changed, descriptor),
    ):
        other = await client(parser).get_project(name="depot")
        _ = await other.ingest_source_revision(source_id=first.source_id, source=selection)
        saved = await other.get_model(name="policy")
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await saved.discover(sources=[first.revision], idempotency_key="read")
        refused = await saved.resume_discovery(run_id=start.id)
        assert refused.status is dk.RunStatus.FAILED
        assert not gateway.requests
    current = await client(_SinglePage()).get_project(name="depot")
    capture = await current.ingest_source_revision(source_id=first.source_id, source=descriptor)
    latest = await current.get_model(name="policy")
    assert capture.revision == first.revision
    assert capture.processing_fingerprint != first.processing_fingerprint
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await latest.discover(sources=[first.revision], idempotency_key="read")
    finished = await latest.resume_discovery(run_id=start.id)
    assert finished.status is dk.RunStatus.NEEDS_REVIEW, finished.failures
    assert (
        gateway.requests[0].inputs[0].evidence[0].processing.fingerprint
        == capture.processing_fingerprint
    )
    after = await latest.get_discovery_history(run_id=start.id)
    assert after.intent == history.intent
    assert len(after.invocations) == 1
    assert (await latest.get_discovery_history(run_id=start.id)) == after
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        saved_run = await tx.discovery_runs.get(scope=start.scope, run_id=start.id)
    assert saved_run.ledger is not None
    assert saved_run.ledger.processings == ((first.processing_fingerprint,),)
    assert saved_run.selected_processings == ((capture.processing_fingerprint,),)
    assert saved_run.tasks[0].completed_processing == capture.processing_fingerprint


async def _exact_inputs(
    path: Path, backend: DatabaseBackend, gateway: V23Gateway
) -> tuple[dk.Model, dk.Project, dk.BatchIngestionResult, dk.IngestedSource]:
    inputs = path / "inputs"
    inputs.mkdir()
    for name in ("guide", "terms"):
        _ = (inputs / f"{name}.pdf").write_bytes(report_pdf())
    config = backend.config.model_copy(
        update={
            "readers": (FilesystemReader(name="inputs", root="inputs"),),
            "model_gateway": fixture_gateway(gateway),
        }
    )
    project = await dk.Client(
        actor="editor",
        config=config,
        integrations=dk.ClientIntegrations(format_parsers={"pdf": _SinglePage()}),
    ).create_project(name="depot")
    model = await project.create_model(
        name="policy", kind=dk.ModelKind.PROPOSED, description="Delivery terms."
    )
    batch = await project.ingest_sources(
        sources=[
            dk.SourceInput(source=dk.PDF(path="guide.pdf", pages=[8]), name="guide"),
            dk.SourceInput(source=dk.PDF(path="terms.pdf", pages=[1]), name="terms"),
        ]
    )
    assert not batch.failures, batch.failures
    fourth = await project.ingest_source_revision(
        source_id=batch.successes[0].ingested_source.source_id,
        source=dk.PDF(path="guide.pdf", pages=[4]),
    )
    return model, project, batch, fourth


async def _register_exact(  # noqa: PLR0913 - Exercise selector combinations at registration.
    model: dk.Model,
    selection: object,
    *,
    sources: tuple[dk.SourceRevision, ...] = (),
    key: str = "selected",
    options: dk.SchemaDiscoveryOptions | None = None,
    after_selection: Callable[[], None] | None = None,
) -> dk.DiscoveryResult:
    # Supply the internal selector at the command boundary without extending Model.
    discover = RunDiscoveryService.discover

    async def register(
        self: RunDiscoveryService, *, command: StartDiscoveryCommand
    ) -> dk.DiscoveryResult:
        selected = replace(command, exact=selection)
        if after_selection is not None:
            after_selection()
        return await discover(self, command=selected)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RunDiscoveryService, "discover", register)
        return await model.discover(sources=sources, idempotency_key=key, schema_options=options)


async def test_exact_selection_forms(tmp_path: Path, database_backend: DatabaseBackend) -> None:
    gateway = V23Gateway()
    model, project, batch, _ = await _exact_inputs(tmp_path, database_backend, gateway)
    first, second = (item.ingested_source for item in batch.successes)
    _ = (tmp_path / "inputs/guide.pdf").write_bytes(report_pdf(pages=["Updated"]))
    newer = await project.ingest_source_revision(
        source_id=first.source_id, source=dk.PDF(path="guide.pdf")
    )
    assert first.revision != newer.revision
    single = await _register_exact(model, first)
    assert await _register_exact(model, [first]) == single
    assert await _register_exact(model, dk.BatchIngestionResult(items=batch.items[:1])) == single
    items = [first, second]
    saved = await _register_exact(model, items, key="both", after_selection=items.reverse)
    assert items == [second, first]
    assert await _register_exact(model, batch, key="both") == saved
    _ = await _register_exact(model, second, key="isolated")
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await model.discover(sources=[second.revision], idempotency_key="isolated")
    assert not gateway.requests


async def test_exact_selection_registration(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    gateway = V23Gateway()
    model, project, batch, fourth = await _exact_inputs(tmp_path, database_backend, gateway)
    eighth, other = (item.ingested_source for item in batch.successes)
    assert eighth.revision == fourth.revision
    selected = (eighth, other, fourth)
    inventory = tuple((item.revision, item.processing_fingerprint) for item in selected)
    later = await project.ingest_source_revision(
        source_id=eighth.source_id, source=dk.PDF(path="guide.pdf", pages=[6])
    )
    assert later.processing_fingerprint not in {p for _, p in inventory}
    state = await _register_exact(model, selected)
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        run = await tx.discovery_runs.get(scope=state.scope, run_id=state.id)
        assert tuple(task.source for task in run.tasks) == tuple(s for s, _ in inventory)
        assert run.ledger is not None
        row = RecordKey(
            project_id=state.scope.project_id.value,
            model_id=state.scope.model_id.value,
            identifier=state.id.value,
            version=state.version,
        )
        assert row.matches(value=run)
        assert not row.matches(value=replace(run, ledger=None))
        assert (
            run.selected_processings == run.ledger.processings == tuple((p,) for _, p in inventory)
        )
        assert isinstance(tx.sources, CaptureRepository)
        pins = [await tx.sources.pin_capture(inspected=item) for item in selected]
        assert run.ledger.intent == _expected_intent(
            oracle=Oracle(tmp_path),
            state=state,
            inventory=inventory,
            policy=run.ledger.profile.identity,
            link=("exact", wire(tuple((pin.identity, pin.coverage) for pin in pins))),
        )
        for task, pin, page in zip(run.tasks, pins, (8, 1, 4), strict=True):
            assert task.exact_identity == pin.identity
            assert task.exact_coverage == pin.coverage
            assert task.exact_coverage is not None
            assert [
                unit.locator.page
                for unit in task.exact_coverage
                if isinstance(unit.locator, dk.DocumentSpan)
                and unit.status is dk.CoverageStatus.PROCESSED
            ] == [page]
    for operation in (model.resume_discovery, model.continue_discovery):
        with pytest.raises(dk.StaleStateError):
            _ = await operation(run_id=state.id)
    assert not gateway.requests
    assert (await model.list_discovery_runs()).items == (state,)


async def test_exact_selection_duplicates(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    gateway = V23Gateway()
    model, _, batch, fourth = await _exact_inputs(tmp_path, database_backend, gateway)
    eighth, other = (item.ingested_source for item in batch.successes)
    for duplicate in (eighth, replace(eighth)):
        with pytest.raises(ValueError, match="distinct exact captures"):
            _ = await _register_exact(model, [eighth, other, duplicate])
    assert not (await model.list_discovery_runs()).items
    state = await _register_exact(model, [eighth, other, fourth])
    assert (await model.list_discovery_runs()).items == (state,)
    assert not gateway.requests
    _ = await model.discover(sources=[other.revision])
    assert gateway.requests


async def test_exact_selection_batches(tmp_path: Path, database_backend: DatabaseBackend) -> None:
    gateway = V23Gateway()
    model, project, batch, _ = await _exact_inputs(tmp_path, database_backend, gateway)
    failed = await project.ingest_sources(
        sources=[dk.SourceInput(name="missing", source=dk.PDF(path="missing.pdf"))]
    )
    assert failed.failures
    mixed = dk.BatchIngestionResult(items=(*batch.items, *failed.items))
    for selection in ((), dk.BatchIngestionResult(items=()), failed, mixed):
        with pytest.raises(ValueError, match=r"nonempty|failed"):
            _ = await _register_exact(model, selection)
    assert not (await model.list_discovery_runs()).items
    state = await _register_exact(model, [item.ingested_source for item in mixed.successes])
    assert (await model.list_discovery_runs()).items == (state,)
    assert not gateway.requests


async def test_exact_selection_refusals(tmp_path: Path, database_backend: DatabaseBackend) -> None:
    gateway = V23Gateway()
    model, project, batch, fourth = await _exact_inputs(tmp_path, database_backend, gateway)
    first, second = (item.ingested_source for item in batch.successes)
    with pytest.raises(ValueError, match="selector"):
        _ = await _register_exact(model, first, sources=(first.revision,))
    with pytest.raises(TypeError):
        _ = await _register_exact(model, [first, second.revision])
    with pytest.raises(dk.ScopeMismatchError):
        _ = await _register_exact(
            model,
            replace(
                first,
                revision=replace(first.revision, project_id=dk.ProjectId(value="elsewhere")),
                evidence=(),
                intake=None,
            ),
        )
    for invalid in (
        replace(first, evidence=()),
        replace(first, evidence=(), intake=None, processing_fingerprint="absent"),
    ):
        with pytest.raises(dk.EvidenceUnavailableError):
            _ = await _register_exact(model, [second, invalid])
    assert not (await model.list_discovery_runs()).items
    original = await _register_exact(model, batch)
    assert await _register_exact(model, [replace(first), second]) == original
    _ = (tmp_path / "inputs/guide.pdf").write_bytes(report_pdf(pages=["Changed"]))
    newer = await project.ingest_source_revision(
        source_id=first.source_id, source=dk.PDF(path="guide.pdf")
    )
    for changed in ([second, first], [newer, second], [fourth, second]):
        with pytest.raises(dk.IdempotencyConflictError):
            _ = await _register_exact(model, changed)
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await model.discover(sources=batch.revisions, idempotency_key="selected")
    assert (await model.list_discovery_runs()).items == (original,)
    assert not gateway.requests


async def test_exact_selection_coverage_registered_reader_order(
    tmp_path: Path, database_backend: DatabaseBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = V23Gateway()
    model, project, _, fourth = await _exact_inputs(tmp_path, database_backend, gateway)
    status = dk.CoverageStatus.EMPTY

    def parse(
        _self: _SinglePage,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.CoverageUnit]:
        assert isinstance(descriptor, dk.PDF)
        assert tuple(descriptor.pages or ()) == (3,)
        assert content.byte_length <= limits.max_source_bytes
        yield dk.CoverageUnit(locator=dk.DocumentSpan(page=3, start=0, end=1), status=status)

    monkeypatch.setattr(_SinglePage, "parse", parse)
    source = dk.PDF(path="guide.pdf", pages=[3])
    first = await project.ingest_source_revision(source_id=fourth.source_id, source=source)
    original = await _register_exact(model, first)
    status = dk.CoverageStatus.UNREADABLE
    later = await project.ingest_source_revision(source_id=fourth.source_id, source=source)
    assert first.revision == later.revision
    assert first.processing_fingerprint == later.processing_fingerprint
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        assert isinstance(tx.sources, CaptureRepository)
        before = await tx.sources.pin_capture(inspected=first)
        after = await tx.sources.pin_capture(inspected=later)
        assert before.identity != after.identity
        assert before.coverage != after.coverage
        saved = await tx.discovery_runs.get(scope=original.scope, run_id=original.id)
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await _register_exact(model, later)
    assert await _register_exact(model, first) == original
    assert (await model.list_discovery_runs()).items == (original,)
    assert saved.tasks[0].exact_identity == before.identity
    assert saved.tasks[0].exact_coverage == before.coverage
    both = await _register_exact(model, [first, later], key="both")
    async with factory() as tx, tx.begin(read_only=True):
        reopened = await tx.discovery_runs.get(scope=both.scope, run_id=both.id)
    assert tuple(task.exact_identity for task in reopened.tasks) == (
        before.identity,
        after.identity,
    )
    assert tuple(task.exact_coverage for task in reopened.tasks) == (
        before.coverage,
        after.coverage,
    )
    async with _registered(database_backend, reopened) as service:
        assert [c.coverage for c in service.manifest.captures] == [before.coverage, after.coverage]
        assert [c.id.value for c in service.manifest.captures] == [
            before.identity.value,
            after.identity.value,
        ]
    assert not gateway.requests


async def test_exact_selection_parent(tmp_path: Path, database_backend: DatabaseBackend) -> None:
    model, _, _, fourth = await _exact_inputs(tmp_path, database_backend, V23Gateway())
    state = await _register_exact(model, fourth)
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        run = await tx.discovery_runs.get(scope=state.scope, run_id=state.id)
    altered = replace(state, experiment_from_id=dk.DiscoveryRunId(value="earlier"))
    content = RecordCodec.encode(value=run).replace(
        CanonicalJson.encode(value=RecordCodec.to_value(value=state)),
        CanonicalJson.encode(value=RecordCodec.to_value(value=altered)),
    )
    assert content != RecordCodec.encode(value=run)
    with pytest.raises(ValueError, match="experiment"):
        _ = RecordCodec.decode(content=content, expected=type(run))


async def test_exact_selection_zero_units(
    tmp_path: Path, database_backend: DatabaseBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    model, project, _, fourth = await _exact_inputs(tmp_path, database_backend, V23Gateway())

    def empty_parse(_self: _SinglePage, **_kwargs: object) -> Iterator[dk.CoverageUnit]:
        return iter(())

    monkeypatch.setattr(_SinglePage, "parse", empty_parse)
    capture = await project.ingest_source_revision(
        source_id=fourth.source_id, source=dk.PDF(path="guide.pdf", pages=[3])
    )
    original = await _register_exact(model, capture)
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        reopened = await tx.discovery_runs.get(scope=original.scope, run_id=original.id)
    assert reopened.tasks[0].exact_coverage == ()
    assert await _register_exact(model, capture) == original


@asynccontextmanager
async def _registered(
    backend: DatabaseBackend,
    run: DiscoveryRun,
    limits: dk.EvidenceReadLimits = LIMITS,
    *,
    candidate: DiscoveryRun | None = None,
) -> AsyncGenerator[ReadEvidenceService]:
    factory = backend.factory()
    operation = ExecutionAuthority.advancement(run)
    async with factory() as tx, tx.begin():
        lease = await tx.operations.claim(invocation=operation, owner="reader")
    assert isinstance(lease, Lease)
    authority = EvidenceLease(resources=factory, operation=operation, lease=lease)
    readers = (FilesystemReader(name="inputs", root="inputs"),)
    config = backend.config.model_copy(update={"readers": readers})
    sources = Sources(
        project_id=operation.project_id,
        resources=factory,
        runtime=source_runtime(
            settings=load_settings(config=config),
            integrations=dk.ClientIntegrations(format_parsers={"pdf": _SinglePage()}),
        ),
    )
    try:
        async with ReadEvidenceService.open_evidence(
            lease=authority,
            sources=sources,
            selections=candidate or run,
            limits=limits,
            context=SubmissionService.context(
                run=run, descriptor=SCOPE.descriptor, approved=SCOPE.context
            ),
        ) as service:
            assert service.lease is authority
            yield service
    finally:
        with suppress(dk.StaleStateError):
            async with factory() as tx, tx.begin():
                await tx.operations.release(invocation=operation, lease=authority.current)


async def _registration(
    path: Path, backend: DatabaseBackend
) -> tuple[DiscoveryRun, tuple[dk.IngestedSource, ...], V23Gateway]:
    gateway = V23Gateway()
    model, project, batch, fourth = await _exact_inputs(path, backend, gateway)
    eighth, other = (item.ingested_source for item in batch.successes)
    selected = eighth, other, fourth
    options = dk.SchemaDiscoveryOptions(
        source_context=(dk.DiscoverySourceContext(revision=eighth.revision, role="policy"),)
    )
    state = await _register_exact(model, selected, options=options)
    _ = await project.ingest_source_revision(
        source_id=eighth.source_id, source=dk.PDF(path="guide.pdf", pages=[6])
    )
    factory = backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        return await tx.discovery_runs.get(scope=state.scope, run_id=state.id), selected, gateway


async def test_registered_reader_order(tmp_path: Path, database_backend: DatabaseBackend) -> None:
    run, selected, gateway = await _registration(tmp_path, database_backend)
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        assert isinstance(tx.sources, CaptureRepository)
        pins = [await tx.sources.pin_capture(inspected=item) for item in selected]
    async with _registered(database_backend, run) as service:
        reader = dk.EvidenceReader(service=service)
        cursor = None
        for header, pin, item, role in zip(
            service.manifest.captures, pins, selected, ("policy", "unknown", "policy"), strict=True
        ):
            assert header.id.value == pin.identity.value
            assert header.processing_fingerprint == item.processing_fingerprint
            assert header.source_role == role
            page = await reader.page(byte_limit=4096, cursor=cursor)
            assert page.capture_id == header.id
            assert page.coverage == header.coverage == pin.coverage
            (entry,) = page.entries
            assert entry.source_role == role
            assert entry.evidence_id == item.evidence[0].id
            assert entry.part == dk.ParsedText(
                text=DISCOVERY_STATEMENT, locator=item.evidence[0].locator
            )
            cursor = page.next_cursor
        assert cursor is None
    assert not gateway.requests


@pytest.mark.parametrize("change", ["substitute", "omit", "reverse", "role"])
async def test_registered_reader_correspondence_with_persisted_selection(
    tmp_path: Path, database_backend: DatabaseBackend, change: str
) -> None:
    gateway = V23Gateway()
    model, _, batch, fourth = await _exact_inputs(tmp_path, database_backend, gateway)
    first, second = (item.ingested_source for item in batch.successes)
    original = await _register_exact(model, (first, second))
    selection = {
        "substitute": (first, fourth),
        "omit": (first,),
        "reverse": (second, first),
        "role": (first, second),
    }[change]
    options = dk.SchemaDiscoveryOptions(
        source_context=(dk.DiscoverySourceContext(revision=first.revision, role="policy"),)
    )
    alternate = await _register_exact(
        model, selection, key="alternate", options=options if change == "role" else None
    )
    factory = database_backend.factory()
    async with factory() as tx, tx.begin(read_only=True):
        run = await tx.discovery_runs.get(scope=original.scope, run_id=original.id)
        other = await tx.discovery_runs.get(scope=alternate.scope, run_id=alternate.id)
    assert run.ledger is not None
    assert other.ledger is not None
    prompt = replace(run.snapshot.prompt, schema_options=other.snapshot.prompt.schema_options)
    candidate = replace(
        run,
        tasks=other.tasks,
        ledger=replace(run.ledger, processings=other.ledger.processings),
        snapshot=replace(run.snapshot, prompt=prompt),
    )
    with pytest.raises(dk.EvidenceReadError) as error:
        async with _registered(database_backend, run, candidate=candidate):
            pytest.fail("Delivered a different registration under the original lease")
    assert error.value.reason is dk.EvidenceReadReason.CAPTURE_NOT_AUTHORIZED
    async with _registered(database_backend, run) as service:
        assert len(service.manifest.captures) == len(batch.successes)
        page = await dk.EvidenceReader(service=service).page(byte_limit=4096)
        assert page.entries[0].evidence_id == first.evidence[0].id
    assert not gateway.requests


async def test_registered_reader_correspondence(
    tmp_path: Path, database_backend: DatabaseBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, _, gateway = await _registration(tmp_path, database_backend)
    first, other, last = run.tasks
    absent = replace(other.source, source_id=dk.SourceId("absent"))
    for invalid in (
        replace(run, ledger=None),
        replace(run, snapshot=replace(run.snapshot, id=dk.DiscoveryRunId("foreign"))),
        replace(run, tasks=(first, replace(other, exact_identity=last.exact_identity), last)),
        replace(run, tasks=(first, other, replace(last, exact_coverage=()))),
        replace(run, tasks=(first, replace(other, source=absent), last)),
    ):
        with pytest.raises(dk.EvidenceReadError) as error:
            async with _registered(database_backend, run, candidate=invalid):
                pytest.fail("Delivered an unverified registration")
        assert error.value.reason is dk.EvidenceReadReason.CAPTURE_NOT_AUTHORIZED
    async with _registered(database_backend, run, replace(LIMITS, max_page_reads=1)) as service:
        reader = dk.EvidenceReader(service=service)
        _ = await reader.page(byte_limit=4096)
        with pytest.raises(dk.EvidenceReadError) as error:
            _ = await reader.page(byte_limit=4096)
        assert error.value.reason is dk.EvidenceReadReason.PAGE_READ_LIMIT
    monkeypatch.setattr(
        "domain_kernel.discovery.application.services.read_evidence_service.MAX_MANIFEST_BYTES", 1
    )
    with pytest.raises(dk.EvidenceReadError) as error:
        async with _registered(database_backend, run):
            pytest.fail("Delivered an oversized manifest")
    assert error.value.reason is dk.EvidenceReadReason.MATERIALIZATION_LIMIT
    assert not gateway.requests


async def test_registered_reader_revocation_takeover(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    run, _, _ = await _registration(tmp_path, database_backend)
    async with _registered(database_backend, run) as service:
        reader = dk.EvidenceReader(service=service)
        identity = service.manifest.invocation_id
        await service.lease.renew()
        first = await reader.page(byte_limit=4096)
        assert first.entries
        assert first.next_cursor
        assert service.manifest.invocation_id == identity
        factory = database_backend.factory()
        operation = service.lease.operation
        async with factory() as tx, tx.begin():
            await tx.operations.release(invocation=operation, lease=service.lease.current)
            assert isinstance(await tx.operations.claim(invocation=operation, owner="other"), Lease)
        with pytest.raises(dk.EvidenceReadError) as error:
            _ = await reader.page(byte_limit=4096, cursor=first.next_cursor)
        assert error.value.reason is dk.EvidenceReadReason.LEASE_LOST
        assert service.usage.witnesses == 1


@pytest.mark.parametrize("exit_mode", ["normal", "error", "cancel"])
async def test_registered_reader_revocation(
    tmp_path: Path,
    database_backend: DatabaseBackend,
    monkeypatch: pytest.MonkeyPatch,
    exit_mode: str,
) -> None:
    run, _, _ = await _registration(tmp_path, database_backend)
    started, drained = asyncio.Event(), asyncio.Event()

    async def hold(_self: Sources, *, pin: CapturePin) -> tuple[RetainedExcerpt, ...]:
        assert pin.revision == run.tasks[0].source
        started.set()
        try:
            _ = await asyncio.Event().wait()
        finally:
            drained.set()
        return ()

    monkeypatch.setattr(Sources, "load_capture", hold)
    expected = RuntimeError if exit_mode == "error" else asyncio.CancelledError
    reader = pending = None
    with nullcontext() if exit_mode == "normal" else pytest.raises(expected):
        async with _registered(database_backend, run) as service:
            reader = dk.EvidenceReader(service=service)
            pending = asyncio.create_task(reader.page(byte_limit=4096))
            async with asyncio.timeout(10):
                _ = await started.wait()
            if exit_mode == "error":
                raise RuntimeError
            if exit_mode == "cancel":
                raise asyncio.CancelledError
    assert reader is not None
    assert pending is not None
    assert drained.is_set()
    with pytest.raises(asyncio.CancelledError):
        _ = await pending
    with pytest.raises(dk.EvidenceReadError) as error:
        _ = await reader.page(byte_limit=4096)
    assert error.value.reason is dk.EvidenceReadReason.INVOCATION_REVOKED


async def test_registered_reader_transactions(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    run, _, _ = await _registration(tmp_path, database_backend)
    client = dk.Client(actor="other", config=database_backend.config)
    project = await client.get_project(name="depot")
    with observe_transactions() as active:
        await calibrate(backend=database_backend, active=active, state=run.snapshot)
        async with _registered(database_backend, run) as service:
            assert not active
            async with asyncio.timeout(10):
                _ = await project.create_model(
                    name="independent", kind=dk.ModelKind.PROPOSED, description="Can commit."
                )
            assert not active
            assert (await dk.EvidenceReader(service=service).page(byte_limit=4096)).entries
