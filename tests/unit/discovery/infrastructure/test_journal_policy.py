"""Observe delivered attempts, owner access and physical journal contents independently."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from tests.support.discovery.delivery import POLICY, Script
from tests.support.discovery.make_request import make_request

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.asyncio

_REQUEST = make_request(name="doc", text="source-mark-32", scope="Scope", arm="journals")
_REPLY = dk.ModelResponse(output_json='{"reply":"response-mark-31"}', model_id="fixture")


class _Receiver:
    def __init__(self) -> None:
        self.calls: list[dk.ModelRequest] = []

    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        self.calls.append(request)
        return _REPLY


@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("retry_cancelled", [False, True])
@pytest.mark.parametrize("retain", [False, True])
@pytest.mark.parametrize("failure", ["cancel", "timeout"])
async def test_an_uncertain_send_is_never_repeated(
    tmp_path: Path, attempts: int, failure: str, *, retry_cancelled: bool, retain: bool
) -> None:
    observed = asyncio.Event()
    calls: list[str] = []

    class Receiver:
        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            calls.append(request.request_id)
            observed.set()
            if failure == "cancel":
                _ = await asyncio.Event().wait()
            raise TimeoutError

    def open_journal() -> dk.LocalReplayGateway:
        return dk.LocalReplayGateway(
            path=tmp_path / "responses.sqlite3",
            profile="test",
            max_attempts=attempts,
            retain_responses=retain,
            gateway=dk.HostManagedGateway(gateway=Receiver(), integration_id="recording"),
        )

    request = replace(_REQUEST, retry_cancelled=retry_cancelled)
    task = asyncio.create_task(open_journal().generate(request=request))
    _ = await asyncio.wait_for(observed.wait(), timeout=5)
    if failure == "cancel":
        _ = task.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await task
    else:
        with pytest.raises(dk.InferenceError, match="timed out") as timed:
            _ = await task
        assert not timed.value.retryable
    with pytest.raises(dk.InferenceError, match=r"unresolved|timed out") as caught:
        _ = await open_journal().generate(
            request=replace(request, retry_cancelled=not retry_cancelled)
        )
    assert not caught.value.retryable
    assert calls == [request.request_id]


@pytest.mark.parametrize("requests", [True, False])
@pytest.mark.parametrize("responses", [True, False])
async def test_separate_journal_permissions(
    tmp_path: Path, *, requests: bool, responses: bool
) -> None:
    path = tmp_path / "responses.sqlite3"
    receiver = _Receiver()
    access = dk.InferenceAccess(requests=requests, responses=responses)
    gateway = dk.LocalReplayGateway(
        path=path,
        profile="marker",
        access=access,
        retain_responses=responses,
        gateway=dk.HostManagedGateway(gateway=receiver, integration_id="fixture", access=access),
    )
    assert await gateway.generate(request=_REQUEST) == _REPLY
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("""SELECT request IS NOT NULL, payload IS NOT NULL, digest IS NOT NULL
            FROM captures JOIN responses USING(key)""").fetchall() == [
            (int(requests), int(responses), 1)
        ]
    content = path.read_bytes()
    assert (b"source-mark-32" in content) is requests
    assert (b"response-mark-31" in content) is responses
    if responses:
        assert await replace(gateway, gateway=None).generate(request=_REQUEST) == _REPLY
    else:
        with pytest.raises(dk.ReplayUnavailableError):
            _ = await gateway.generate(request=_REQUEST)
    assert receiver.calls == [_REQUEST]


async def test_historical_read_grant_is_independent_of_new_writes(tmp_path: Path) -> None:
    path = tmp_path / "responses.sqlite3"
    receiver = _Receiver()
    delegate = dk.HostManagedGateway(gateway=receiver, integration_id="historical")
    gateway = dk.LocalReplayGateway(
        path=path, profile="v2", retain_responses=True, gateway=delegate
    )
    assert await gateway.generate(request=_REQUEST) == _REPLY
    with closing(sqlite3.connect(path)) as db, db:
        _ = db.execute("DROP TABLE citations")
        _ = db.execute("DROP TABLE captures")
    before = path.read_bytes()

    class NoReads:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return access.action is not dk.DataAction.READ

    for other in (
        dk.LocalReplayGateway(path=path, profile="v2", gateway=delegate),
        replace(gateway, retain_responses=False),
        replace(gateway, access=dk.InferenceAccess(authority=NoReads())),
    ):
        with pytest.raises(dk.ReplayUnavailableError):
            _ = await other.generate(request=_REQUEST)
        assert path.read_bytes() == before
    read = replace(gateway, access=dk.InferenceAccess(responses=False))
    assert await read.generate(request=_REQUEST) == _REPLY
    with pytest.raises(dk.DispatchDeniedError):
        _ = await read.generate(request=replace(_REQUEST, instructions="new"))
    assert path.read_bytes() == before
    with closing(sqlite3.connect(path)) as db, db:
        _ = db.execute("UPDATE responses SET payload='malformed-marker'")
    with pytest.raises(dk.ReplayUnavailableError) as refusal:
        _ = await gateway.generate(request=_REQUEST)
    assert "malformed-marker" not in str(refusal.value)
    assert receiver.calls == [_REQUEST]


async def test_opaque_and_nonprivate_delegation_fails_before_handoff(tmp_path: Path) -> None:
    receiver = _Receiver()
    path = tmp_path / "responses.sqlite3"
    journal = dk.LocalReplayGateway(
        path=path, profile="fresh", gateway=receiver, retain_responses=True
    )
    with pytest.raises(dk.DispatchDeniedError):
        _ = await journal.generate(request=_REQUEST)
    trusted = replace(
        journal, gateway=dk.HostManagedGateway(gateway=receiver, integration_id="fixture")
    )
    path.chmod(0o640)
    with pytest.raises(dk.ReplayUnavailableError, match="owner-only"):
        _ = await trusted.generate(request=_REQUEST)
    assert not receiver.calls
    path.chmod(0o600)
    assert await trusted.generate(request=_REQUEST) == _REPLY
    assert receiver.calls == [_REQUEST]


@pytest.mark.parametrize("retention", [None, False, True])
async def test_routed_and_default_journal_copies_are_independent_of_transmission(
    tmp_path: Path, *, retention: bool | None
) -> None:
    provider = Script()
    route = Script()
    graph = dk.LangGraphDiscoveryGateway(
        directory=tmp_path / "audit",
        gateway=dk.HostManagedGateway(gateway=provider, integration_id="stages"),
        stage_routes={
            dk.DiscoveryStage.VERIFY: dk.DiscoveryStageRoute(
                gateway=dk.HostManagedGateway(gateway=route, integration_id="verify"),
                profile="verify",
            )
        },
        profile="delivery",
        evidence_bound=False,
    )
    if retention is not None:
        graph = replace(graph, retain_responses=retention)
    request = make_request(name="doc", text=POLICY, scope="Scope", arm="routed")
    assert "delivery-time" in (await graph.generate(request=request)).output_json
    assert provider.attempts == ["extract", "coverage"]
    assert route.attempts == ["verify"]
    for filename in ("stages.sqlite3", "stage-routes.sqlite3"):
        path = graph.directory / filename
        with closing(sqlite3.connect(path)) as db:
            rows = db.execute(
                "SELECT digest IS NOT NULL, payload IS NOT NULL FROM responses"
            ).fetchall()
        assert rows
        assert set(rows) == {(1, int(retention is True))}
    assert (graph.directory / "checkpoints").exists() is (retention is True)
    if retention is not True:
        with pytest.raises(dk.ReplayUnavailableError):
            _ = await graph.generate(request=request)
        assert provider.attempts == ["extract", "coverage"]
        assert route.attempts == ["verify"]


async def test_checkpoint_creation_does_not_require_a_historical_read_grant(tmp_path: Path) -> None:
    class Authority:
        reading: bool = False

        def allows(self, *, access: dk.DataAccess) -> bool:
            return self.reading or access.action is not dk.DataAction.READ

    authority = Authority()
    access = dk.InferenceAccess(authority=authority, responses=True)
    provider = Script()
    graph = dk.LangGraphDiscoveryGateway(
        directory=tmp_path / "private",
        gateway=dk.HostManagedGateway(gateway=provider, integration_id="stages", access=access),
        access=access,
        profile="freight",
        retain_responses=True,
        evidence_bound=False,
    )
    request = make_request(name="doc", text=POLICY, scope="Scope", arm="checkpoint")
    created = await graph.generate(request=request)
    assert "delivery-time" in created.output_json
    calls = tuple(provider.attempts)
    assert calls
    with pytest.raises(dk.ReplayUnavailableError):
        _ = await graph.generate(request=request)
    authority.reading = True
    assert (await graph.generate(request=request)).output_json == created.output_json
    assert tuple(provider.attempts) == calls
