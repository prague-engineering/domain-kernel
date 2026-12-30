"""Count bytes at a real local receiver, independent of the client report."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from tests.support.discovery.create_discovery_workspace import (
    DISCOVERY_STATEMENT,
    create_discovery_workspace,
)
from tests.support.discovery.make_request import make_request
from tests.support.inference import SyntheticAuthority, synthetic_access
from tests.support.repository_root import REPOSITORY_ROOT

if TYPE_CHECKING:
    from pathlib import Path

    from tests.support.persistence.database_backend import DatabaseBackend


class _Receiver:
    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.addresses: list[bytes] = []
        self.finish_reason: str = "stop"

    async def receive(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        header = await reader.readuntil(b"\r\n\r\n")
        self.addresses.append(header.splitlines()[0])
        length = next(
            int(h.split(b":", 1)[1])
            for h in header.splitlines()
            if h.lower().startswith(b"content-length:")
        )
        self.bodies.append(await reader.readexactly(length))
        body = json.dumps(
            {
                "id": "fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "freight",
                "usage": {"prompt_tokens": 42, "completion_tokens": 9, "total_tokens": 51},
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "{}"},
                        "finish_reason": self.finish_reason,
                    }
                ],
            }
        ).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()


class _Restriction:
    approved: bool = False

    def allows(self, *, access: dk.DataAccess) -> bool:
        return (
            self.approved
            and access.action in (dk.DataAction.PROCESS, dk.DataAction.TRANSMIT)
            and access.content is not None
            and b"synthetic freight quotation" in access.content
            and b"unapproved notice" not in access.content
        )


async def _calibrate(*, other: str, tmp_path: Path, request: dk.ModelRequest) -> None:
    second_target = dk.InferenceDestination(url=other + "/chat/completions", deployment="freight")
    control = dk.ManagedInferenceGateway(
        api_key="fixture",
        destination=second_target,
        access=replace(
            synthetic_access(destination=second_target), state_directory=tmp_path / "private"
        ),
    )
    _ = await control.generate(request=replace(request, instructions="control-marker"))


def _observe(
    *, allowed: tuple[tuple[str, int], ...], monkeypatch: pytest.MonkeyPatch
) -> list[object]:
    attempts: list[object] = []
    connect = socket.socket.connect

    def observe(connection: socket.socket, address: tuple[str, int]) -> None:
        attempts.append(address)
        assert address in allowed
        connect(connection, address)

    monkeypatch.setattr(socket.socket, "connect", observe)
    return attempts


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("vendor", [False, True])
@pytest.mark.parametrize("journal", [False, True])
async def test_exact_managed_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, vendor: bool, journal: bool
) -> None:
    receiver = _Receiver()
    listener = await asyncio.start_server(receiver.receive, host="127.0.0.1", port=0)
    alternate = await asyncio.start_server(receiver.receive, host="127.0.0.1", port=0)
    async with listener, alternate:
        pair = TypeAdapter(tuple[str, int])
        first = pair.validate_python(listener.sockets[0].getsockname(), strict=True)
        second = pair.validate_python(alternate.sockets[0].getsockname(), strict=True)
        base = f"http://127.0.0.1:{first[1]}/v1"
        other = f"http://127.0.0.1:{second[1]}/v1"
        attempts = _observe(allowed=(first, second), monkeypatch=monkeypatch)
        target = dk.InferenceDestination(
            url=base + "/chat/completions", deployment="openai/freight" if vendor else "freight"
        )
        request = make_request(
            name="doc", text="synthetic freight quotation", scope="Scope", arm="test"
        )
        access = replace(synthetic_access(destination=target), state_directory=tmp_path / "private")
        monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
        monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
        monkeypatch.setenv("HOME", str(tmp_path))
        grant = _Restriction()
        access = replace(access, authority=grant)

        def bind(*, base_url: str, deployment: str) -> dk.ModelGateway:
            route = (
                dk.LiteLLMGateway(
                    api_key="synthetic", api_base=base_url, model=deployment, access=access
                )
                if vendor
                else dk.ManagedInferenceGateway(
                    api_key="synthetic",
                    access=access,
                    destination=dk.InferenceDestination(
                        url=base_url + "/chat/completions", deployment=deployment
                    ),
                )
            )
            if journal:
                return dk.LocalReplayGateway(
                    path=tmp_path / "private" / "replay.sqlite3",
                    gateway=route,
                    access=access,
                    profile="fixture",
                )
            return route

        approved = bind(base_url=base, deployment=target.deployment)
        report = dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path, model_gateway=approved, inference=access.policy
            )
        ).inspect_configuration()
        assert report.inference.intended_routes == (target,)
        assert "synthetic" not in repr(report)
        with pytest.raises(dk.DispatchDeniedError):
            _ = await approved.generate(request=request)
        grant.approved = True
        with pytest.raises(dk.DispatchDeniedError):
            _ = await approved.generate(request=replace(request, instructions="unapproved notice"))
        for endpoint, model in (
            (base, "other"),
            (other, target.deployment),
            (base + "/private", target.deployment),
            (base.replace("127.0.0.1", "127.0.0.2"), target.deployment),
            (base.replace("http:", "https:"), target.deployment),
        ):
            changed = bind(base_url=endpoint, deployment=model)
            with pytest.raises(dk.DispatchDeniedError):
                _ = await changed.generate(request=request)
        assert attempts == []
        assert receiver.bodies == []
        for name in ("doc", "second"):
            output = await approved.generate(
                request=make_request(
                    name=name, text="synthetic freight quotation", scope="Scope", arm="test"
                )
            )
            assert output.output_json == "{}"
        assert receiver.addresses == [b"POST /v1/chat/completions HTTP/1.1"] * 2
        assert attempts == [first, first]
        assert len(receiver.bodies) == len(attempts)
        assert all(
            b"synthetic freight quotation" in b and b"unapproved notice" not in b
            for b in receiver.bodies
        )

        await _calibrate(other=other, tmp_path=tmp_path, request=request)
        assert attempts == [first, first, second]
        assert len(receiver.bodies) == len(attempts)
        assert b"control-marker" in receiver.bodies[-1]


class _InterruptedReceiver:
    def __init__(self, *, outcome: str) -> None:
        self.outcome: str = outcome
        self.received: list[bytes] = []
        self.accepted: asyncio.Event = asyncio.Event()
        self.release: asyncio.Event = asyncio.Event()
        self.finished: asyncio.Event = asyncio.Event()

    async def interrupt(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        header = await reader.readuntil(b"\r\n\r\n")
        size = next(
            int(h.split(b":", 1)[1])
            for h in header.splitlines()
            if h.lower().startswith(b"content-length:")
        )
        self.received.append(await reader.readexactly(size))
        self.accepted.set()
        if self.outcome == "cancel":
            _ = await self.release.wait()
        if self.outcome == "redirect":
            response = b"HTTP/1.1 307 Temporary Redirect\r\n"
            writer.write(response + b"Location: /v1/chat/completions\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
        writer.close()
        await writer.wait_closed()
        self.finished.set()


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("vendor", [False, True])
@pytest.mark.parametrize("journal", [False, True])
@pytest.mark.parametrize("outcome", ["redirect", "disconnect", "cancel"])
async def test_no_followup_even_after_reopening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str, *, vendor: bool, journal: bool
) -> None:
    receiver = _InterruptedReceiver(outcome=outcome)
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    listener = await asyncio.start_server(receiver.interrupt, host="127.0.0.1", port=0)
    async with listener:
        base = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}/v1"
        target = dk.InferenceDestination(
            url=base + "/chat/completions", deployment="openai/freight" if vendor else "freight"
        )
        request = make_request(name="doc", text="synthetic control", scope="Scope", arm="test")

        def open_adapter() -> dk.ModelGateway:
            access = replace(
                synthetic_access(destination=target), state_directory=tmp_path / "private"
            )
            adapter = (
                dk.LiteLLMGateway(
                    api_key="synthetic", model=target.deployment, api_base=base, access=access
                )
                if vendor
                else dk.ManagedInferenceGateway(
                    destination=target, api_key="synthetic", access=access
                )
            )
            return (
                dk.LocalReplayGateway(
                    path=tmp_path / "private" / "journal.sqlite3",
                    profile="control",
                    gateway=adapter,
                    access=access,
                    max_attempts=3,
                )
                if journal
                else adapter
            )

        task = asyncio.create_task(open_adapter().generate(request=request))
        try:
            _ = await asyncio.wait_for(receiver.accepted.wait(), timeout=10)
            if outcome == "cancel":
                _ = task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    _ = await task
            else:
                with pytest.raises(dk.DispatchUncertainError):
                    _ = await task
        finally:
            receiver.release.set()
        _ = await asyncio.wait_for(receiver.finished.wait(), timeout=5)
        with pytest.raises(dk.DispatchUncertainError):
            _ = await open_adapter().generate(request=replace(request, retry_cancelled=True))
        assert len(receiver.received) == 1
        assert b"synthetic control" in receiver.received[0]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_uncertainty_follows_the_database_across_worker_roots(
    tmp_path: Path, database_backend: DatabaseBackend
) -> None:
    config = database_backend.config
    _, revision = await create_discovery_workspace(path=tmp_path, gateway=None, config=config)
    database = (
        dk.SQLite(path=tmp_path / ".domain-kernel" / "state.sqlite3")
        if isinstance(config.database, dk.SQLite)
        else config.database
    )
    receiver = _InterruptedReceiver(outcome="disconnect")
    async with await asyncio.start_server(receiver.interrupt, host="127.0.0.1", port=0) as server:
        destination = dk.InferenceDestination(
            url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/send", deployment="freight"
        )
        for root in (tmp_path, tmp_path / "second-worker"):
            client = dk.Client(
                actor="editor",
                config=dk.ClientConfiguration(
                    base_dir=root,
                    database=database,
                    model_gateway=dk.ManagedInferenceGateway(
                        destination=destination, api_key="fixture"
                    ),
                    inference=synthetic_access(destination=destination).policy,
                ),
                integrations=dk.ClientIntegrations(data_authority=SyntheticAuthority()),
            )
            project = await client.get_project(name="recruitment")
            model = await project.get_model(name="locators")
            with pytest.raises(dk.DispatchUncertainError):
                _ = await model.extract_proposals(
                    source_revisions=[revision], idempotency_key="single"
                )
            assert len(receiver.received) == 1
        # A separate, explicitly requested operation with the same material can still run.
        with pytest.raises(dk.DispatchUncertainError):
            _ = await model.extract_proposals(source_revisions=[revision], idempotency_key="new")
        first, second = receiver.received
        assert first == second
        if isinstance(database, dk.SQLite):
            assert (await client.inspect_database()).status == "ready"


async def _check_unspent(*, model: dk.Model, attempts: int) -> None:
    (blocked,) = (await model.list_discovery_runs()).items
    history = await model.get_discovery_history(run_id=blocked.id)
    assert history.limits
    assert history.limits["inference.max_calls_per_run"].used == 0
    assert history.limits["discovery.max_attempts"].remaining == attempts


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("journal", [False, True])
@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("cancel", [True, False])
async def test_uncertainty_reaches_the_public_caller(
    tmp_path: Path, attempts: int, *, compact: bool, journal: bool, cancel: bool
) -> None:
    receiver = _InterruptedReceiver(outcome="cancel" if cancel else "disconnect")
    _, revision = await create_discovery_workspace(path=tmp_path, gateway=None)
    server = await asyncio.start_server(receiver.interrupt, host="127.0.0.1", port=0)
    async with server:
        destination = dk.InferenceDestination(
            url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/send", deployment="freight"
        )
        transport = dk.ManagedInferenceGateway(destination=destination, api_key="fixture")
        gateway = (
            dk.LocalReplayGateway(
                path=tmp_path / "private" / "test.sqlite3",
                profile="fixture",
                gateway=transport,
                max_attempts=attempts,
            )
            if journal
            else transport
        )

        async def open_model(*, approved: bool) -> dk.Model:
            class Grant:
                def allows(self, *, access: dk.DataAccess) -> bool:
                    return approved or access.action is not dk.DataAction.TRANSMIT

            client = dk.Client(
                actor="editor",
                config=dk.ClientConfiguration(
                    base_dir=tmp_path,
                    model_gateway=gateway,
                    inference=dk.InferencePolicy(
                        offline=True,
                        allow_loopback_http=True,
                        authorized_local_destinations=(destination,),
                        max_attempts=attempts,
                    ),
                ),
                integrations=dk.ClientIntegrations(data_authority=Grant()),
            )
            assert client.inspect_configuration().inference.permitted_destinations == (destination,)
            project = await client.get_project(name="recruitment")
            return await project.get_model(name="locators")

        async def run(*, model: dk.Model, reopen: bool) -> None:
            if compact:
                if reopen:
                    recorded = (await model.list_discovery_runs()).items[0]
                    result = await model.resume_discovery(run_id=recorded.id)
                else:
                    result = await model.discover(sources=[revision], idempotency_key="compact")
                assert result.status is dk.RunStatus.FAILED
                assert result.failures
            else:
                with pytest.raises(dk.DispatchUncertainError):
                    _ = await model.extract_proposals(
                        source_revisions=[revision], idempotency_key="single"
                    )

        denied = await open_model(approved=False)
        if compact:
            await run(model=denied, reopen=False)
            await _check_unspent(model=denied, attempts=attempts)
        else:
            with pytest.raises(dk.DispatchDeniedError):
                _ = await denied.extract_proposals(
                    source_revisions=[revision], idempotency_key="single"
                )
        assert not receiver.received
        task = asyncio.create_task(run(model=await open_model(approved=True), reopen=compact))
        try:
            _ = await asyncio.wait_for(receiver.accepted.wait(), timeout=8)
            if cancel:
                _ = task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                await task
        finally:
            receiver.release.set()
        _ = await asyncio.wait_for(receiver.finished.wait(), timeout=5)
        await run(model=await open_model(approved=True), reopen=True)
        assert len(receiver.received) == 1
        assert DISCOVERY_STATEMENT.encode() in receiver.received[0]


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("vendor", [False, True])
async def test_unavailable_local_endpoint_never_changes_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, vendor: bool
) -> None:
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    recipient = _Receiver()
    server = await asyncio.start_server(
        recipient.receive, host="127.0.0.1", port=0, start_serving=False
    )
    async with server:
        endpoint = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        base = f"http://127.0.0.1:{endpoint[1]}/v1"
        target = dk.InferenceDestination(
            url=base + "/chat/completions", deployment="openai/freight" if vendor else "freight"
        )
        access = dk.InferenceAccess(
            policy=dk.InferencePolicy(
                offline=True, allow_loopback_http=True, authorized_local_destinations=(target,)
            ),
            authority=synthetic_access(destination=target).authority,
            state_directory=tmp_path / "private",
        )
        route = (
            dk.LiteLLMGateway(
                api_base=base, model=target.deployment, api_key="fixture", access=access
            )
            if vendor
            else dk.ManagedInferenceGateway(api_key="fixture", destination=target, access=access)
        )
        journal = dk.LocalReplayGateway(
            path=tmp_path / "private" / "record.sqlite3",
            profile="only",
            gateway=route,
            access=access,
            max_attempts=3,
        )
        request = replace(
            make_request(name="doc", text="freight", scope="Scope", arm="availability"),
            timeout_seconds=2.0,
        )
        attempts = _observe(allowed=(endpoint,), monkeypatch=monkeypatch)
        for _ in range(2):
            with pytest.raises(dk.DispatchDeniedError):
                _ = await journal.generate(request=request)
        assert not recipient.bodies
        assert attempts == [endpoint, endpoint]
        await server.start_serving()
        assert (await journal.generate(request=request)).output_json == "{}"
        assert attempts == [endpoint, endpoint, endpoint]
        assert len(recipient.bodies) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_litellm_denies_a_completion_that_bypasses_the_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Keep LiteLLM's import-time warning filters and partially loaded modules out of pytest.
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-E",
        "-s",
        "-W",
        "error",
        "-m",
        "tests.support.discovery.litellm_bypass",
        str(tmp_path),
        cwd=REPOSITORY_ROOT,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(30):
            output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            _ = await process.wait()
    assert process.returncode == 0
    assert output == b"denied without a connection\n"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_litellm_checks_the_reply_before_vendor_logging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("HOME", str(tmp_path))
    receiver = _Receiver()
    async with await asyncio.start_server(receiver.receive, host="127.0.0.1", port=0) as server:
        base = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
        target = dk.InferenceDestination(
            url=base + "/chat/completions", deployment="openai/freight"
        )

        def connect() -> dk.LiteLLMGateway:
            return dk.LiteLLMGateway(
                api_base=base,
                model=target.deployment,
                api_key="fixture",
                access=replace(synthetic_access(destination=target), state_directory=tmp_path),
            )

        request = replace(
            make_request(name="doc", text="Freight.", scope="Scope", arm="checked"),
            provider_stage="extract",
        )
        with caplog.at_level("INFO"):
            response = await connect().generate(request=request)
            assert response.output_json == "{}"
            assert "input=42 output=9" in caplog.text
            receiver.finish_reason = "length"
            with pytest.raises(TruncatedResponseError):
                _ = await connect().generate(request=replace(request, request_id="truncated"))

            receiver.finish_reason = "private-quotation-172"
            invalid = replace(request, request_id="invalid")
            with pytest.raises(dk.DispatchUncertainError) as error:
                _ = await connect().generate(request=invalid)
            with pytest.raises(dk.DispatchUncertainError):
                _ = await connect().generate(request=invalid)
        assert receiver.finish_reason not in caplog.text
        assert receiver.finish_reason not in str(error.value)
        expected_sends = 3  # success, truncation and the single unresolved handoff
        assert len(receiver.bodies) == expected_sends
