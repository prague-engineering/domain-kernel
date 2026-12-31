"""Exercise extraction, guarded replay and failure recovery with a detached gateway."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING, TypedDict, final

import pytest

import domain_kernel as dk
from domain_kernel import (
    Client,
    ClientConfiguration,
    ConceptDefinition,
    DatabaseCompatibilityError,
    DefinitionStatus,
    DiscoveryDraftId,
    DispatchDeniedError,
    IdempotencyConflictError,
    InferenceError,
    LocalReplayGateway,
    MissingCapabilityError,
    ModelId,
    ModelRequest,
    ModelResponse,
)
from domain_kernel._database import SQLiteSettings, SQLiteUnitOfWorkFactory
from domain_kernel._journal_payloads import Journal
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
from domain_kernel.discovery.infrastructure.persistence.proposal_batch import _ProposalBatch
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.database_schema_error import DatabaseSchemaError
from domain_kernel.shared.infrastructure.persistence.repositories import (
    sqlalchemy_idempotency_repository as idempotency,
)
from tests.support.discovery.create_discovery_workspace import (
    DISCOVERY_STATEMENT,
    create_discovery_workspace,
)
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import CAPTURE_RESPONSES, fixture_gateway
from tests.support.modeling.attribution import AUTHOR
from tests.support.removal_restart import verify_in_fresh_process

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


_RESPONSE = (
    '{"concepts":[{"name":"application-code","display_name":"Application code",'
    '"meaning":"A lookup code for a reviewed provision.","citations":[1],"confidence":null}],'
    '"relationships":[]}'
)


@final
class _Gateway:
    batch_proposals: bool = False

    def __init__(self, *, result: str = _RESPONSE, failures: int = 0) -> None:
        self.result = result
        self.failures = failures
        self.requests: list[ModelRequest] = []

    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if len(self.requests) <= abs(self.failures):
            if self.failures < 0:
                raise InferenceError(retryable=True)
            raise DispatchDeniedError(retryable=True)
        return ModelResponse(
            output_json=self.result,
            model_id="stored/test-model",
            input_tokens=16,
            output_tokens=24,
        )


class _Selection(TypedDict):
    idempotency_key: str
    additional_instructions: str
    prompt_override: str


async def test_confidential_guidance_precedes_reads_and_run_registration(tmp_path: Path) -> None:
    provider = _Gateway()
    model, revision = await create_discovery_workspace(
        path=tmp_path,
        gateway=provider,
        config=ClientConfiguration(
            base_dir=tmp_path, retention=dk.DataRetentionPolicy.confidential()
        ),
    )
    with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
        _ = await model.extract_proposals(
            source_revisions=[revision],
            additional_instructions="confidential instructions",
            prompt_override="held override",
        )
    assert provider.requests == []
    assert not (await model.list_discovery_runs()).items
    assert (await model.extract_proposals(source_revisions=[revision])).proposals


async def test_extraction_uses_the_same_gateway_and_reopens_exact_draft(tmp_path: Path) -> None:
    gateway = _Gateway(failures=1)
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    arguments: _Selection = {
        "idempotency_key": "first-extraction",
        "additional_instructions": "Include the lookup code.",
        "prompt_override": "Draft application-owned meanings.",
    }
    draft = await model.extract_proposals(source_revisions=[revision], **arguments)
    first, retried = gateway.requests
    assert retried == first
    assert first.instructions == "Draft application-owned meanings."
    assert DISCOVERY_STATEMENT not in first.instructions
    assert first.inputs[0].text == DISCOVERY_STATEMENT
    assert "internal lookup codes" in (first.context_json or "")
    (proposal,) = draft.proposals
    assert type(proposal.definition.body) is ConceptDefinition
    assert proposal.evidence[0].source == revision
    assert proposal.definition.status is DefinitionStatus.PROPOSED
    assert draft.provenance.provider_model_id == "stored/test-model"
    assert draft.provenance.input_tokens is not None
    assert not (await model.list_review_cases()).items
    assert not (await model.list_discovery_runs()).items

    reopened = await Client(
        actor="editor",
        config=ClientConfiguration(
            base_dir=tmp_path,
            model_gateway=fixture_gateway(gateway),
        ),
    ).get_project(name="recruitment")
    again = await reopened.get_model(name="locators")
    assert await again.extract_proposals(source_revisions=[revision], **arguments) == draft
    assert gateway.requests == [first, retried]
    with pytest.raises(IdempotencyConflictError):
        _ = await again.extract_proposals(
            source_revisions=[revision],
            idempotency_key="first-extraction",
            prompt_override="Draft application-owned meanings.",
            additional_instructions="Changed even though the override wins.",
        )
    with pytest.raises(ValueError, match="nonblank"):
        _ = await again.extract_proposals(
            source_revisions=[revision],
            prompt_override=" ",
        )
    assert gateway.requests == [first, retried]


@pytest.mark.parametrize(
    "damage", ["prompt", "batch_prompt", "run", "context", "source", "fingerprint"]
)
async def test_extraction_replay_requires_its_captured_intent(tmp_path: Path, damage: str) -> None:
    gateway = _Gateway()
    gateway.batch_proposals = damage == "batch_prompt"
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    original = await model.extract_proposals(
        source_revisions=[source],
        additional_instructions="Keep codes.",
        idempotency_key="original",
    )
    donor = await model.extract_proposals(
        source_revisions=[source],
        additional_instructions="Keep names.",
        idempotency_key="donor",
    )
    config = ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(gateway))
    writer = Client(actor="editor", config=config)
    _ = await writer.create_project(name="warm")
    path = tmp_path / ".domain-kernel/state.sqlite3"
    transactions = SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
    async with transactions() as transaction, transaction.begin(read_only=True):
        assert (
            await transaction.extraction.draft(identifier=original.id, scope=model.scope)
            == original
        )
    with closing(sqlite3.connect(database=path)) as conn, conn:
        if damage in {"prompt", "batch_prompt"}:
            field = (
                "$.record.fields." + ("draft.fields." if gateway.batch_proposals else "") + "prompt"
            )
            _ = conn.execute(
                """UPDATE dk_extraction SET result=CAST(json_replace(CAST(result AS TEXT), ?,
                    json((SELECT json_extract(CAST(result AS TEXT), ?) FROM dk_extraction
                          WHERE identity=?))) AS BLOB) WHERE identity=?""",
                (field, field, donor.id.value, original.id.value),
            )
        else:
            rows: list[tuple[bytes]] = conn.execute(
                "SELECT intent FROM dk_extraction WHERE identity=?", (original.id.value,)
            ).fetchall()
            ((content,),) = rows
            intent = RecordCodec.decode(content=content, expected=ExtractionIntent)
            changed = {
                "run": replace(intent, run_id=donor.run_id),
                "context": replace(intent, context=replace(intent.context, workspace_revision=999)),
                "source": replace(intent, source_revisions=(replace(source, byte_length=0),)),
                "fingerprint": replace(intent, processing_fingerprint=donor.processing_fingerprint),
            }[damage]
            _ = conn.execute(
                "UPDATE dk_extraction SET intent=? WHERE identity=?",
                (RecordCodec.encode(value=changed), original.id.value),
            )
        assert conn.execute("SELECT changes()").fetchone() == (1,)

    before = await asyncio.to_thread(path.read_bytes)
    requests = tuple(gateway.requests)
    with pytest.raises(DatabaseCompatibilityError) as invalid:
        async with transactions() as transaction, transaction.begin(read_only=True):
            _ = await transaction.extraction.draft(identifier=original.id, scope=model.scope)
    for reader in (writer, Client(actor="editor", config=config)):
        report = await reader.inspect_database()
        assert report.record_family == "extraction_result"
        assert report.record_id == original.id.value
        assert invalid.value.inspection == report
        with pytest.raises(DatabaseCompatibilityError):
            _ = await reader.create_project(name="forbidden")
    with pytest.raises(DatabaseCompatibilityError):
        _ = await model.extract_proposals(
            source_revisions=[source],
            additional_instructions="Keep codes.",
            idempotency_key="original",
        )
    assert tuple(gateway.requests) == requests
    assert before == await asyncio.to_thread(path.read_bytes)


@pytest.mark.parametrize("damage", ["model", "revision"])
async def test_proposal_batch_requires_the_reserved_model_and_corpus(
    tmp_path: Path, damage: str
) -> None:
    gateway = _Gateway()
    gateway.batch_proposals = True
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    draft = await model.extract_proposals(source_revisions=[source], idempotency_key="original")
    client = Client(actor="editor", config=ClientConfiguration(base_dir=tmp_path))
    _ = await client.create_project(name="warm")
    path = tmp_path / ".domain-kernel/state.sqlite3"
    with closing(sqlite3.connect(database=path)) as conn, conn:
        rows: list[tuple[str, bytes]] = conn.execute(
            "SELECT identity, result FROM dk_extraction WHERE identity<>?", (draft.id.value,)
        ).fetchall()
        ((identity, content),) = rows
        batch = RecordCodec.decode(
            content=content, expected=_ProposalBatch, root_type=_ProposalBatch
        )
        (proposal,) = batch.proposals
        scope, evidence = proposal.scope, proposal.evidence
        if damage == "model":
            scope = replace(scope, model_id=ModelId(value="another-model"))
        else:
            (citation,) = evidence
            other = replace(source, byte_length=source.byte_length + 1)
            evidence = (
                replace(
                    citation, source=other, processing=replace(citation.processing, source=other)
                ),
            )
        definition = replace(proposal.definition, scope=scope, evidence=evidence)
        changed = replace(proposal, scope=scope, evidence=evidence, definition=definition)
        payload = RecordCodec.encode(
            value=replace(batch, proposals=(changed,)), root_type=_ProposalBatch
        )
        assert (
            conn.execute(
                "UPDATE dk_extraction SET result=? WHERE identity=?", (payload, identity)
            ).rowcount
            == 1
        )

    before = await asyncio.to_thread(path.read_bytes)
    requests = tuple(gateway.requests)
    report = await client.inspect_database()
    assert report.record_family == "extraction_result"
    transactions = SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
    with pytest.raises(DatabaseCompatibilityError) as invalid:
        async with transactions() as transaction, transaction.begin(read_only=True):
            _ = await transaction.extraction.draft(identifier=draft.id, scope=model.scope)
    assert invalid.value.inspection == report
    with pytest.raises(DatabaseCompatibilityError):
        _ = await model.extract_proposals(source_revisions=[source], idempotency_key="original")
    with pytest.raises(DatabaseCompatibilityError):
        _ = await client.create_project(name="forbidden")
    assert tuple(gateway.requests) == requests
    assert before == await asyncio.to_thread(path.read_bytes)


@pytest.mark.parametrize(
    "damage", ["prompt_pair", "legacy_prompt", "inline", "batch", "same_request", "same_batch"]
)
async def test_extraction_rejects_another_outcome_in_the_same_scope(
    tmp_path: Path, damage: str
) -> None:
    gateway = _Gateway()
    gateway.batch_proposals = damage in ("batch", "same_batch")
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    original = await model.extract_proposals(
        source_revisions=[source],
        additional_instructions="Keep codes.",
        idempotency_key="original",
    )
    gateway.result = _RESPONSE.replace("application-code", "other-code")
    donor = await model.extract_proposals(
        source_revisions=[source],
        additional_instructions="Keep codes." if damage.startswith("same") else "Keep names.",
        idempotency_key="donor",
    )
    assert original.proposals != donor.proposals
    assert (original.processing_fingerprint == donor.processing_fingerprint) == damage.startswith(
        "same"
    )
    config = ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(gateway))
    writer = Client(actor="editor", config=config)
    path = tmp_path / ".domain-kernel/state.sqlite3"
    key = original.id.value
    if damage == "legacy_prompt":
        with closing(sqlite3.connect(database=path)) as conn, conn:
            assert (
                conn.execute(
                    """UPDATE dk_operation SET result_kind='discovery_draft', result_version=NULL
                       WHERE result_id=?""",
                    (key,),
                ).rowcount
                == 1
            )
    assert (
        await model.extract_proposals(
            source_revisions=[source],
            additional_instructions="Keep codes.",
            idempotency_key="original",
        )
        == original
    )
    _ = await writer.create_project(name="warm")
    with closing(sqlite3.connect(database=path)) as conn, conn:
        if gateway.batch_proposals:
            rows: list[tuple[str, bytes]] = conn.execute(
                """SELECT identity, result FROM dk_extraction WHERE identity<>?
                   AND intent=(SELECT intent FROM dk_extraction WHERE identity=?)""",
                (key, key),
            ).fetchall()
            ((key, raw),) = rows
            batch = RecordCodec.decode(
                content=raw, expected=_ProposalBatch, root_type=_ProposalBatch
            )
            content = RecordCodec.encode(
                value=replace(batch, proposals=tuple(donor.proposals)), root_type=_ProposalBatch
            )
        elif damage in ("prompt_pair", "legacy_prompt"):
            intent_rows: list[tuple[bytes]] = conn.execute(
                "SELECT intent FROM dk_extraction WHERE identity=?", (key,)
            ).fetchall()
            ((raw,),) = intent_rows
            intent = RecordCodec.decode(content=raw, expected=ExtractionIntent)
            assert (
                conn.execute(
                    "UPDATE dk_extraction SET intent=? WHERE identity=?",
                    (RecordCodec.encode(value=replace(intent, prompt=donor.prompt)), key),
                ).rowcount
                == 1
            )
            content = RecordCodec.encode(value=replace(original, prompt=donor.prompt))
        else:
            content = RecordCodec.encode(value=replace(original, proposals=donor.proposals))
        assert (
            conn.execute(
                "UPDATE dk_extraction SET result=? WHERE identity=?", (content, key)
            ).rowcount
            == 1
        )

    before = await asyncio.to_thread(path.read_bytes)
    requests = tuple(gateway.requests)
    transactions = SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=path))
    for reader in (writer, Client(actor="editor", config=config)):
        report = await reader.inspect_database()
        assert report.record_family == "extraction_result"
        with pytest.raises(DatabaseCompatibilityError):
            async with transactions() as transaction, transaction.begin(read_only=True):
                _ = await transaction.extraction.draft(identifier=original.id, scope=model.scope)
        current = await (await reader.get_project(name="recruitment")).get_model(name="locators")
        with pytest.raises(DatabaseCompatibilityError):
            _ = await current.extract_proposals(
                source_revisions=[source],
                additional_instructions="Keep codes.",
                idempotency_key="original",
            )
        with pytest.raises(DatabaseCompatibilityError):
            await reader.initialize_database()
        with pytest.raises(DatabaseCompatibilityError):
            _ = await reader.create_project(name="forbidden")
        assert tuple(gateway.requests) == requests
        assert before == await asyncio.to_thread(path.read_bytes)


async def test_extraction_completion_requires_the_reserved_context(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    model, source = await create_discovery_workspace(
        path=tmp_path, gateway=_Gateway(), config=database_backend.config
    )
    original = await model.extract_proposals(source_revisions=[source])
    draft = replace(original, id=DiscoveryDraftId(value="pending"))
    intent = ExtractionIntent(
        id=draft.id,
        run_id=draft.run_id,
        source_revisions=(source,),
        context=draft.context,
        processing_fingerprint=draft.processing_fingerprint,
        prompt=draft.prompt,
    )
    transactions = database_backend.factory()
    async with transactions() as transaction, transaction.begin():
        await transaction.extraction.reserve(intent=intent)

    changed = replace(draft, context=replace(draft.context, workspace_revision=999))
    with pytest.raises(DatabaseCompatibilityError) as invalid:
        async with transactions() as transaction, transaction.begin():
            await transaction.extraction.complete(draft=changed)
    assert invalid.value.record_family == "extraction_intent"
    async with transactions() as transaction, transaction.begin():
        await transaction.extraction.complete(draft=draft)
    async with transactions() as transaction, transaction.begin(read_only=True):
        assert await transaction.extraction.draft(identifier=draft.id, scope=model.scope) == draft


@pytest.mark.parametrize(
    "output",
    [
        '{"concepts":',
        _RESPONSE.replace('"citations":[1]', '"citations":[]'),
        _RESPONSE.replace('"citations":[1]', '"citations":[2]'),
        _RESPONSE.replace('"confidence":null', '"confidence":null,"approved":true'),
    ],
)
async def test_malformed_responses_do_not_become_drafts(tmp_path: Path, output: str) -> None:
    gateway = _Gateway(result=output)
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    with pytest.raises(InferenceError, match="Review provider output"):
        _ = await model.extract_proposals(
            source_revisions=[revision],
            idempotency_key="recover",
        )
    assert len(gateway.requests) == 1
    gateway.result = _RESPONSE
    recovered = await model.extract_proposals(
        source_revisions=[revision],
        idempotency_key="recover",
    )
    assert len(recovered.proposals) == 1


async def test_a_configured_gateway_is_required_only_for_extraction(tmp_path: Path) -> None:
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=None)
    with pytest.raises(MissingCapabilityError, match="model gateway"):
        _ = await model.extract_proposals(source_revisions=[revision])
    case = await model.propose_definition(
        name="manual-code",
        meaning="An authored code.",
        body=ConceptDefinition(),
        reason="Review independently.",
    )
    assert case.definitions


@pytest.mark.parametrize(
    ("output", "code", "path"),
    [
        (_RESPONSE.replace("[1]", "[2]"), "invalid_citation", ("concepts", 0, "citations", 0)),
        (
            _RESPONSE.replace("null", '"secret-value"'),
            "invalid_confidence",
            ("concepts", 0, "confidence"),
        ),
        (_RESPONSE.replace('"name":', '"name2":'), "invalid_shape", ("concepts", 0, "name")),
        (
            _RESPONSE.replace(
                '"relationships":[]',
                '"relationships":[{"name":"links","source":"application-code","target":"secret-value","display_name":"Link","meaning":"Link","citations":[1],"confidence":null}]',
            ),
            "unknown_endpoint",
            ("relationships", 0, "target"),
        ),
    ],
)
async def test_standalone_extraction_reports_the_invalid_field(
    tmp_path: Path, output: str, code: str, path: tuple[str | int, ...]
) -> None:
    model, revision = await create_discovery_workspace(
        path=tmp_path, gateway=_Gateway(result=output)
    )
    with pytest.raises(InferenceError) as caught:
        _ = await model.extract_proposals(source_revisions=[revision])
    issue = caught.value.issue
    assert issue is not None
    assert issue.path[-len(path) :] == path
    assert issue.code == code
    assert "secret-value" not in issue.message


async def test_raw_response_replay_preserves_the_failed_field_without_inference(
    tmp_path: Path,
) -> None:

    provider = _Gateway(result=_RESPONSE.replace("[1]", "[9]"))
    path = tmp_path / "private" / "responses.sqlite3"
    recorder = LocalReplayGateway(
        retain_responses=True, path=path, profile="test-model-1", gateway=fixture_gateway(provider)
    )
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=recorder)
    with pytest.raises(InferenceError) as caught:
        _ = await model.extract_proposals(source_revisions=[revision])
    assert caught.value.issue is not None
    assert caught.value.issue.code == "invalid_citation"
    offline = LocalReplayGateway(retain_responses=True, path=path, profile="test-model-1")
    response = await offline.generate(request=provider.requests[0])
    assert response.output_json == provider.result
    assert path.stat().st_mode & 0o077 == 0
    assert len(provider.requests) == 1


@pytest.mark.parametrize("seconds", [None, 950])
async def test_standalone_handoff_has_only_its_call_timer(
    tmp_path: Path, seconds: int | None
) -> None:
    provider = _Gateway()
    model, source = await create_discovery_workspace(
        path=tmp_path,
        gateway=provider,
        config=ClientConfiguration(
            base_dir=tmp_path,
            inference=dk.InferencePolicy(
                call_timeout_seconds=seconds, stage_timeout_seconds=1, run_timeout_seconds=1
            ),
        ),
    )
    assert (await model.extract_proposals(source_revisions=[source])).proposals
    (request,) = provider.requests
    assert request.timeout_seconds == seconds


@pytest.mark.parametrize("seconds", [None, 300])
async def test_external_timeout_survives_journal_reopen(
    tmp_path: Path, seconds: int | None
) -> None:
    entries: list[ModelRequest] = []

    class Timeout:
        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            entries.append(request)
            raise TimeoutError

    path = tmp_path / "response.db"
    recorder = LocalReplayGateway(
        path=path, profile="external", retain_responses=True, gateway=fixture_gateway(Timeout())
    )
    model, source = await create_discovery_workspace(
        path=tmp_path,
        gateway=recorder,
        config=ClientConfiguration(
            base_dir=tmp_path,
            retention=CAPTURE_RESPONSES,
            inference=dk.InferencePolicy(call_timeout_seconds=seconds),
        ),
    )
    with pytest.raises(InferenceTimeoutError) as failure:
        _ = await model.extract_proposals(source_revisions=[source])
    (request,) = entries
    assert request.timeout_seconds == seconds
    offline = LocalReplayGateway(path=path, profile="external", retain_responses=True)
    with pytest.raises(InferenceTimeoutError) as replay:
        _ = await offline.generate(request=request)
    for error in (failure.value, replay.value):
        assert error.timeout_seconds is None
        assert error.setting == "gateway"
        assert "gateway timeout" in str(error)
        assert "seconds" not in str(error)
    assert entries == [request]


async def test_journal_does_not_redispatch_an_uncertain_or_unretained_call(tmp_path: Path) -> None:
    broken = _Gateway(failures=-1)
    path = tmp_path / "receipt.db"
    journal = LocalReplayGateway(path=path, profile="test", gateway=fixture_gateway(broken))
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=journal)
    with pytest.raises(InferenceError, match="unresolved"):
        _ = await model.extract_proposals(source_revisions=[revision])
    assert len(broken.requests) == 1
    request = broken.requests[0]
    redacted = LocalReplayGateway(
        path=path, profile="digest-only", gateway=fixture_gateway(broken), retain_responses=False
    )
    _ = await redacted.generate(request=request)
    with pytest.raises(InferenceError, match="fingerprint"):
        _ = await LocalReplayGateway(path=path, profile="digest-only").generate(request=request)
    assert _RESPONSE.encode() not in path.read_bytes()


@pytest.mark.parametrize("interrupt", ["before", "after", "none"])
async def test_project_removal_preserves_approved_evidence_and_receipts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupt: str,
    database_backend: DatabaseBackend,
) -> None:
    provider = _Gateway()
    path = tmp_path / "private" / "responses.sqlite3"
    gateway = LocalReplayGateway(
        path=path, profile="freight", gateway=fixture_gateway(provider), retain_responses=True
    )
    policy = dk.DataRetentionPolicy(model_requests=True, model_responses=True)
    config = database_backend.config.model_copy(update={"retention": policy})
    model, revision = await create_discovery_workspace(
        path=tmp_path, gateway=gateway, config=config
    )
    draft = await model.extract_proposals(source_revisions=[revision])
    before = draft.proposals[0].evidence[0]

    settings = config.model_copy(update={"model_gateway": fixture_gateway(gateway)})

    async def reopen() -> dk.Project:
        return await dk.Client(actor="editor", config=settings).get_project(name="recruitment")

    proposal = await model.propose_definition(
        support=dk.ProposedSupport(origin=AUTHOR),
        name="delivery-rule",
        meaning="Keep chilled goods below 4 °C.",
        body=dk.ConceptDefinition(),
        reason="State the depot requirement.",
    )
    _ = await model.record_decision(case=proposal, decision=dk.AcceptChanges(reason="Approved."))
    preparation = await model.prepare_publication(idempotency_key="prepare")
    publication = await model.publish(
        publication=preparation,
        version="1.0.0",
        reason="Reviewed depot requirement.",
        idempotency_key="publish",
    )
    initial_history = await model.get_review_history(case_id=proposal.id)
    project = await reopen()
    observed = await project.inspect_retained_data(source_revision=revision)
    target = next(
        item.reference for item in observed.items if item.category is dk.DataCategory.MODEL_RESPONSE
    )
    replayed = await project.replay_response(payload=target)
    assert replayed.output_json == provider.result
    plan = await project.plan_data_removal(targets=(target,))
    await _interrupt_removal(
        client=dk.Client(actor="editor", config=settings),
        plan=plan,
        interrupt=interrupt,
        replayed=replayed,
        monkeypatch=monkeypatch,
    )
    project = await reopen()
    receipt = await project.remove_data(plan=plan, idempotency_key="remove-reply")
    assert receipt.verified
    if interrupt == "after":
        await verify_in_fresh_process(
            config=config, project=project, actor="editor", receipt=receipt
        )
    restart = await reopen()
    assert await restart.remove_data(plan=plan, idempotency_key="remove-reply") == receipt
    assert await restart.verify_data_removal(removal_id=receipt.id) == receipt
    await _check_removal_audit(project=restart, receipt=receipt, reply=provider.result)
    with pytest.raises(dk.ReplayUnavailableError):
        _ = await restart.replay_response(payload=target)
    with pytest.raises(dk.ReplayUnavailableError):
        _ = await gateway.generate(request=provider.requests[0])
    assert len(provider.requests) == 1
    assert (await restart.get_evidence(evidence=before)).excerpt == DISCOVERY_STATEMENT
    restored = await restart.get_model(name="locators")
    assert (await restored.get_version(version="1.0.0")).serialize() == publication.serialize()
    assert await restored.get_review_history(case_id=proposal.id) == initial_history
    assert initial_history.items
    await _check_independent_request_removal(
        observed=observed, restart=restart, path=path, config=config
    )


async def _check_removal_audit(
    *, project: dk.Project, receipt: dk.RemovalResult, reply: str
) -> None:
    history = await project.get_audit_history()
    removal = [row for row in history.items if row.action is dk.AuditAction.REMOVE_RETAINED_DATA]
    assert [row.outcome for row in removal].count(dk.AuditOutcome.STARTED) == 1
    assert [row.outcome for row in removal].count(dk.AuditOutcome.SUCCEEDED) == 1
    (start,) = (row for row in removal if row.outcome is dk.AuditOutcome.STARTED)
    (done,) = (row for row in removal if row.outcome is dk.AuditOutcome.SUCCEEDED)
    assert done.actor == start.actor == "editor"
    assert done.parent_id == start.id
    assert start.id.value == receipt.id
    for event in (start, done):
        assert event.reason
        assert reply not in event.reason
        assert DISCOVERY_STATEMENT not in event.reason


async def _check_independent_request_removal(
    *, observed: dk.RetainedData, restart: dk.Project, path: Path, config: dk.ClientConfiguration
) -> None:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            """SELECT digest IS NOT NULL,payload IS NULL,request IS NOT NULL
            FROM responses JOIN captures USING(key)"""
        ).fetchall() == [(1, 1, 1)]
    request_copy = next(
        item.reference for item in observed.items if item.category is dk.DataCategory.MODEL_REQUEST
    )
    followup = await restart.plan_data_removal(targets=(request_copy,))
    removed = await restart.remove_data(plan=followup, idempotency_key="remove-request")
    assert removed.verified
    await verify_in_fresh_process(config=config, project=restart, actor="editor", receipt=removed)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("""SELECT digest IS NOT NULL,payload IS NULL,request IS NULL
            FROM responses JOIN captures USING(key)""").fetchall() == [(1, 1, 1)]
    assert DISCOVERY_STATEMENT.encode() not in await asyncio.to_thread(path.read_bytes)


async def _interrupt_removal(
    *,
    client: dk.Client,
    plan: dk.RemovalPlan,
    interrupt: str,
    replayed: dk.ModelResponse,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if interrupt != "none":
        project = await client.get_project(name="recruitment")
        (target,) = plan.targets
        remove = Journal.remove

        def pause(self: Journal, *, target: dk.PayloadReference) -> None:
            if interrupt == "after":
                remove(self, target=target)
            raise InterruptedError

        with monkeypatch.context() as fault:
            fault.setattr(Journal, "remove", pause)
            with pytest.raises(InterruptedError):
                _ = await project.remove_data(plan=plan, idempotency_key="remove-reply")
        project = await client.get_project(name="recruitment")
        if interrupt == "before":
            assert await project.replay_response(payload=target) == replayed
        else:
            with pytest.raises(dk.ReplayUnavailableError):
                _ = await project.replay_response(payload=target)


async def test_current_host_rights_can_withdraw_guidance_or_statement_access(
    tmp_path: Path,
) -> None:
    provider = V23Gateway()
    _, revision = await create_discovery_workspace(path=tmp_path, gateway=provider)

    class Restriction:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return (access.action, access.category) not in {
                (dk.DataAction.READ, dk.DataCategory.STATEMENT),
                (dk.DataAction.RETAIN, dk.DataCategory.DISCOVERY_GUIDANCE),
            }

    project = await dk.Client(
        actor="editor",
        config=dk.ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(provider)),
        integrations=dk.ClientIntegrations(data_authority=Restriction()),
    ).get_project(name="recruitment")
    model = await project.get_model(name="locators")
    with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
        _ = await model.discover(
            sources=[revision], additional_instructions="Do not store this workflow guidance."
        )
    with pytest.raises(dk.RetentionDeniedError, match="source data"):
        _ = await model.extract_proposals(source_revisions=[revision])
    assert not (await model.list_discovery_runs()).items
    assert not provider.requests


@pytest.mark.parametrize("workspace_failure", [True, False])
async def test_replay_can_retry_after_correcting_private_guard_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, workspace_failure: bool
) -> None:
    provider = _Gateway()
    gateway = LocalReplayGateway(
        path=tmp_path / "private" / "test.sqlite3", profile="fixture", gateway=provider
    )
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    state = tmp_path / ".domain-kernel" / "inference"
    state.mkdir(exist_ok=True)

    async def unavailable(
        _self: idempotency.SqlAlchemyIdempotencyRepository, *, attempt: Invocation
    ) -> bool:
        del attempt
        raise DatabaseSchemaError(message="Simulated failure before acquiring the guard.")

    with monkeypatch.context() as patch:
        if workspace_failure:
            patch.setattr(
                idempotency.SqlAlchemyIdempotencyRepository, "reserve_dispatch", unavailable
            )
        else:
            state.chmod(0o755)
        with pytest.raises(dk.DispatchDeniedError):
            _ = await model.extract_proposals(source_revisions=[revision], idempotency_key="single")
    assert not provider.requests
    state.chmod(0o700)
    draft = await model.extract_proposals(source_revisions=[revision], idempotency_key="single")
    assert draft.proposals
    assert len(provider.requests) == 1


async def test_withdrawing_guidance_reads_blocks_inspection_and_resume(tmp_path: Path) -> None:
    provider = V23Gateway(malformed=True)
    original, revision = await create_discovery_workspace(path=tmp_path, gateway=provider)
    instructions = "Consider the confidential ship schedule."
    run = await original.discover(
        sources=[revision], additional_instructions=instructions, idempotency_key="run"
    )
    assert run.status is dk.RunStatus.FAILED
    provider.requests.clear()

    class NoGuidanceReads:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return (access.action, access.category) != (
                dk.DataAction.READ,
                dk.DataCategory.DISCOVERY_GUIDANCE,
            )

    for gateway in (None, fixture_gateway(provider)):
        client = dk.Client(
            actor="editor",
            config=ClientConfiguration(base_dir=tmp_path, model_gateway=gateway),
            integrations=dk.ClientIntegrations(data_authority=NoGuidanceReads()),
        )
        project = await client.get_project(name="recruitment")
        model = await project.get_model(name="locators")
        with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
            _ = await model.get_discovery_run(run_id=run.id)
        with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
            _ = await model.list_discovery_runs()
        with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
            _ = await model.resume_discovery(run_id=run.id)
        if gateway is not None:
            with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
                _ = await model.discover(
                    sources=[revision], additional_instructions=instructions, idempotency_key="run"
                )
    assert not provider.requests
    assert (
        await original.get_discovery_run(run_id=run.id)
    ).prompt.additional_instructions == instructions


async def test_guidance_write_does_not_authorize_replaying_a_stored_draft(tmp_path: Path) -> None:
    class WriteOnly:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return (access.action, access.category) != (
                dk.DataAction.READ,
                dk.DataCategory.DISCOVERY_GUIDANCE,
            )

    provider = _Gateway()
    _, revision = await create_discovery_workspace(path=tmp_path, gateway=None)
    client = dk.Client(
        actor="editor",
        config=ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(provider)),
        integrations=dk.ClientIntegrations(data_authority=WriteOnly()),
    )
    project = await client.get_project(name="recruitment")
    model = await project.get_model(name="locators")

    async def extract() -> dk.DiscoveryDraft:
        return await model.extract_proposals(
            source_revisions=[revision],
            additional_instructions="Find the route.",
            idempotency_key="one",
        )

    assert (await extract()).proposals
    with pytest.raises(dk.RetentionDeniedError, match="discovery_guidance"):
        _ = await extract()
    assert len(provider.requests) == 1


async def test_opaque_host_stage_budget_is_an_upper_bound_until_execution(tmp_path: Path) -> None:
    class Host:
        supports_schema_discovery: bool = True
        probes: int = 0

        @property
        def discovery_stage_attempts(self) -> int:
            self.probes += 1
            return 1

        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            return await provider.generate(request=request)

    provider = V23Gateway(malformed=True)
    host = Host()
    _, revision = await create_discovery_workspace(path=tmp_path, gateway=None)
    client = dk.Client(
        actor="editor",
        config=ClientConfiguration(base_dir=tmp_path, model_gateway=fixture_gateway(host)),
    )
    limit = client.inspect_configuration().limits["discovery.max_attempts"]
    assert host.probes == 0
    assert limit.state is dk.LimitState.UPPER_BOUND
    sdk_ceiling = 4
    assert limit.effective == sdk_ceiling
    assert any(c.state is dk.LimitState.UNKNOWN for c in limit.constraints)
    project = await client.get_project(name="recruitment")
    model = await project.get_model(name="locators")
    assert (await model.discover(sources=[revision])).status is dk.RunStatus.FAILED
    assert len(provider.requests) == 1
