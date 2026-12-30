"""Independently observe actual HTTP bytes and reported values on both managed routes."""

from __future__ import annotations

import asyncio
import hmac
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.discovery.application.state import execution_clock
from domain_kernel.discovery.infrastructure.mappers.lite_llm_request_mapper import (
    LiteLLMRequestMapper,
)
from domain_kernel.discovery.infrastructure.prepared_handoff import PreparedHandoff
from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.receipt_oracle import Oracle, Value
from tests.support.discovery.receipt_oracle import wire as encode_value
from tests.support.discovery.transaction_observation import calibrate, observe_transactions
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import SyntheticAuthority
from tests.support.persistence.client import client_with_transactions

if TYPE_CHECKING:
    from pathlib import Path

    import httpx2 as httpx

    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_RETRY = 2
_DISPATCHES = 3
_CREDENTIAL = "synthetic-transport-key"
_RESTRICTED = "sk-FIXTURE-ONLY-NOT-A-KEY"
_REFUSED = ("private-model", "private-id", "private-length", "private-snapshot", "unknown-stop")
_COUNTS = {
    "prompt_tokens": 0,
    "completion_tokens": 9,
    "total_tokens": 9,
    "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 4},
    "completion_tokens_details": {"reasoning_tokens": 2},
    "cache_hit": False,
}
_REPORT = dk.ProviderReport(
    source="provider",
    model="reported",
    snapshot="release-2026",
    input_tokens=0,
    output_tokens=9,
    total_tokens=9,
    cached_tokens=0,
    reasoning_tokens=2,
    cache_write_tokens=4,
    cache_hit=False,
)


class _Receiver:
    """Bound to a disposable numeric loopback address. No recorded payload leaves the test."""

    def __init__(self, *, mode: str) -> None:
        self.bodies: list[bytes] = []
        self.requests: list[dk.ModelRequest] = []
        self.ids: list[str] = []
        self.replies: list[bytes] = []
        self.mode: str = mode
        self.entered: asyncio.Event = asyncio.Event()
        self.release: asyncio.Event = asyncio.Event()

    async def accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        header = await reader.readuntil(b"\r\n\r\n")
        size = next(
            int(line.split(b":", 1)[1])
            for line in header.splitlines()
            if line.lower().startswith(b"content-length:")
        )
        self.ids.append(
            next(
                line.partition(b":")[2].strip().decode()
                for line in header.splitlines()
                if line.lower().startswith(b"x-client-request-id:")
            )
        )
        self.bodies.append(await reader.readexactly(size))
        if self.mode == "barrier":
            self.entered.set()
            _ = await self.release.wait()
        count = len(self.bodies)
        output = '{"bad":"é"}'
        if self.mode == "malformed":
            output = "not-json"
        if self.mode == "echo":
            output = f'{{"echo":"{_CREDENTIAL}"}}'
        metadata: dict[str, object] = {
            "id": "benign-response",
            "usage": _COUNTS if count == 1 else None,
        }
        if self.mode in {"mixed", "no-id", "no-usage", "one-count"}:
            output = (await V23Gateway().generate(request=self.requests[-1])).output_json
            if self.mode == "no-id":
                metadata = {"usage": _COUNTS}
            elif self.mode == "one-count":
                metadata = {"usage": {"prompt_tokens": 0}}
            elif self.mode == "mixed" and count > 1:
                metadata = {"id": "second", "usage": _COUNTS}
            else:
                metadata = {}
        elif (count > 1 and self.mode == "workflow") or (count > _RETRY and self.mode == "field"):
            output = (await V23Gateway().generate(request=self.requests[-1])).output_json
        body = await self._completion(count=count, output=output, metadata=metadata)
        self.replies.append(body)
        status = {
            "error": b"503 Error",
            "timeout": b"408 Request Timeout",
            "barrier": b"503 Error",
        }.get(self.mode, b"200 OK")
        writer.write(
            b"HTTP/1.1 "
            + status
            + b"\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n"
        )
        writer.write(body[:19] if self.mode == "partial" else body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def _completion(self, *, count: int, output: str, metadata: dict[str, object]) -> bytes:
        model = "reported"
        snapshot = "release-2026" if count == 1 else None
        finish = "length" if self.mode in {"length", "private-length"} else "stop"
        if self.mode in _REFUSED:
            output = (await V23Gateway().generate(request=self.requests[-1])).output_json
            if self.mode == "private-model":
                model = _RESTRICTED
            elif self.mode == "private-snapshot":
                snapshot = _RESTRICTED
            elif self.mode == "unknown-stop":
                finish = "unsupported-finish"
            else:
                metadata["id"] = f"Bearer {_RESTRICTED}"
        return json.dumps(
            {
                "object": "chat.completion",
                "created": 1,
                **metadata,
                "model": model,
                "model_snapshot": snapshot,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": finish,
                        "message": {"role": "assistant", "content": output},
                    }
                ],
            }
        ).encode()


def _transport(path: Path, payload: bytes) -> str:
    """Verify using the independent framing vector for an exact byte field."""
    with closing(sqlite3.connect(path / ".domain-kernel/inference/receipt-key.sqlite3")) as db:
        secret = TypeAdapter(bytes).validate_python(
            db.execute("SELECT secret FROM receipt_key").fetchone()[0], strict=True
        )
    data = b"DKEX1s00000009transportx" + f"{len(payload):08x}".encode() + payload
    return "hmac-sha256:" + hmac.digest(secret, data, "sha256").hex()


def _before_normalization(
    *, model: dk.Model, monkeypatch: pytest.MonkeyPatch
) -> list[dk.DispatchAttempt]:
    """Inspect the durable observation as control returns from the HTTP adapter."""
    from domain_kernel.discovery.infrastructure.http_handoff import (  # noqa: PLC0415 - Optional inference extra.
        BoundTransport,
    )

    captured: list[dk.DispatchAttempt] = []
    observe = BoundTransport.handle_async_request

    async def at_adapter(transport: BoundTransport, request: httpx.Request) -> httpx.Response:
        try:
            return await observe(transport, request)
        finally:
            if not captured:
                (run,) = (await model.list_discovery_runs()).items
                snapshot = await model.get_discovery_history(run_id=run.id)
                captured.append(snapshot.invocations[0].requests[0].attempts[0])

    monkeypatch.setattr(BoundTransport, "handle_async_request", at_adapter)
    return captured


def _adapter(
    *, base: str, vendor: bool
) -> tuple[dk.InferenceDestination, dk.ManagedInferenceGateway | dk.LiteLLMGateway]:
    target = dk.InferenceDestination(
        url=base + "/chat/completions", deployment="openai/depot" if vendor else "depot"
    )
    if vendor:
        return target, dk.LiteLLMGateway(
            api_key=_CREDENTIAL, model=target.deployment, api_base=base
        )
    return target, dk.ManagedInferenceGateway(api_key=_CREDENTIAL, destination=target)


@pytest.mark.parametrize("vendor", [False, True])
@pytest.mark.parametrize("mode", ["invalid", "length", "error", "partial", "timeout", "echo"])
async def test_real_transport_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, *, vendor: bool
) -> None:
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    receiver = _Receiver(mode=mode)
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        base = f"http://127.0.0.1:{port}/v1"
        target, route = _adapter(base=base, vendor=vendor)
        config = dk.ClientConfiguration(
            base_dir=tmp_path,
            inference=dk.InferencePolicy(
                authorized_local_destinations=(target,),
                offline=True,
                allow_loopback_http=True,
                max_attempts=2,
            ),
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config.model_copy(update={"model_gateway": route}),
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        captured = _before_normalization(model=model, monkeypatch=monkeypatch)
        result = await model.discover(sources=[source], idempotency_key="depot")
        history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    (request,) = invocation.requests
    assert len(request.attempts) == len(receiver.bodies) > 0
    assert len(set(receiver.bodies)) == 1
    assert b'"attempt"' not in receiver.bodies[0]
    assert _CREDENTIAL not in repr(history)
    assert _CREDENTIAL.encode() not in receiver.bodies[0]
    observed = request.attempts[0]
    assert observed.transport == _transport(tmp_path, receiver.bodies[0])
    (before_normalization,) = captured
    assert before_normalization.uncertain
    assert before_normalization.ended_at is not None
    assert before_normalization.ended_at == observed.ended_at
    assert before_normalization.elapsed_seconds == observed.elapsed_seconds
    assert before_normalization.report == observed.report
    if mode == "partial":
        assert observed.envelope_size == "at_least"
        assert observed.envelope_bytes == len(receiver.replies[0][:19])
        assert observed.size == "unknown"
        assert observed.uncertain
        return
    assert observed.report == _REPORT
    assert observed.envelope_size == "exact"
    assert observed.envelope_bytes == len(receiver.replies[0])
    _outcomes(mode=mode, request=request)


def _outcomes(*, mode: str, request: dk.LogicalRequest) -> None:
    observed = request.attempts[0]
    if mode == "echo":
        assert len(request.attempts) == 1
        assert observed.uncertain
        assert observed.outcome == "invalid"
    elif mode == "timeout":
        assert observed.uncertain
        assert observed.outcome == "timeout"
        assert len(request.attempts) == 1
    elif mode == "invalid":
        assert observed.outcome == "invalid"
        assert not observed.uncertain
        assert observed.response_bytes == len('{"bad":"é"}'.encode())
        first, retry = request.attempts
        assert retry.report.input_tokens is None
        assert retry.report.snapshot is None
        assert retry.predecessor_id == first.id
    elif mode == "length":
        assert observed.outcome == "truncated"
        assert not observed.uncertain
    else:
        assert observed.outcome == "failed"
        assert observed.uncertain


def _vary(*, request: dk.ModelRequest, variation: str, retry: bool) -> dk.ModelRequest:
    """Supply one controlled difference while leaving the production mapping intact."""
    if variation == "context":
        assert request.context_json is not None
        order = '["B","A"]' if retry else '["A","B"]'
        return replace(request, context_json='{"order":' + order + "," + request.context_json[1:])
    if not retry:
        return request
    match variation:
        case "field":
            schema = TypeAdapter(dict[str, Value]).validate_json(request.response_schema_json)
            schema["description"] = "One entry per delivery."
            request = replace(request, response_schema_json=json.dumps(schema, ensure_ascii=False))
        case "schema":
            request = replace(request, response_schema_json=request.response_schema_json + " ")
        case "visible":
            assert request.context_json is not None
            request = replace(request, context_json='{"attempt":1,' + request.context_json[1:])
        case "instructions":
            request = replace(request, instructions=request.instructions + "!")
        case "settings":
            request = replace(request, max_output_tokens=128)
        case "evidence":
            assert len(request.inputs) > 1
            request = replace(request, inputs=tuple(reversed(request.inputs)))
        case _:
            pass
    return request


def _record_inputs(
    monkeypatch: pytest.MonkeyPatch,
    receiver: _Receiver,
    variation: str,
) -> None:
    """Change one model-facing field after the SDK runner has assembled the stage."""
    company = dk.ManagedInferenceGateway.generate
    vendor = dk.LiteLLMGateway.generate
    messages = LiteLLMRequestMapper.messages
    canonical = PreparedHandoff.canonical_body

    def wire(*, content: bytes) -> bytes:
        # Apply the same independent serialization to preparation and transport checks.
        suffix = b" " if len(receiver.requests) == _RETRY else b""
        return canonical(content=content) + suffix

    if variation == "serialization":
        monkeypatch.setattr(PreparedHandoff, "canonical_body", staticmethod(wire))

    async def record(
        gateway: dk.ManagedInferenceGateway | dk.LiteLLMGateway,
        *,
        request: dk.ModelRequest,
    ) -> dk.ModelResponse:
        repeat = bool(receiver.requests) and request.provider_stage == "schema-compact-draft"
        request = _vary(request=request, variation=variation, retry=repeat)
        receiver.requests.append(request)
        if isinstance(gateway, dk.ManagedInferenceGateway):
            return await company(gateway, request=request)
        return await vendor(gateway, request=request)

    def adapt(*, request: dk.ModelRequest) -> list[dict[str, str]]:
        mapped = messages(request=request)
        if variation == "adapter" and len(receiver.requests) == _RETRY:
            mapped[0]["content"] += " Check the label."
        return mapped

    monkeypatch.setattr(dk.LiteLLMGateway, "generate", record)
    monkeypatch.setattr(dk.ManagedInferenceGateway, "generate", record)
    monkeypatch.setattr(LiteLLMRequestMapper, "messages", staticmethod(adapt))


async def _inputs(
    *, project: dk.Project, source: dk.SourceRevision, variation: str
) -> tuple[dk.SourceRevision, ...]:
    if variation != "evidence":
        return (source,)
    second = await project.ingest_source(
        name="other-policy",
        source=dk.Statement(
            text="A label on the storage bin identifies the ordered part.",
            speaker=dk.Person(id=dk.PersonId(value="clerk"), name="Ari", role="Clerk"),
            context="Bin labels",
            form=dk.StatementForm.QUOTATION,
            intent=dk.StatementIntent.ASSERTION,
        ),
    )
    return source, second.revision


def _check_settings(
    *,
    oracle: Oracle,
    profile: Value,
    target: dk.InferenceDestination,
    history: dk.DiscoveryHistory,
    limits: dk.LimitReport,
) -> None:
    """Frame the declared policy directly from the two controlled deployments."""
    (invocation,) = history.invocations
    delivery = oracle.digest(
        "delivery",
        (
            "schema-discovery-v23",
            profile,
            (True, True, ((target.url, target.deployment),), ()),
            limits["discovery.max_attempts"].configured,
            encode_value(
                dk.LimitReport(
                    records=tuple(
                        r
                        for r in limits
                        if r.path.startswith(("discovery.", "inference.", "gateway."))
                        and r.path != "inference.max_input_bytes"
                    )
                )
            ),
            524288,
            128,
        ),
    )
    assert history.policy == invocation.policy == oracle.digest("policy", (delivery, 2097152))
    assert history.key_version == oracle.version


def _attempts(
    *,
    invocation: dk.ReaderInvocation,
    receiver: _Receiver,
    variation: str,
    retry: bool,
) -> list[tuple[dk.LogicalRequest, dk.DispatchAttempt]]:
    """Compare stage counts, lineage, ordered fields and observed bodies across the retry."""
    count = _DISPATCHES + (variation == "field")
    assert len(receiver.requests) == len(receiver.bodies) == count
    assert len(set(receiver.ids)) == count
    assert len(invocation.requests) == (2 if retry else 3)
    attempts = [(req, item) for req in invocation.requests for item in req.attempts]
    assert [item.outcome for _, item in attempts] == [
        *(["invalid"] * (count - 2)),
        "success",
        "success",
    ]
    assert attempts[0][1].report == _REPORT
    assert attempts[1][1].report.input_tokens is None
    assert attempts[-1][1].trigger == "review"
    assert attempts[-1][1].report.output_tokens is None
    assert (attempts[0][0].id == attempts[1][0].id) is retry
    assert (receiver.bodies[0] == receiver.bodies[1]) is (variation in ("none", "schema"))
    assert (attempts[0][0].schema == attempts[1][0].schema) is (
        variation not in ("schema", "field")
    )
    assert (attempts[0][0].context == attempts[1][0].context) is (
        variation not in ("visible", "context")
    )
    if variation == "field":
        assert receiver.bodies[1] == receiver.bodies[2]
        assert attempts[1][0].id == attempts[2][0].id
        first = TypeAdapter(dict[str, Value]).validate_json(
            receiver.requests[0].response_schema_json
        )
        changed = TypeAdapter(dict[str, Value]).validate_json(
            receiver.requests[1].response_schema_json
        )
        assert changed == {**first, "description": "One entry per delivery."}
    if variation == "serialization":
        assert receiver.bodies[1] == receiver.bodies[0] + b" "
    return attempts


@pytest.mark.parametrize("vendor", [False, True])
@pytest.mark.parametrize(
    "variation",
    [
        "none",
        "schema",
        "field",
        "visible",
        "adapter",
        "serialization",
        "instructions",
        "context",
        "settings",
        "evidence",
    ],
)
async def test_actual_stage_and_final_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variation: str,
    *,
    vendor: bool,
) -> None:
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    limit = 3 if variation == "field" else 2
    receiver = _Receiver(mode="field" if variation == "field" else "workflow")
    _record_inputs(monkeypatch, receiver, variation)
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        base = f"http://127.0.0.1:{port}/v1"
        target, route = _adapter(base=base, vendor=vendor)
        profile: Value = (
            ("litellm", base, "openai/depot", 2048, "none")
            if vendor
            else ("managed", target.url, "depot")
        )
        config = dk.ClientConfiguration(
            base_dir=tmp_path,
            inference=dk.InferencePolicy(
                authorized_local_destinations=(target,),
                offline=True,
                allow_loopback_http=True,
                max_attempts=limit,
            ),
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config.model_copy(update={"model_gateway": route}),
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        project = await client.get_project(name="recruitment")
        model = await project.get_model(name="locators")
        sources = await _inputs(project=project, source=source, variation=variation)
        result = await model.discover(
            sources=sources, additional_instructions="Read both sections."
        )
        assert result.status is dk.RunStatus.NEEDS_REVIEW
        history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    assert not history.outstanding_steps
    assert result.prompt.effective_instructions != receiver.requests[0].instructions
    retry = variation in ("none", "serialization")
    attempts = _attempts(invocation=invocation, receiver=receiver, variation=variation, retry=retry)
    oracle = Oracle(tmp_path)
    _check_settings(
        oracle=oracle,
        profile=profile,
        target=target,
        history=history,
        limits=client.inspect_configuration().limits,
    )
    if variation == "field":
        for _ in range(2):
            saved = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
            reopened = await saved.get_model(name="locators")
            assert await reopened.get_discovery_history(run_id=result.id) == history
        assert len(attempts) == len(receiver.bodies)
        assert all(not send.replay.available for _, send in attempts)
    for index, ((logical, attempt), incoming, body, request_id) in enumerate(
        zip(attempts, receiver.requests, receiver.bodies, receiver.ids, strict=True)
    ):
        oracle.compare(
            request=incoming,
            logical=logical,
            profile=profile,
            body=body,
            phase="whole-graph" if index == len(attempts) - 1 else "primary",
        )
        assert attempt.client_request_id == request_id
        assert attempt.transport == oracle.digest("transport", body)
        assert attempt.envelope == oracle.digest("envelope", receiver.replies[index])
        assert attempt.provider_transformation is None
        same = (index == 1 and retry) or (index == _RETRY and variation == "field")
        assert attempt.ordinal == (_RETRY if same else 1)
        assert attempt.predecessor_id == (attempts[index - 1][1].id if same else None)
        assert attempt.invocation_id == invocation.id
        assert _CREDENTIAL.encode() not in body


async def test_real_managed_handoff_releases_the_writer(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    receiver = _Receiver(mode="barrier")
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        target = dk.InferenceDestination(
            url=f"http://127.0.0.1:{port}/v1/chat/completions", deployment="depot"
        )
        gateway = dk.ManagedInferenceGateway(api_key=_CREDENTIAL, destination=target)
        policy = dk.InferencePolicy(
            authorized_local_destinations=(target,), offline=True, allow_loopback_http=True
        )
        config = database_backend.config.model_copy(
            update={"model_gateway": gateway, "inference": policy}
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
        client = dk.Client(
            actor="editor",
            config=config,
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        observer = dk.Client(actor="editor", config=database_backend.config)
        other = await observer.get_project(name="recruitment")
        reader = await other.get_model(name="locators")
        with observe_transactions() as active:
            task = asyncio.create_task(model.discover(sources=[source], idempotency_key="send"))
            try:
                async with asyncio.timeout(60):
                    _ = await receiver.entered.wait()
                    assert not active
                    (state,) = (await reader.list_discovery_runs()).items
                    await calibrate(backend=database_backend, active=active, state=state)
                    first = await reader.get_discovery_history(run_id=state.id)
                    (pending,) = first.invocations[0].requests[0].attempts
                    assert pending.outcome == "possible"
                    assert pending.uncertain
                    assert pending.transport == _transport(tmp_path, receiver.bodies[0])
                    assert pending.client_request_id == receiver.ids[0]
                    _ = await other.create_model(
                        name="independent", kind=dk.ModelKind.PROPOSED, description="Unrelated."
                    )
                    assert not active
            finally:
                receiver.release.set()
                result = await task
        assert state.id == result.id
        history = await reader.get_discovery_history(run_id=state.id)
        (observed,) = history.invocations[0].requests[0].attempts
        assert observed.id == pending.id
        assert observed.outcome == "failed"
        assert observed.report == _REPORT
        assert len(receiver.bodies) == 1


@pytest.fixture
def metadata_receiver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> _Receiver:
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    receiver = _Receiver(mode=mode)
    _record_inputs(monkeypatch, receiver, "unchanged")
    return receiver


async def _pending_measurement(
    *, database_backend: DatabaseBackend, reply: bytes
) -> dk.DiscoveryHistory:
    observer = dk.Client(actor="editor", config=database_backend.config)
    project = await observer.get_project(name="recruitment")
    reader = await project.get_model(name="locators")
    (run,) = (await reader.list_discovery_runs()).items
    history = await reader.get_discovery_history(run_id=run.id)
    (request,) = history.invocations[0].requests
    (attempt,) = request.attempts
    (step,) = (item for item in history.outstanding_steps if item.request_id == request.id)
    resources = database_backend.factory()
    async with resources() as tx, tx.begin(read_only=True):
        assert isinstance(tx.operations, PendingDispatches)
        pending = await tx.operations.pending_attempts(
            scope=run.scope, keys=frozenset({request.id})
        )
    assert pending == {request.id: attempt.id}
    assert step.last_attempt_id == attempt.id
    assert step.dispatch == "possible"
    assert attempt.uncertain
    assert attempt.report == _REPORT
    assert attempt.envelope_bytes == len(reply)
    assert attempt.response_bytes
    assert attempt.size == "exact"
    assert attempt.ended_at is not None
    assert attempt.elapsed_seconds is not None
    return history


@pytest.mark.parametrize("mode", ["unknown-stop"])
@pytest.mark.parametrize("cancel", [False, True])
async def test_vendor_measurement_survives_interrupted_validation(
    tmp_path: Path,
    database_backend: DatabaseBackend,
    metadata_receiver: _Receiver,
    monkeypatch: pytest.MonkeyPatch,
    *,
    cancel: bool,
) -> None:
    """Observe the committed HTTP measurement before the vendor can reject the finish."""
    from domain_kernel.discovery.infrastructure.http_handoff import (  # noqa: PLC0415 - Optional inference extra.
        BoundTransport,
    )

    receiver = metadata_receiver
    send = BoundTransport.handle_async_request

    async def pause(self: BoundTransport, request: httpx.Request) -> httpx.Response:
        response = await send(self, request)
        assert b"unsupported-finish" in await response.aread()
        receiver.entered.set()
        _ = await receiver.release.wait()
        return response

    monkeypatch.setattr(BoundTransport, "handle_async_request", pause)
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        target, gateway = _adapter(base=f"http://127.0.0.1:{port}/v1", vendor=True)
        policy = dk.InferencePolicy(
            authorized_local_destinations=(target,), offline=True, allow_loopback_http=True
        )
        config = database_backend.config.model_copy(
            update={"model_gateway": gateway, "inference": policy}
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config,
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        with observe_transactions() as active:
            worker = asyncio.create_task(model.discover(sources=[source]))
            try:
                _ = await asyncio.wait_for(receiver.entered.wait(), timeout=60)
                assert not active
                initial = await _pending_measurement(
                    database_backend=database_backend, reply=receiver.replies[0]
                )
            finally:
                if cancel:
                    _ = worker.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        _ = await worker
                else:
                    receiver.release.set()
                    assert (await worker).status == dk.RunStatus.FAILED
    after = await _pending_measurement(database_backend=database_backend, reply=receiver.replies[0])
    assert after == await _pending_measurement(
        database_backend=database_backend, reply=receiver.replies[0]
    )
    first = initial.invocations[0].requests[0].attempts[0]
    assert first.outcome == "received"
    assert first.slot_active
    (stopped,) = after.invocations[0].requests[0].attempts
    assert not stopped.slot_active
    assert stopped == replace(
        first,
        outcome="cancelled" if cancel else "invalid",
        slot_active=False,
        diagnostic=None
        if cancel
        else f"Rejected response. Check the {first.ceiling_bytes} byte limit.",
    )
    assert len(receiver.bodies) == 1


@pytest.mark.parametrize("vendor", [False, True])
@pytest.mark.parametrize("mode", ["no-usage", "no-id", "mixed", "one-count"])
async def test_only_actual_provider_metadata_reaches_the_draft_and_replay(
    database_backend: DatabaseBackend,
    tmp_path: Path,
    metadata_receiver: _Receiver,
    caplog: pytest.LogCaptureFixture,
    *,
    vendor: bool,
) -> None:
    receiver = metadata_receiver
    mode = receiver.mode
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    journal = tmp_path / "receipts" / "replay.sqlite3"
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        base = f"http://127.0.0.1:{port}/v1"
        target, route = _adapter(base=base, vendor=vendor)
        config = database_backend.config.model_copy(
            update={
                "inference": dk.InferencePolicy(
                    authorized_local_destinations=(target,),
                    offline=True,
                    allow_loopback_http=True,
                ),
                "retention": dk.DataRetentionPolicy(model_requests=True, model_responses=True),
                "model_gateway": dk.LocalReplayGateway(
                    path=journal, profile="delivery", gateway=route, retain_responses=True
                ),
            }
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config,
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        project = await client.get_project(name="recruitment")
        model = await project.get_model(name="locators")
        with caplog.at_level("INFO", logger=dk.LiteLLMGateway.__module__):
            result = await model.discover(sources=[source])
    assert result.status is dk.RunStatus.NEEDS_REVIEW
    assert result.discovery_id is not None
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    expected = {
        "no-usage": [(None, None, None), (None, None, None)],
        "no-id": [(None, 0, 9), (None, 0, 9)],
        "mixed": [(None, None, None), ("second", 0, 9)],
        "one-count": [(None, 0, None), (None, 0, None)],
    }[mode]
    reports = [r.attempts[0].report for r in invocation.requests]
    assert [(r.input_tokens, r.output_tokens) for r in reports] == [e[1:] for e in expected]
    inventory = await project.inspect_retained_data(source_revision=source)
    replies = {
        item.reference.key: item.reference
        for item in inventory.items
        if item.category == dk.DataCategory.MODEL_RESPONSE
    }
    with closing(sqlite3.connect(database=journal)) as db:
        keys = TypeAdapter(list[tuple[str]]).validate_python(
            db.execute("SELECT key FROM responses ORDER BY rowid").fetchall(), strict=True
        )
    replayed = [await project.replay_response(payload=replies[key]) for (key,) in keys]
    assert [(r.provider_request_id, r.input_tokens, r.output_tokens) for r in replayed] == expected
    resources = database_backend.factory()
    async with resources() as tx, tx.begin(read_only=True):
        draft = await tx.extraction.draft(identifier=result.discovery_id, scope=result.scope)
    assert draft.provenance.provider_request_id is None
    assert draft.provenance.input_tokens == (0 if mode in {"no-id", "one-count"} else None)
    assert draft.provenance.output_tokens == (18 if mode == "no-id" else None)
    if vendor:
        usage = [m for m in caplog.messages if m.startswith("Inference usage stage=")]
        observed = [f"input={i} output={o}" for _, i, o in expected if i is not None]
        assert len(usage) == len(observed)
        for values, message in zip(observed, usage, strict=True):
            assert values in message
    assert len(receiver.bodies) == len(replayed) == len(expected)


@pytest.mark.parametrize("vendor", [False, True])
@pytest.mark.parametrize("retained", [False, True])
@pytest.mark.parametrize("mode", _REFUSED)
async def test_refused_provider_metadata_cannot_be_admitted_or_replayed(
    tmp_path: Path,
    metadata_receiver: _Receiver,
    caplog: pytest.LogCaptureFixture,
    *,
    vendor: bool,
    retained: bool,
) -> None:
    receiver = metadata_receiver
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    journal = tmp_path / "receipts" / "replay.sqlite3"
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        target, route = _adapter(base=f"http://127.0.0.1:{port}/v1", vendor=vendor)
        config = dk.ClientConfiguration(
            base_dir=tmp_path,
            inference=dk.InferencePolicy(
                authorized_local_destinations=(target,), offline=True, allow_loopback_http=True
            ),
            retention=dk.DataRetentionPolicy(model_requests=retained, model_responses=retained),
            model_gateway=dk.LocalReplayGateway(
                path=journal, profile="delivery", gateway=route, retain_responses=True
            )
            if retained
            else route,
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config,
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        with caplog.at_level("INFO", logger=dk.LiteLLMGateway.__module__):
            result = await model.discover(sources=[source])
    project = await dk.Client(
        actor="editor",
        config=config,
        integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
    ).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    history = await reopened.get_discovery_history(run_id=result.id)
    assert history == await model.get_discovery_history(run_id=result.id)
    assert result.status is dk.RunStatus.FAILED
    assert result.discovery_id is None
    assert len(receiver.bodies) == 1
    (request,) = history.invocations[0].requests
    (attempt,) = request.attempts
    (step,) = (s for s in history.outstanding_steps if s.request_id == request.id)
    assert attempt.report.input_tokens == 0
    assert attempt.envelope_bytes == len(receiver.replies[0])
    assert attempt.outcome == "invalid"
    assert attempt.uncertain
    assert step.dispatch == "possible"
    assert not attempt.replay.available
    inventory = await project.inspect_retained_data(source_revision=source)
    assert not any(i.category is dk.DataCategory.MODEL_RESPONSE for i in inventory.items)
    assert _RESTRICTED not in repr((history, result, inventory)) + caplog.text
    for database in [tmp_path / ".domain-kernel" / "state.sqlite3", journal]:
        if database.exists():
            assert _RESTRICTED.encode() not in await asyncio.to_thread(database.read_bytes)


async def _limited_delivery(
    *, root: Path, receiver: _Receiver, request_max: int, reply_max: int, token_max: int
) -> dk.DiscoveryHistory:
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        target, route = _adapter(base=f"http://127.0.0.1:{port}/v1", vendor=False)
        policy = dk.InferencePolicy(
            authorized_local_destinations=(target,),
            offline=True,
            allow_loopback_http=True,
            max_attempts=1,
            max_request_bytes=request_max,
            max_output_bytes=reply_max,
            max_output_tokens=token_max,
        )
        config = dk.ClientConfiguration(base_dir=root, inference=policy)
        _, source = await create_discovery_workspace(path=root, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config.model_copy(update={"model_gateway": route}),
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        result = await model.discover(sources=[source])
    return await model.get_discovery_history(run_id=result.id)


def _change_token_request(change: pytest.MonkeyPatch, smaller: str) -> None:
    generate = dk.ManagedInferenceGateway.generate

    async def excessive(
        self: dk.ManagedInferenceGateway, *, request: dk.ModelRequest
    ) -> dk.ModelResponse:
        altered = replace(request, max_output_tokens=74 if smaller == "tokens" else None)
        return await generate(self, request=altered)

    change.setattr(dk.ManagedInferenceGateway, "generate", excessive)


async def test_exact_body_limits_before_decode_and_after_framing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver = _Receiver(mode="invalid")
    tokens = 73
    control = await _limited_delivery(
        root=tmp_path / "control",
        receiver=receiver,
        request_max=2**21,
        reply_max=2**19,
        token_max=tokens,
    )
    (request,) = receiver.bodies
    (reply,) = receiver.replies
    assert control.invocations[0].requests[0].attempts[0].outcome == "invalid"
    assert b'"max_completion_tokens":73' in request
    for smaller in ("neither", "request", "response", "tokens", "omitted"):
        target = _Receiver(mode="invalid")
        with monkeypatch.context() as change:
            if smaller in ("tokens", "omitted"):
                _change_token_request(change, smaller)
            history = await _limited_delivery(
                root=tmp_path / smaller,
                receiver=target,
                request_max=len(request) - int(smaller == "request"),
                reply_max=len(reply) - int(smaller == "response"),
                token_max=tokens,
            )
        assert history.limits
        used = history.limits["inference.max_calls_per_run"].used
        if smaller in ("request", "tokens", "omitted"):
            assert used == 0
            assert not target.bodies
            continue
        assert used == len(target.bodies) == 1
        (attempt,) = history.invocations[0].requests[0].attempts
        assert attempt.request_bytes == len(target.bodies[0]) == len(request)
        assert attempt.request_measurement == "encoded_body"
        assert attempt.received_bytes == len(reply)
        assert attempt.requested_tokens == tokens
        assert attempt.cleanup == "released"
        if smaller == "response":
            assert attempt.outcome == "oversize"
            assert attempt.diagnostic
            assert str(len(reply) - 1) in attempt.diagnostic
            assert not attempt.received_complete
            assert attempt.report.input_tokens is None
            assert not attempt.replay.available
            assert attempt.response is None
        else:
            assert attempt.received_complete
            assert attempt.outcome == "invalid"
            assert attempt.report == _REPORT


@pytest.mark.parametrize("reason", ["expired", "stale"])
async def test_permission_callback_cannot_outlast_http_release(
    database_backend: DatabaseBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    now = datetime.now(UTC)
    tick = 0.0
    posted: list[bytes] = []
    closed = asyncio.Event()
    calls = 0

    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if data := await reader.read(1):
                posted.append(data)
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    class Permission:
        def allows(self, *, access: dk.DataAccess) -> bool:
            nonlocal calls, now, tick
            if access.action is dk.DataAction.TRANSMIT:
                calls += 1
                if calls == final_check:
                    if reason == "expired":
                        tick = 60.0
                    else:
                        now += timedelta(minutes=2)
            return True

    # Preparation, connection setup, then header release on the connected socket.
    final_check = 3
    monkeypatch.setattr(execution_clock, "monotonic", lambda: tick)
    _, source = await create_discovery_workspace(
        path=tmp_path, gateway=None, config=database_backend.config
    )
    server = await asyncio.start_server(accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        target, route = _adapter(base=f"http://127.0.0.1:{port}/v1", vendor=False)
        policy = dk.InferencePolicy(
            authorized_local_destinations=(target,),
            offline=True,
            allow_loopback_http=True,
            run_timeout_seconds=60,
            max_attempts=1,
        )
        client = client_with_transactions(
            config=database_backend.config.model_copy(
                update={"model_gateway": route, "inference": policy}
            ),
            transactions=database_backend.factory(clock=lambda: now),
            integrations=dk.ClientIntegrations(data_authority=Permission()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        if reason == "stale":
            with pytest.raises(dk.StaleStateError):
                _ = await model.discover(sources=[source])
        else:
            _ = await model.discover(sources=[source])
        _ = await asyncio.wait_for(closed.wait(), timeout=10)
    assert calls == final_check
    assert not posted
    (saved,) = (await model.list_discovery_runs()).items
    history = await model.get_discovery_history(run_id=saved.id)
    (send,) = history.invocations[0].requests[0].attempts
    assert history.limits
    assert history.limits["inference.max_calls_per_run"].used == 1
    if reason == "stale":
        assert send.uncertain
        assert send.outcome == "possible"
    else:
        assert send.handoff == "not_sent"
        assert not send.uncertain
        assert send.diagnostic
        assert "run_timeout_seconds" in send.diagnostic


@pytest.mark.parametrize("mode", ["invalid", "malformed", "length"])
async def test_rejected_output_never_becomes_a_replay_body(tmp_path: Path, mode: str) -> None:
    receiver = _Receiver(mode=mode)
    server = await asyncio.start_server(receiver.accept, host="127.0.0.1", port=0)
    journal = tmp_path / "receipts/replay.sqlite3"
    ceiling = 512
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        target, route = _adapter(base=f"http://127.0.0.1:{port}/v1", vendor=False)
        config = dk.ClientConfiguration(
            base_dir=tmp_path,
            inference=dk.InferencePolicy(
                authorized_local_destinations=(target,),
                offline=True,
                allow_loopback_http=True,
                max_output_bytes=ceiling,
                max_attempts=1,
            ),
            retention=dk.DataRetentionPolicy(model_requests=True, model_responses=True),
            model_gateway=dk.LocalReplayGateway(
                path=journal, profile="delivery", gateway=route, retain_responses=True
            ),
        )
        _, source = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
        client = dk.Client(
            actor="editor",
            config=config,
            integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
        )
        model = await (await client.get_project(name="recruitment")).get_model(name="locators")
        result = await model.discover(sources=[source])
    other = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    reopened = await other.get_model(name="locators")
    history = await reopened.get_discovery_history(run_id=result.id)
    assert len(receiver.bodies) == 1
    (send,) = history.invocations[0].requests[0].attempts
    assert send.outcome == ("truncated" if mode == "length" else "invalid")
    assert send.report == _REPORT
    assert send.diagnostic
    assert str(ceiling) in send.diagnostic
    assert not send.replay.available
    with closing(sqlite3.connect(journal)) as db:
        ((payload,),) = TypeAdapter(tuple[tuple[bytes | None]]).validate_python(
            db.execute("SELECT payload FROM responses").fetchall()
        )
    assert payload is None or (mode == "length" and b"bad" not in payload)
