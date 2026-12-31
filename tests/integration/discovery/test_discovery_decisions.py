"""Exercise the built-in Decisions route through public discovery and review."""

from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
from contextlib import closing
from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, Literal, override

import pytest
from pydantic import TypeAdapter

from domain_kernel import (
    CaseStatus,
    Client,
    ClientConfiguration,
    ClientIntegrations,
    DiscoveryStage,
    DiscoveryStageRoute,
    InferenceAccess,
    InferenceDestination,
    InferenceError,
    LangGraphDiscoveryGateway,
    LiteLLMGateway,
    ModelGateway,
    ModelKind,
    ModelRequest,
    ModelResponse,
    Person,
    PersonId,
    RelationshipDefinition,
    Statement,
    StatementForm,
    StatementIntent,
)
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.schemas.decisions.audit import Audit
from domain_kernel.discovery.infrastructure import litellm_gateway, openai_decisions
from domain_kernel.discovery.infrastructure.checkpoint.stage_checkpoints import StageCheckpoints
from domain_kernel.discovery.infrastructure.decisions import gate
from tests.support.discovery.coordinated_observations import coordinated_observations
from tests.support.discovery.delivery import Capture
from tests.support.discovery.offline import NO_MATCH, copy_checkpoints, observe, restored
from tests.support.inference import (
    CAPTURE_RESPONSES,
    SYNTHETIC_LUNA,
    SyntheticAuthority,
    fixture_gateway,
    select_transport,
    synthetic_access,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from domain_kernel.shared.json_value import JsonValue
    from tests.support.discovery.observations import Observations

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_MAP = TypeAdapter(dict[str, object])
_ROWS = TypeAdapter(list[dict[str, object]])
_PAIRS = (
    ("Aster", "approves", "Docket"),
    ("Cedar", "opens", "Ledger"),
    ("Rowan", "sends", "Parcel"),
    ("Hazel", "signs", "Invoice"),
    ("Birch", "reviews", "Register"),
)
_SCOPE = "Verify the directed responsibilities stated by the owner."
_DEADLINE = 5
# Journal and workspace reservations share the stage budget with the simulated call.
_TIMEOUT_STAGE_SECONDS = 2.0
_ELIGIBLE_COUNT = 2
type _Setting = Literal[
    "default",
    "opt-out",
    "custom",
    "foreign",
    "mixed",
    "expired",
    "timeout",
    "classifier-deadline",
    "partial",
    "failed-fallback",
]


def _fixture_claims() -> tuple[str, list[dict[str, object]]]:
    claims: list[dict[str, object]] = []
    sentences: list[str] = []
    for subject, action, target in _PAIRS:
        meaning = f"{subject} {action} {target}."
        text = meaning if subject != "Rowan" else "If dispatched, Rowan sends Parcel."
        sentences.append(text)
        for name in (subject, target):
            definition = name if subject != "Hazel" or name != target else "Archived invoice."
            claims.append(
                {
                    "kind": "concept",
                    "name": name.lower(),
                    "title": name,
                    "meaning": definition,
                    "source": None,
                    "target": None,
                    "conditions": [],
                    "exceptions": [],
                    "evidence": [{"citation": 1, "quote": name}],
                }
            )
        conditions = (
            []
            if subject != "Rowan"
            else [
                {"text": "If dispatched", "evidence": [{"citation": 1, "quote": "If dispatched"}]}
            ]
        )
        claims.append(
            {
                "kind": "relationship",
                "name": f"{subject.lower()}-{action}-{target.lower()}",
                "title": meaning,
                "meaning": meaning,
                "source": (target if subject == "Birch" else subject).lower(),
                "target": (subject if subject == "Birch" else target).lower(),
                "conditions": conditions,
                "exceptions": [],
                "evidence": [{"citation": 1, "quote": text}],
            }
        )
    return " ".join(sentences), claims


def _answer_packet(*, body: JsonValue, setting: _Setting) -> tuple[object, str]:
    packet = _MAP.validate_python(body)
    assert packet["model"] == "gpt-6-luna"
    questions = _ROWS.validate_python(packet["questions"])
    assert len(questions) == _ELIGIBLE_COUNT
    assert "Aster approves Docket." in str(questions[0]["instructions"])
    assert "Cedar opens Ledger." in str(questions[1]["instructions"])
    replies = [
        {
            "type": "choice",
            "name": row["name"],
            "choice": "SUPPORTED",
            "probabilities": [
                {"value": "SUPPORTED", "probability": support},
                {"value": "CONTRADICTED", "probability": 0.01},
                {"value": "INSUFFICIENT_EVIDENCE", "probability": round(0.99 - support, 2)},
            ],
        }
        for row, support in zip(questions, (0.9, 0.89), strict=True)
    ]
    return {
        "answers": replies[:1] if setting == "partial" else replies,
        "usage": {"input_tokens": 40, "output_tokens": 8},
    }, "fixture-request"


class _CustomProvider(ModelGateway):
    supports_schema_discovery: bool = True

    def __init__(self, *, transport: LiteLLMGateway) -> None:
        self.transport: LiteLLMGateway = transport

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        return await self.transport.generate(request=request)


@pytest.mark.parametrize(
    "setting",
    [
        "default",
        "opt-out",
        "custom",
        "foreign",
        "mixed",
        "expired",
        "timeout",
        "classifier-deadline",
        "partial",
        "failed-fallback",
    ],
)
async def test_default_decisions_and_fallback_in_public_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, setting: _Setting
) -> None:
    await _exercise(tmp_path=tmp_path, monkeypatch=monkeypatch, setting=setting)


async def test_classifier_cannot_inherit_response_capture_when_not_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _exercise(tmp_path=tmp_path, monkeypatch=monkeypatch, setting="default", retain=False)
    for name in ("stages.sqlite3", "endpoint-decisions.sqlite3"):
        path = tmp_path / "audit" / name
        assert path.is_file()
        with closing(sqlite3.connect(path)) as db:
            rows = db.execute(
                """SELECT digest IS NOT NULL, payload IS NULL, request IS NULL
                FROM responses JOIN captures USING (key)"""
            ).fetchall()
        assert rows
        assert set(rows) == {(1, 1, 1)}
    assert not list((tmp_path / "audit").rglob("*.json"))


async def test_offline_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record_observation: Observations
) -> None:
    def deny(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Unexpected network access")

    monkeypatch.setattr(socket.socket, "connect", deny)
    await _exercise(
        tmp_path=tmp_path, monkeypatch=monkeypatch, setting="default", offline=record_observation
    )


async def _exercise(  # noqa: PLR0915 - Keep the existing default transport fixture identical for both journeys.
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: _Setting,
    offline: Observations | None = None,
    retain: bool = True,
) -> None:
    attempts: list[str] = []
    text, claims = _fixture_claims()
    endpoint_requests: list[list[str]] = []
    sent: list[dict[str, object]] = []

    async def completion(**kwargs: object) -> object:
        attempts.append("model")
        assert kwargs["model"] == "openai/gpt-6-luna"
        assert kwargs["reasoning_effort"] == "xhigh"
        messages = _ROWS.validate_python(kwargs["messages"])
        context = _MAP.validate_json(TypeAdapter(str).validate_python(messages[-1]["content"]))
        packet = _MAP.validate_python(context["interpretation_context"])
        if "claims" in packet or "edges" in packet:
            raw = _ROWS.validate_python(packet.get("claims", packet.get("edges")))
            if "edges" in packet:
                endpoint_requests.append(
                    [
                        TypeAdapter(str).validate_python(_MAP.validate_python(row["edge"])["name"])
                        for row in raw
                    ]
                )
                if setting == "failed-fallback":
                    raise TimeoutError
            output = {
                "verdicts": [
                    {"index": i, "status": "supported", "reason": "Directly stated."}
                    for i in range(len(raw))
                ]
            }
        else:
            output = {"claims": [] if "prior_claims" in packet else claims}
        return {
            "model": "gpt-6-luna",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output)}}],
        }

    accepted = asyncio.Event()
    release = asyncio.Event()
    classify = _classification(
        attempts=attempts, sent=sent, setting=setting, accepted=accepted, release=release
    )
    _expire_gate(monkeypatch, setting)
    monkeypatch.setattr(LiteLLMGateway, "_completion", staticmethod(select_transport(completion)))
    monkeypatch.setattr(openai_decisions.OpenAIDecisions, "post", staticmethod(classify))
    transport = LiteLLMGateway(
        access=SYNTHETIC_LUNA,
        api_key="fixture-key",
        reasoning_effort="xhigh",
        api_base="https://provider.example.invalid/v1"
        if setting == "foreign"
        else litellm_gateway.OPENAI_API_BASE,
    )

    access = synthetic_access(
        destination=InferenceDestination(
            url=transport.api_base + "/chat/completions", deployment=transport.model
        )
    )
    transport = replace(transport, access=access)
    gateway = LangGraphDiscoveryGateway(
        retain_responses=retain,
        gateway=fixture_gateway(
            _CustomProvider(transport=transport) if setting in ("custom", "mixed") else transport
        ),
        directory=tmp_path / "audit",
        profile="openai-luna-xhigh-fixture",
        proposal_batching=True,
        stage_timeout_seconds=_TIMEOUT_STAGE_SECONDS
        if setting in ("timeout", "classifier-deadline")
        else 300.0,
        decisions_enabled=False if setting == "opt-out" else None,
        stage_routes={
            DiscoveryStage.ENDPOINTS: DiscoveryStageRoute(
                gateway=fixture_gateway(_CustomProvider(transport=transport)),
                profile="fixture-custom-endpoints",
            )
        }
        if setting == "mixed"
        else {},
    )
    capture = Capture(gateway=gateway)
    config = ClientConfiguration(
        inference=access.policy
        if not offline and setting not in ("custom", "mixed")
        else InferenceAccess().policy,
        retention=CAPTURE_RESPONSES,
        base_dir=tmp_path,
        model_gateway=fixture_gateway(capture if offline else gateway),
    )
    project = await Client(
        actor="editor",
        config=config,
        integrations=ClientIntegrations(data_authority=SyntheticAuthority()),
    ).create_project(name="routing")
    source = await project.ingest_source(
        name="statement",
        source=Statement(
            text=text,
            speaker=Person(id=PersonId(value="owner"), name="Owner", role="Owner"),
            context=_SCOPE,
            form=StatementForm.QUOTATION,
            intent=StatementIntent.ASSERTION,
        ),
    )
    model = await project.create_model(name="duties", kind=ModelKind.OBSERVED, description=_SCOPE)
    if setting in ("timeout", "classifier-deadline"):
        expire = _classifier_expiry(monkeypatch=monkeypatch, setting=setting, release=release)
        async with asyncio.timeout(30):
            job = asyncio.create_task(
                model.extract_proposals(
                    source_revisions=[source.revision], idempotency_key="classifier"
                )
            )
            _ = await accepted.wait()
            assert attempts.count("decisions") == 1
            expire()
            with pytest.raises(InferenceTimeoutError, match="gateway") as timeout:
                _ = await job
            assert timeout.value.setting == "gateway.stage_timeout_seconds"
            assert timeout.value.timeout_seconds is not None
            assert 0 < timeout.value.timeout_seconds <= _TIMEOUT_STAGE_SECONDS
            assert "increase inference.call_timeout_seconds" not in str(timeout.value)
        with closing(sqlite3.connect(gateway.directory / "endpoint-decisions.sqlite3")) as journal:
            assert journal.execute("SELECT COUNT(*) FROM responses").fetchone() == (1,)
        with pytest.raises(InferenceError):
            _ = await model.extract_proposals(
                source_revisions=[source.revision], idempotency_key="classifier"
            )
        assert attempts.count("decisions") == len(sent) == 1
        assert not endpoint_requests
        return
    if setting == "failed-fallback":
        with pytest.raises(InferenceError):
            _ = await model.extract_proposals(source_revisions=[source.revision])
        assert not (await model.list_review_cases()).items
        directory = gateway.directory / "checkpoints"
        (pointer,) = [path for path in directory.iterdir() if path.is_file()]
        snapshot = StageCheckpoints(directory=directory, key=pointer.name).load()
        assert snapshot is not None
        assert snapshot.stage == "reconcile"
        assert gateway.directory.joinpath("endpoint-decisions.sqlite3").is_file()
        return
    if offline:
        _ = await model.extract_proposals(source_revisions=[source.revision])
        await _recover_default(
            capture=capture, attempts=attempts, tmp_path=tmp_path, record=offline
        )
        assert not (await model.list_review_cases()).items
        return
    draft = await coordinated_observations(model=model, source_revisions=[source.revision])
    alignment = await model.propose_alignment(discovery_id=draft.id)
    expected = [f"{left.lower()}-{action}-{right.lower()}" for left, action, right in _PAIRS]
    assert len(sent) == (
        0 if setting in ("opt-out", "custom", "mixed", "foreign", "expired") else 1
    )
    assert endpoint_requests == [expected[1:] if setting in ("default", "partial") else expected]
    cases = [
        item
        async for item in model.iter_review_cases(
            reconciliation_id=alignment.id, status=CaseStatus.PENDING
        )
    ]
    relationships = [
        d for case in cases for d in case.definitions if isinstance(d.body, RelationshipDefinition)
    ]
    assert {d.name for d in relationships} == set(expected)
    for relationship in relationships:
        assert relationship.evidence
        assert (await project.get_evidence(evidence=relationship.evidence[0])).excerpt == text
    _check_expiry(setting, gateway.directory / draft.run_id.value, attempts)
    if setting == "default" and retain:
        (path,) = (gateway.directory / draft.run_id.value).glob("*.json")
        audit = Audit.model_validate(_MAP.validate_json(path.read_bytes())["endpoint_decisions"])
        assert [route.reason for route in audit.routes] == [
            "supported",
            "below_threshold",
            "qualified_or_specialized",
            "endpoint_proof_required",
            "endpoint_proof_required",
        ]
        (receipt,) = audit.calls
        assert receipt.provider_request_id == "fixture-request"
        assert (receipt.input_tokens, receipt.output_tokens) == (40, 8)
        assert audit.routes[0].endpoint_spans == ((0, 5), (15, 21))
        cfg = config.model_copy(
            update={
                "model_gateway": fixture_gateway(
                    replace(gateway, gateway=None, decisions_enabled=True)
                )
            }
        )
        replay_project = await Client(actor="editor", config=cfg).get_project(name="routing")
        replay_model = await replay_project.get_model(name="duties")
        replay = await coordinated_observations(
            model=replay_model, source_revisions=[source.revision], idempotency_key="offline"
        )
        assert [p.definition.name for p in replay.proposals] == [
            p.definition.name for p in draft.proposals
        ]
        assert len(sent) == 1
        assert len(endpoint_requests) == 1


async def _recover_default(
    *, capture: Capture, attempts: list[str], tmp_path: Path, record: Observations
) -> None:
    gateway = capture.gateway
    assert gateway.decisions_enabled is None
    assert gateway.decisions_active
    assert attempts.count("decisions") == 1
    assert "model" in attempts
    record.measure("capture", attempts=attempts)
    record("capture")
    attempts.clear()
    (pair,) = capture.calls
    request, response = pair
    for field, altered in (
        ("table", replace(request, inputs=(replace(request.inputs[0], is_table=True),))),
        ("aliases", replace(request, approved_concept_aliases=(("role", ("Aster",)),))),
    ):
        directory = copy_checkpoints(original=gateway.directory, directory=tmp_path / field)
        await observe(
            record=record, gateway=gateway, directory=directory, request=altered, expected=NO_MATCH
        )
        await observe(
            record=record, gateway=gateway, directory=directory, request=request, expected=response
        )
        assert not attempts
        record.measure(field, attempts=attempts)
        record(field)
    for name, config, result in (
        ("active", gateway, response),
        ("disabled", replace(gateway, decisions_enabled=False), NO_MATCH),
        ("restored", gateway, response),
    ):
        directory = copy_checkpoints(original=gateway.directory, directory=tmp_path / name)
        await observe(
            record=record, gateway=config, directory=directory, request=request, expected=result
        )
        assert not attempts
        record.measure(name, attempts=attempts)
        record(name)
    restored(
        source=gateway.directory, request=request, expected=response, gateway=gateway, record=record
    )


def _classifier_expiry(
    *, monkeypatch: pytest.MonkeyPatch, setting: _Setting, release: asyncio.Event
) -> Callable[[], None]:
    """Force either the inner transport or the wrapping gate to time out after entry."""
    if setting != "classifier-deadline":
        return release.set
    timers: list[asyncio.Timeout] = []
    timeout_at = asyncio.timeout_at

    def observe_deadline(when: float | None) -> asyncio.Timeout:
        timer = timeout_at(when)
        timers.append(timer)
        return timer

    monkeypatch.setattr(asyncio, "timeout_at", observe_deadline)
    return lambda: timers[-1].reschedule(asyncio.get_running_loop().time())


def _classification(
    *,
    attempts: list[str],
    sent: list[dict[str, object]],
    setting: _Setting,
    accepted: asyncio.Event,
    release: asyncio.Event,
) -> Callable[..., Awaitable[tuple[object, str | None]]]:
    async def classify(
        *,
        body: JsonValue,
        api_key: str,
        timeout_seconds: float,
        client_request_id: str,
        access: InferenceAccess,
    ) -> tuple[object, str | None]:
        del access
        attempts.append("decisions")
        assert api_key == "fixture-key"
        assert client_request_id
        assert 0 < timeout_seconds <= _DEADLINE
        sent.append(_MAP.validate_python(body))
        if setting in ("timeout", "classifier-deadline"):
            assert timeout_seconds <= _TIMEOUT_STAGE_SECONDS
            accepted.set()
            _ = await release.wait()
            raise TimeoutError
        return _answer_packet(body=body, setting=setting)

    return classify


def _expire_gate(monkeypatch: pytest.MonkeyPatch, setting: _Setting) -> None:
    if setting != "expired":
        return
    # O5: consume the gate window while the classifier packet is being assembled.
    tick = monotonic()

    def now() -> float:
        nonlocal tick
        tick += _DEADLINE + 1
        return tick

    monkeypatch.setattr(gate, "monotonic", now)


def _check_expiry(setting: _Setting, folder: Path, attempts: list[str]) -> None:
    if setting == "expired":
        (path,) = (folder).glob("*.json")
        audit = Audit.model_validate(_MAP.validate_json(path.read_bytes())["endpoint_decisions"])
        assert not audit.calls
        assert "decisions" not in attempts
        assert [route.reason for route in audit.routes[:_ELIGIBLE_COUNT]] == [
            "gate_deadline"
        ] * _ELIGIBLE_COUNT
