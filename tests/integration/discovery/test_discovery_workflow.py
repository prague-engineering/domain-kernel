"""Verify discovery isolation, evidence and repair through the public workflow."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch

import pytest
from pydantic import BaseModel

import domain_kernel as dk
from domain_kernel import (
    AcceptChanges,
    Client,
    ClientConfiguration,
    LangGraphDiscoveryGateway,
    ModelKind,
    ModelRequest,
    ModelResponse,
)
from domain_kernel._gateway_binding import bind_gateway
from domain_kernel.discovery.application.schemas.aggregate.verdicts import (
    Verdicts as AggregateVerificationVerdicts,
)
from domain_kernel.discovery.application.schemas.claims.verdicts import Verdicts
from domain_kernel.discovery.application.services.extract_proposals_service import (
    ExtractProposalsService,
)
from domain_kernel.discovery.application.workflows.compact_discovery import CompactDiscovery
from tests.support.discovery.create_discovery_workspace import (
    create_discovery_workspace,
)
from tests.support.discovery.handlers import traced_handlers
from tests.support.discovery.lookup import lookup_claims
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import CAPTURE_RESPONSES, fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path

    from tests.support.discovery.observations import Observations
    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_models_review_the_same_source_independently(tmp_path: Path) -> None:
    gateway = V23Gateway()
    first, revision = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    other_client = Client(
        actor="editor",
        config=ClientConfiguration(
            retention=CAPTURE_RESPONSES, base_dir=tmp_path, model_gateway=fixture_gateway(gateway)
        ),
    )
    project = await other_client.get_project(name="recruitment")
    second = await project.create_model(
        name="reference-index",
        kind=ModelKind.OBSERVED,
        description="Describe the current index of source provisions.",
    )
    first_run = await first.discover(sources=(revision,))
    second_run = await second.discover(sources=(revision,))
    (first_case,) = (await first.list_review_cases(run_id=first_run.id)).items
    (second_case,) = (await second.list_review_cases(run_id=second_run.id)).items
    assert first_case.id != second_case.id
    assert first_case.definitions[0].id != second_case.definitions[0].id
    assert first_run.context != second_run.context
    drafts = [r for r in gateway.requests if r.provider_stage == "schema-compact-draft"]
    assert drafts[0].inputs == drafts[1].inputs

    _ = await first.record_decision(
        case=first_case,
        decision=AcceptChanges(reason="Keep the local lookup code."),
    )
    assert (await second.list_review_cases(run_id=second_run.id)).items == (second_case,)
    assert (await second.compile()).content.definitions == ()
    assert len((await first.compile()).content.definitions) == 1


class _CitedClaim(BaseModel):
    claim_id: str
    kind: str
    evidence: list[dict[str, str | int]]


class _ClaimContext(BaseModel):
    claims: list[_CitedClaim]


class _Edge(BaseModel):
    edge: _CitedClaim


class _EdgeContext(BaseModel):
    edges: list[_Edge]


class _AuditAssessment(BaseModel):
    claim_id: str
    stage: str
    meaning: str
    status: str


class _AuditBatch(BaseModel):
    assessments: list[_AuditAssessment]


class _AuditTrail(BaseModel):
    batches: list[_AuditBatch]


def _field_grades(request: ModelRequest, *, edges: bool = False) -> dict[str, object]:
    payload = request.context_json or "{}"
    claims = (
        [e.edge for e in _EdgeContext.model_validate_json(payload).edges]
        if edges
        else _ClaimContext.model_validate_json(payload).claims
    )
    decisions: list[dict[str, object]] = []
    for claim in reversed(claims):
        present = {"status": "supported", "evidence": claim.evidence[0]}
        absent = {"status": "not_applicable", "evidence": None}
        roles = present if claim.kind == "relationship" else absent
        decisions.append(
            {
                "claim_id": claim.claim_id,
                "meaning": present,
                "actor": roles,
                "object": roles,
                "recipient": absent,
                "conditions": absent,
                "exceptions": absent,
                "modality": present,
                "reason": "Direct support.",
            }
        )
        if edges:
            decisions[-1]["object"] = {"status": "contradicted", "evidence": claim.evidence[0]}
            decisions[-1]["reason"] = "The object should be the provision."
    return {"verdicts": decisions}


@pytest.mark.parametrize("verification", ["fields", "aggregate"])
async def test_staged_discovery_requires_quoted_evidence_and_replays(
    tmp_path: Path, record_observation: Observations, verification: Literal["fields", "aggregate"]
) -> None:

    class Stages:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            data: dict[str, object]

            if "Check for omissions" in request.instructions:
                self.calls.append("coverage")
                data = {"claims": []}
            elif request.response_schema_json in {
                json.dumps(Verdicts.model_json_schema()),
                json.dumps(AggregateVerificationVerdicts.model_json_schema()),
            }:
                self.calls.append("verify")
                data = (
                    _field_grades(request)
                    if verification == "fields"
                    else {"verdicts": [{"index": 0, "status": "supported", "reason": "Cited."}]}
                )
            else:
                self.calls.append("extract")
                data = lookup_claims()
            return ModelResponse(output_json=json.dumps(data), model_id="local/test")

    stages = Stages()
    gateway = LangGraphDiscoveryGateway(
        retain_responses=True,
        evidence_bound=False,
        gateway=fixture_gateway(stages),
        directory=tmp_path / "private",
        profile="test-v1",
        verification=verification,
    )
    requests: list[ModelRequest] = []

    class Capture:
        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            requests.append(request)
            return await gateway.generate(request=request)

    model, revision = await create_discovery_workspace(path=tmp_path, gateway=Capture())
    with traced_handlers() as trace:
        first = await model.extract_proposals(source_revisions=[revision])
    assert [p.definition.name for p in first.proposals] == ["lookup-code"]
    assert trace == ["extract", "coverage", "verify", "repair", "reconcile", "edges"]
    assert stages.calls == ["extract", "coverage", "verify"]
    record_observation.measure(
        "execution", handlers=trace, attempts=stages.calls, result="lookup-code"
    )
    second = await model.extract_proposals(source_revisions=[revision])
    assert [p.definition.name for p in second.proposals] == ["lookup-code"]

    class Audit(BaseModel):
        claims: list[_CitedClaim]

    saved_ids = [
        Audit.model_validate_json((gateway.directory / (draft.run_id.value + ".json")).read_bytes())
        .claims[0]
        .claim_id
        for draft in (first, second)
    ]
    assert saved_ids[0] == saved_ids[1]
    assert stages.calls == ["extract", "coverage", "verify"]
    # A completed stage checkpoint can restore the same run even if its raw journal is archived.
    _ = (gateway.directory / "stages.sqlite3").rename(tmp_path / "archived.sqlite3")
    offline = LangGraphDiscoveryGateway(
        retain_responses=True,
        evidence_bound=False,
        gateway=None,
        directory=gateway.directory,
        profile="test-v1",
        verification=verification,
    )
    restored = await offline.generate(request=requests[0])
    assert "lookup-code" in restored.output_json
    assert "unfounded" not in restored.output_json
    assert not (gateway.directory / "stages.sqlite3").exists()


async def test_endpoint_check_quarantines_a_true_sentence_with_the_wrong_target(
    tmp_path: Path,
) -> None:

    class Gateway:
        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            basic = {
                "kind": "concept",
                "source": None,
                "target": None,
                "evidence": [{"quote": "This code locates a provision", "citation": 1}],
                "exceptions": [],
                "conditions": [],
                "meaning": "An internal application code.",
            }
            data: dict[str, object]
            if "Check directed endpoints" in request.instructions:
                data = _field_grades(request, edges=True)
            elif '"aliases"' in request.response_schema_json:
                data = {"aliases": []}
            elif "Verify claims" in request.instructions:
                data = _field_grades(request)
            elif "Check for omissions" in request.instructions:
                data = {"claims": []}
            else:
                data = {
                    "claims": [
                        {**basic, "name": "code", "title": "Code"},
                        {**basic, "name": "provision", "title": "Provision"},
                        {
                            **basic,
                            "kind": "relationship",
                            "name": "locates",
                            "title": "Locates",
                            "meaning": "The code locates a provision.",
                            "source": "provision",
                            "target": "code",
                        },
                    ]
                }
            return ModelResponse(output_json=json.dumps(data), model_id="local/test")

    graph = LangGraphDiscoveryGateway(
        retain_responses=True,
        evidence_bound=False,
        gateway=fixture_gateway(Gateway()),
        directory=tmp_path / "graph",
        profile="example",
        verification="fields",
    )
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=graph)
    draft = await model.extract_proposals(source_revisions=[revision])
    assert {p.definition.name for p in draft.proposals} == {"code", "provision"}
    report = (graph.directory / f"{draft.run_id.value}.json").read_text()
    assert "The object should be the provision." in report


async def test_repaired_meaning_keeps_the_original_claim_identity(tmp_path: Path) -> None:
    initial = "Every code locates every provision."
    repaired = "This code locates a provision."
    claim = {
        "kind": "concept",
        "name": "code",
        "title": "Code",
        "meaning": initial,
        "source": None,
        "target": None,
        "conditions": [],
        "exceptions": [],
        "evidence": [{"citation": 1, "quote": "This code locates a provision"}],
    }

    class Gateway:
        claimed_id: str = ""

        async def generate(self, *, request: ModelRequest) -> ModelResponse:
            data: dict[str, object]
            if "Check for omissions" in request.instructions:
                data = {"claims": []}
            elif "Repair disputed claims" in request.instructions:
                data = {"claims": [{**claim, "claim_id": self.claimed_id, "meaning": repaired}]}
            elif "Verify claims" in request.instructions:
                data = _field_grades(request)
                if not self.claimed_id:
                    verdicts = Verdicts.model_validate(data)
                    (verdict,) = verdicts.verdicts
                    self.claimed_id = verdict.claim_id
                    verdict.meaning.status = "partly_supported"
                    data = verdicts.model_dump()
            else:
                data = {"claims": [claim]}
            return ModelResponse(output_json=json.dumps(data), model_id="test")

    provider = Gateway()
    graph = LangGraphDiscoveryGateway(
        retain_responses=True,
        evidence_bound=False,
        gateway=fixture_gateway(provider),
        directory=tmp_path / "graph",
        profile="test",
        verification="fields",
    )
    model, revision = await create_discovery_workspace(path=tmp_path, gateway=graph)
    draft = await model.extract_proposals(source_revisions=[revision])
    assert [p.definition.meaning for p in draft.proposals] == [repaired]
    audit = _AuditTrail.model_validate_json(
        (graph.directory / f"{draft.run_id.value}.json").read_bytes()
    )
    assert [
        (a.stage, a.meaning, a.status, a.claim_id) for b in audit.batches for a in b.assessments
    ] == [
        ("verify", initial, "partly_supported", provider.claimed_id),
        ("repair", repaired, "supported", provider.claimed_id),
    ]


class _Reader:
    def __init__(self, *, major: int = 1) -> None:
        self.descriptor: dk.PipelineDescriptor = dk.PipelineDescriptor(
            name="local", version="1", kinds=(dk.DefinitionKind.CONCEPT,), contract_major=major
        )
        self.calls: int = 0

    async def discover(self, *, request: dk.DiscoveryInput) -> dk.ProposalBatch:
        del request
        self.calls += 1
        raise AssertionError("Setup must not invoke the reader")


async def test_custom_selection_stays_with_handles(database_backend: DatabaseBackend) -> None:
    config = database_backend.config
    gateway = V23Gateway()
    provider = Client(config=config.model_copy(update={"model_gateway": fixture_gateway(gateway)}))
    reader = _Reader()
    with patch(
        "domain_kernel.project.ExtractProposalsService", wraps=ExtractProposalsService
    ) as build:
        client = Client(
            config=config, integrations=dk.ClientIntegrations(discovery_pipeline=reader)
        )
        project = await client.create_project(name="custom")
        source = await project.ingest_source(
            name="policy",
            source=dk.Statement(
                text="Orders identify a supplier.",
                speaker=dk.Person(id=dk.PersonId(value="owner"), name="Ari", role="Buyer"),
                context="Purchases",
                form=dk.StatementForm.QUOTATION,
                intent=dk.StatementIntent.ASSERTION,
            ),
        )
        created = await project.create_model(
            name="local", kind=ModelKind.PROPOSED, description="Describe purchases."
        )
        reopened = await (await client.get_project(name="custom")).get_model(name="local")
        for model in (created, reopened):
            assert vars(model)["_discovery_pipeline"] is reader
            with pytest.raises(dk.MissingCapabilityError, match="model gateway"):
                _ = await model.extract_proposals(source_revisions=(source.revision,))
        for safety in (None, *dk.ReinvocationSafety):
            declared = replace(reader.descriptor, reinvocation_safety=safety)
            if safety is dk.ReinvocationSafety.SAFE:
                declared.require_compatible(reinvocation=True)
            else:
                with pytest.raises(dk.ProposalValidationError, match="reinvocation_safety"):
                    declared.require_compatible(reinvocation=True)
            assert reader.calls == 0
            assert not (await reopened.list_discovery_runs()).items
        assert build.call_count == len((created, reopened))
        build.reset_mock()
        _ = await (await provider.get_project(name="custom")).get_model(name="local")
        build.assert_called_once()
    assert not gateway.requests


async def test_setup_refusals_precede_registration(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    config = database_backend.config
    manual, revision = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
    gateway = V23Gateway()
    bound = config.model_copy(update={"model_gateway": fixture_gateway(gateway)})
    reader = _Reader()
    incompatible = _Reader(major=2)

    async def inventory() -> None:
        project = await Client(config=config).get_project(name="recruitment")
        model = await project.get_model(name="locators")
        assert not (await model.list_discovery_runs()).items
        assert not gateway.requests
        assert reader.calls == incompatible.calls == 0

    with pytest.raises(dk.MissingCapabilityError, match="model gateway"):
        _ = await manual.discover(sources=(revision,))
    await inventory()
    with pytest.raises(dk.ConfigurationError, match="only one"):
        _ = Client(config=bound, integrations=dk.ClientIntegrations(discovery_pipeline=reader))
    await inventory()
    with pytest.raises(dk.ProposalValidationError, match="contract_major"):
        _ = Client(
            config=config, integrations=dk.ClientIntegrations(discovery_pipeline=incompatible)
        )
    await inventory()
    gateway.supports_schema_discovery = False
    client = Client(actor="editor", config=bound)
    model = await (await client.get_project(name="recruitment")).get_model(name="locators")
    with pytest.raises(dk.MissingCapabilityError, match="structured schema discovery"):
        _ = await model.discover(sources=(revision,))
    await inventory()
    assert client.inspect_configuration().supports_schema_discovery is False
    gateway.supports_schema_discovery = True
    corrected = Client(actor="editor", config=bound)
    report = corrected.inspect_configuration()
    assert report.supports_schema_discovery is True
    assert report.discovery_reader is not None
    assert report.discovery_reader.name == "domain-kernel/schema-discovery"
    ready = await (await corrected.get_project(name="recruitment")).get_model(name="locators")
    gateway.supports_schema_discovery = False
    with pytest.raises(dk.MissingCapabilityError, match="structured schema discovery"):
        _ = await ready.discover(sources=(revision,))
    await inventory()
    gateway.supports_schema_discovery = True
    with (
        patch(
            "domain_kernel.discovery.application.services.extract_proposals_service.CompactDiscovery",
            wraps=CompactDiscovery,
        ) as compact,
        patch("domain_kernel._history_access.bind_gateway", wraps=bind_gateway) as bind,
    ):
        result = await ready.discover(sources=(revision,))
        compact.assert_called_once()
        bind.assert_called()
    await _verify_builtin(ready=ready, result=result)
    assert gateway.requests
    assert (await ready.list_discovery_runs()).items


async def _verify_builtin(*, ready: dk.Model, result: dk.DiscoveryResult) -> None:
    assert result.status is dk.RunStatus.NEEDS_REVIEW
    (entry,) = (await ready.get_discovery_history(run_id=result.id)).invocations
    assert entry.boundary == "compact"
    assert entry.outcome == "returned"
    assert entry.requests
    cases = (await ready.list_review_cases(run_id=result.id)).items
    assert cases
    assert all(case.status is dk.CaseStatus.PENDING for case in cases)


class _InvalidCapability:
    def supports_schema_discovery(self) -> bool:
        raise AssertionError("A capability method must never be called")


@pytest.mark.parametrize(
    "capability", [_InvalidCapability().supports_schema_discovery, "false", [True], 1]
)
@pytest.mark.parametrize("inspect_only", [True, False])
async def test_invalid_capability_is_unsupported(
    tmp_path: Path, database_backend: DatabaseBackend, capability: object, *, inspect_only: bool
) -> None:
    gateway = V23Gateway()
    config = database_backend.config
    with patch.object(gateway, "supports_schema_discovery", new=capability):
        if inspect_only:
            bound = config.model_copy(update={"model_gateway": fixture_gateway(gateway)})
            assert Client(config=bound).inspect_configuration().supports_schema_discovery is False
            assert not gateway.requests
            return
        model, revision = await create_discovery_workspace(
            path=tmp_path, gateway=gateway, config=config
        )
        with pytest.raises(dk.MissingCapabilityError, match="structured schema discovery"):
            _ = await model.discover(sources=(revision,))
    project = await Client(config=config).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    assert not (await reopened.list_discovery_runs()).items
    assert not gateway.requests


async def test_staged_gateway_requires_boolean_support(tmp_path: Path) -> None:
    gateway = V23Gateway()
    graph = LangGraphDiscoveryGateway(
        gateway=fixture_gateway(gateway), directory=tmp_path / "graph", profile="example"
    )
    with patch.object(gateway, "supports_schema_discovery", new="false"):
        config = ClientConfiguration(base_dir=tmp_path, model_gateway=graph)
        assert Client(config=config).inspect_configuration().supports_schema_discovery is False
        assert not gateway.requests
