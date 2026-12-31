"""Observe the installed discovery workflow at its configured gateway boundary."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING, final, override

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.inference import fixture_gateway

if TYPE_CHECKING:
    from pathlib import Path

    from tests.support.persistence.database_backend import DatabaseBackend

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@final
class _ObservedGateway(dk.ModelGateway):
    """Report zero on just the first send and independently observe the saved marker."""

    supports_schema_discovery = True

    def __init__(self) -> None:
        self.provider = V23Gateway(malformed=True)
        self.requests = self.provider.requests

        self.model: dk.Model | None = None
        self.recorded: list[dk.DiscoveryHistory] = []

    @override
    async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
        assert self.model is not None
        (run,) = (await self.model.list_discovery_runs()).items
        self.recorded.append(await self.model.get_discovery_history(run_id=run.id))
        response = await self.provider.generate(request=request)
        return replace(response, input_tokens=0) if len(self.requests) == 1 else response


async def test_invalid_retries_are_counted_before_the_host_receives_them(tmp_path: Path) -> None:
    gateway = _ObservedGateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway)
    gateway.model = model
    result = await model.discover(sources=[source])
    assert result.status is dk.RunStatus.FAILED
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    (request,) = invocation.requests
    assert len(request.attempts) == len(gateway.recorded) == len(gateway.requests) > 1
    previous = None
    for ordinal, (entry, attempt) in enumerate(
        zip(gateway.recorded, request.attempts, strict=True), 1
    ):
        possible = entry.invocations[0].requests[0].attempts[-1]
        assert possible.id == attempt.id
        assert possible.outcome == "possible"
        assert possible.uncertain
        assert possible.ended_at is None
        assert possible.elapsed_seconds is None
        assert attempt.outcome == "invalid"
        assert not attempt.uncertain
        assert attempt.trigger == ("initial" if ordinal == 1 else "retry")
        assert attempt.predecessor_id == previous
        assert attempt.ordinal == ordinal
        assert attempt.report.input_tokens == (0 if ordinal == 1 else None)
        assert attempt.report.output_tokens is None
        assert attempt.report.snapshot is None
        assert attempt.request_id == request.id
        assert attempt.invocation_id == invocation.id
        assert attempt.run_id == result.id
        assert attempt.elapsed_seconds is not None
        assert attempt.transport is None
        assert attempt.provider_transformation is None
        assert attempt.response_bytes == len(b'{"concepts":')
        assert attempt.size == "exact"
        assert not attempt.replay.available
        previous = attempt.id
    assert invocation.outcome == "failed"
    assert request.invocation_id == invocation.id
    assert invocation.run_id == result.id
    assert len({item.id for item in request.attempts}) == len(gateway.requests)
    project = await dk.Client(
        actor="editor", config=dk.ClientConfiguration(base_dir=tmp_path)
    ).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    assert await reopened.get_discovery_history(run_id=result.id) == history
    assert len(request.attempts) == len(gateway.requests)


@pytest.mark.parametrize("first", [dk.DataCategory.MODEL_REQUEST, dk.DataCategory.MODEL_RESPONSE])
async def test_removal_revokes_only_the_selected_capture(
    tmp_path: Path, first: dk.DataCategory
) -> None:

    provider = V23Gateway()
    gateway = dk.LocalReplayGateway(
        path=tmp_path / "private" / "replay.sqlite3",
        profile="depot/1",
        gateway=provider,
        retain_responses=True,
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(gateway),
        retention=dk.DataRetentionPolicy(model_requests=True, model_responses=True),
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    result = await model.discover(sources=[source])
    assert result.status is dk.RunStatus.NEEDS_REVIEW
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    request = invocation.requests[0]
    (attempt,) = request.attempts
    assert attempt.replay.available
    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    observed = await project.inspect_retained_data(source_revision=source)
    targets = {item.category: item.reference for item in observed.items}
    assert (
        await project.replay_response(payload=targets[dk.DataCategory.MODEL_RESPONSE])
    ).output_json
    for index, category in enumerate(
        (
            first,
            dk.DataCategory.MODEL_REQUEST
            if first is dk.DataCategory.MODEL_RESPONSE
            else dk.DataCategory.MODEL_RESPONSE,
        )
    ):
        plan = await project.plan_data_removal(
            targets=tuple(item.reference for item in observed.items if item.category is category)
        )
        assert (await project.remove_data(plan=plan, idempotency_key=f"remove-{index}")).verified
        reopened = await project.get_model(name="locators")
        current = await reopened.get_discovery_history(run_id=result.id)
        assert current.version == history.version
        actual = current.invocations[0].requests[0].attempts[0]
        assert not actual.replay.available
        assert actual.replay.request == (
            "removed" if index or first is dk.DataCategory.MODEL_REQUEST else "available"
        )
        assert actual.replay.response == (
            "removed" if index or first is dk.DataCategory.MODEL_RESPONSE else "available"
        )
        assert replace(actual, replay=attempt.replay) == attempt
    assert len(provider.requests) == len(invocation.requests)


@pytest.mark.parametrize("retained", [False, True])
async def test_history_diagnostics_and_journal_are_independently_authorized(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    *,
    retained: bool,
) -> None:
    raw = "BENIGN-ONLY-AT-THE-WIRE"
    credential = "sk-FIXTURE-NOT-A-KEY"
    journal = tmp_path / "private" / "replay.sqlite3"
    sent: list[str] = []

    class Host:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            sent.append(request.request_id)
            if len(sent) == 1:
                return dk.ModelResponse(output_json=raw, model_id="test/controlled", input_tokens=0)
            raise dk.InferenceError(message=credential + raw)

    class Deny:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return access.category not in (
                dk.DataCategory.MODEL_RESPONSE,
                dk.DataCategory.MODEL_REQUEST,
            )

    gateway = dk.LocalReplayGateway(
        path=journal,
        profile="delivery",
        gateway=Host(),
        retain_responses=retained,
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(gateway),
        retention=dk.DataRetentionPolicy(model_requests=retained, model_responses=retained),
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    result = await model.discover(sources=[source])
    assert result.status is dk.RunStatus.FAILED
    history = await model.get_discovery_history(run_id=result.id)
    (request,) = history.invocations[0].requests
    first, failure = request.attempts
    assert first.outcome == "invalid"
    assert not first.replay.available
    assert first.replay.response == ("removed" if retained else "omitted")
    assert first.replay.request == ("available" if retained else "omitted")
    assert first.diagnostic is not None
    assert str(first.ceiling_bytes) in first.diagnostic
    assert failure.outcome == "failed"
    assert not failure.replay.available
    assert len(set(sent)) == 1
    assert sent[0] == f"{result.id.value}/{request.id}"
    assert raw not in repr(history) + repr(result) + caplog.text
    assert credential not in repr(history) + repr(result) + caplog.text
    workspace = tmp_path / ".domain-kernel"
    state = (workspace / "state.sqlite3").read_bytes()
    assert raw.encode() not in state
    assert credential.encode() not in state
    assert credential.encode() not in journal.read_bytes()
    with closing(sqlite3.connect(f"{journal.as_uri()}?mode=ro", uri=True)) as db:
        records = TypeAdapter(list[tuple[bytes | None, bytes | None]]).validate_python(
            db.execute(
                """SELECT request,payload FROM captures JOIN responses USING(key)
                   ORDER BY responses.rowid"""
            ).fetchall(),
            strict=True,
        )
    assert all((body is not None) == retained for body, _ in records)
    assert records[0][1] is None
    assert raw.encode() not in journal.read_bytes()
    assert records[1][1] is None
    private = workspace / "inference" / "receipt-key.sqlite3"
    assert private.stat().st_mode & 0o077 == 0
    with closing(sqlite3.connect(f"{private.as_uri()}?mode=ro", uri=True)) as db:
        secret = TypeAdapter(bytes).validate_python(
            db.execute("SELECT secret FROM receipt_key").fetchone()[0], strict=True
        )
    visible = repr(history).encode() + caplog.text.encode() + journal.read_bytes() + state
    assert all(form not in visible for form in (secret, secret.hex().encode()))
    current = await dk.Client(
        actor="editor", config=config, integrations=dk.ClientIntegrations(data_authority=Deny())
    ).get_project(name="recruitment")
    restricted = await (await current.get_model(name="locators")).get_discovery_history(
        run_id=result.id
    )
    limited = restricted.invocations[0].requests[0].attempts[0]
    assert (
        limited.replay.response
        == limited.replay.request
        == ("restricted" if retained else "omitted")
    )
    assert replace(limited, replay=first.replay) == first
    assert (workspace / "state.sqlite3").read_bytes() == state
    assert len(sent) == len(request.attempts)


@pytest.mark.parametrize("sidecar", [False, True])
async def test_rejected_response_is_never_retained_even_with_capture(
    tmp_path: Path, *, sidecar: bool
) -> None:
    marker = "benign-rejected-body"
    limit = 512 * 1024
    attempts: list[str] = []

    class Oversized:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            attempts.append(request.request_id)
            return dk.ModelResponse(
                output_json=marker if sidecar else marker.ljust(limit + 1, "x"),
                discovery_coverage_json="x" * (limit + 1 - len(marker)) if sidecar else None,
                model_id="normal",
                output_tokens=1,
            )

    journal = tmp_path / "private" / "replay.sqlite3"
    gateway = dk.LocalReplayGateway(
        path=journal,
        profile="bounded",
        gateway=Oversized(),
        retain_responses=True,
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(gateway),
        retention=dk.DataRetentionPolicy(model_requests=True, model_responses=True),
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    result = await model.discover(sources=[source])
    assert result.status is dk.RunStatus.FAILED
    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    history = await reopened.get_discovery_history(run_id=result.id)
    (request,) = history.invocations[0].requests
    assert len(attempts) == len(request.attempts) > 0
    for attempt in request.attempts:
        assert attempt.outcome == "oversize"
        assert attempt.report.output_tokens == 1
        assert attempt.response_bytes == limit + 1
        assert attempt.size == "exact"
        assert attempt.ceiling_bytes == limit
        assert attempt.replay.request == "available"
        assert attempt.replay.response == "omitted"
        assert not attempt.replay.available
    assert marker not in repr(history) + repr(result)
    assert marker.encode() not in journal.read_bytes()
    assert marker.encode() not in (tmp_path / ".domain-kernel/state.sqlite3").read_bytes()
    with closing(sqlite3.connect(f"{journal.as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("SELECT digest,payload FROM responses").fetchall() == [
            ("oversize", None) for _ in attempts
        ]


async def test_historical_ordinal_journal_stays_exact_and_separate(tmp_path: Path) -> None:
    provider = V23Gateway()
    model, source = await create_discovery_workspace(path=tmp_path, gateway=provider)
    _ = await model.discover(sources=[source], idempotency_key="current")
    request = provider.requests[0]
    fields = TypeAdapter(dict[str, object]).validate_json(request.context_json or "{}")
    assert "attempt" not in fields
    historical = replace(
        request, context_json=json.dumps({**fields, "attempt": 1}), request_id="old-ordinal"
    )
    path = tmp_path / "private" / "replay.sqlite3"
    journal = dk.LocalReplayGateway(
        path=path,
        profile="delivery",
        gateway=fixture_gateway(provider),
        retain_responses=True,
    )
    reply = await journal.generate(request=historical)
    lookup = replace(journal, gateway=None)
    assert await lookup.generate(request=historical) == reply
    with pytest.raises(dk.ReplayUnavailableError):
        _ = await lookup.generate(request=request)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        old = TypeAdapter(tuple[str, str, bytes]).validate_python(
            db.execute("SELECT key,digest,payload FROM responses").fetchone(), strict=True
        )
    calls = len(provider.requests)
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=journal,
        retention=dk.DataRetentionPolicy(model_responses=True),
    )
    client = dk.Client(actor="editor", config=config)
    current = await (await client.get_project(name="recruitment")).get_model(name="locators")
    result = await current.discover(sources=[source], idempotency_key="new-journal")
    history = await current.get_discovery_history(run_id=result.id)
    assert result.status == dk.RunStatus.NEEDS_REVIEW
    requests = history.invocations[0].requests
    assert len(provider.requests) - calls == len(requests) > 0
    assert all(len(item.attempts) == 1 and not item.journal_reads for item in requests)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        rows = TypeAdapter(list[tuple[str, str, bytes]]).validate_python(
            db.execute("SELECT key,digest,payload FROM responses ORDER BY rowid").fetchall(),
            strict=True,
        )
        assert rows[0] == old
        assert len(rows) == 1 + len(requests)
        assert all(row[0].startswith("hmac-sha256:") for row in rows[1:])
        assert all(row[1].startswith("hmac-sha256:") for row in rows[1:])
    assert await lookup.generate(request=historical) == reply
    assert len(provider.requests) - calls == len(requests)


async def test_swapped_payloads_and_missing_key_never_enable_exact_replay(tmp_path: Path) -> None:
    provider = V23Gateway()
    path = tmp_path / "private" / "replay.sqlite3"
    journal = dk.LocalReplayGateway(
        path=path, profile="delivery", gateway=provider, retain_responses=True
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(journal),
        retention=dk.DataRetentionPolicy(model_requests=True, model_responses=True),
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=journal, config=config)
    result = await model.discover(sources=[source])
    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    calls = len(provider.requests)
    original = await model.get_discovery_history(run_id=result.id)
    (reader,) = original.invocations
    assert all(item.attempts[0].replay.available for item in reader.requests)
    with closing(sqlite3.connect(path)) as db, db:
        first, second = TypeAdapter(list[tuple[str, str, bytes]]).validate_python(
            db.execute("SELECT key,digest,payload FROM responses ORDER BY rowid").fetchall(),
            strict=True,
        )
        _ = db.execute(
            "UPDATE responses SET digest=?,payload=? WHERE key=?", (second[1], second[2], first[0])
        )
    changed = await model.get_discovery_history(run_id=result.id)
    assert changed.invocations[0].requests[0].attempts[0].replay.response == "unknown"
    inventory = await project.inspect_retained_data(source_revision=source)
    replies = {
        item.reference.key: item.reference
        for item in inventory.items
        if item.category == dk.DataCategory.MODEL_RESPONSE
    }
    with pytest.raises(dk.ReplayUnavailableError):
        _ = await project.replay_response(payload=replies[first[0]])
    assert (await project.replay_response(payload=replies[second[0]])).output_json
    key = tmp_path / ".domain-kernel/inference/receipt-key.sqlite3"
    _ = key.rename(key.with_suffix(".offline"))
    restricted = await model.get_discovery_history(run_id=result.id)
    assert restricted.key_version == original.key_version
    assert all(
        item.attempts[0].replay
        == dk.ReplayAvailability(request="restricted", response="restricted")
        for item in restricted.invocations[0].requests
    )
    with pytest.raises(dk.ReplayUnavailableError):
        _ = await project.replay_response(payload=replies[second[0]])
    assert not key.exists()
    assert len(provider.requests) == calls


@pytest.mark.parametrize("outcome", ["truncated", "timeout"])
async def test_cached_failure_is_a_local_read_not_a_second_dispatch(
    tmp_path: Path, outcome: str
) -> None:
    observed: list[str] = []

    class Interrupted:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            observed.append(request.request_id)
            if outcome == "timeout":
                raise TimeoutError
            raise TruncatedResponseError(
                response=TruncatedResponse(
                    fragment="incomplete",
                    model_id="depot-v1",
                    provider_request_id=None,
                    provider_endpoint="fixture",
                    input_tokens=0,
                    output_tokens=None,
                )
            )

    journal = dk.LocalReplayGateway(
        path=tmp_path / "private" / "replay.sqlite3",
        profile="depot/1",
        gateway=Interrupted(),
        retain_responses=True,
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(journal),
        retention=dk.DataRetentionPolicy(model_requests=True, model_responses=True),
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=journal, config=config)
    result = await model.discover(sources=[source], idempotency_key="depot")
    original = await model.get_discovery_history(run_id=result.id)
    (request,) = original.invocations[0].requests
    (send,) = request.attempts
    assert send.outcome == outcome
    assert not send.replay.available
    assert send.replay.response == "omitted"
    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    _ = await reopened.resume_discovery(run_id=result.id)
    history = await reopened.get_discovery_history(run_id=result.id)
    (current,) = history.invocations[0].requests
    assert current.attempts == (send,)
    assert len(observed) == 1
    assert len(current.journal_reads) > len(request.journal_reads)
    assert all(
        item.attempt_id == send.id and item.outcome == outcome for item in current.journal_reads
    )
    assert await reopened.get_discovery_history(run_id=result.id) == history


async def test_inner_journal_retry_closes_the_declined_reservation(tmp_path: Path) -> None:
    provider = V23Gateway()
    observed: list[str] = []

    class FirstRefused:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            observed.append(request.request_id)
            if len(observed) == 1:
                raise dk.DispatchDeniedError(message="Not sent", retryable=True)
            return await provider.generate(request=request)

    journal = dk.LocalReplayGateway(
        path=tmp_path / "private" / "replay.sqlite3",
        profile="depot/1",
        gateway=FirstRefused(),
        max_attempts=2,
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=journal)
    result = await model.discover(sources=[source])
    assert result.status == dk.RunStatus.NEEDS_REVIEW
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    assert len(observed) == sum(len(item.attempts) for item in invocation.requests)
    denied, sent = invocation.requests[0].attempts
    assert denied.outcome == "denied"
    assert denied.ended_at is not None
    assert not denied.uncertain
    assert sent.predecessor_id == denied.id
    assert sent.outcome == "success"
    assert not history.outstanding_steps


@pytest.mark.parametrize("truncated", [False, True])
async def test_host_credentials_in_receipt_metadata_do_not_reach_the_journal(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, *, truncated: bool
) -> None:
    marker = "sk-FIXTURE-ONLY-NOT-A-KEY"
    provider = V23Gateway()

    class Host:
        supports_schema_discovery: bool = True

        async def generate(self, *, request: dk.ModelRequest) -> dk.ModelResponse:
            response = await provider.generate(request=request)
            if truncated:
                raise TruncatedResponseError(
                    response=TruncatedResponse(
                        fragment="unfinished",
                        model_id="depot/1",
                        provider_request_id="Bearer " + marker,
                        provider_endpoint="fixture",
                        input_tokens=0,
                        output_tokens=None,
                    )
                )
            return replace(response, model_id=marker, input_tokens=0)

    path = tmp_path / "private" / "replay.sqlite3"
    journal = dk.LocalReplayGateway(
        path=path, profile="delivery", gateway=Host(), retain_responses=True
    )
    config = dk.ClientConfiguration(
        base_dir=tmp_path,
        model_gateway=fixture_gateway(journal),
        retention=dk.DataRetentionPolicy(model_requests=True, model_responses=True),
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=journal, config=config)
    result = await model.discover(sources=[source])
    history = await model.get_discovery_history(run_id=result.id)
    (send,) = history.invocations[0].requests[0].attempts
    assert marker not in repr(history) + repr(result) + caplog.text
    assert marker.encode() not in path.read_bytes()
    assert marker.encode() not in (tmp_path / ".domain-kernel/state.sqlite3").read_bytes()
    assert send.report.input_tokens == 0
    assert not send.replay.available
    assert result.status == dk.RunStatus.FAILED
    assert len(provider.requests) == 1


@pytest.mark.parametrize("outer", [False, True])
async def test_response_only_replay_is_independent_of_journal_order(
    tmp_path: Path, database_backend: DatabaseBackend, *, outer: bool
) -> None:
    provider = V23Gateway()
    inner = dk.LocalReplayGateway(
        path=tmp_path / "inner" / "replay.sqlite3",
        profile="inner",
        gateway=provider,
        retain_responses=not outer,
    )
    gateway = dk.LocalReplayGateway(
        path=tmp_path / "outer" / "replay.sqlite3",
        profile="outer",
        gateway=inner,
        retain_responses=outer,
    )
    config = database_backend.config.model_copy(
        update={
            "model_gateway": fixture_gateway(gateway),
            "retention": dk.DataRetentionPolicy(model_requests=False, model_responses=True),
        }
    )
    model, source = await create_discovery_workspace(path=tmp_path, gateway=gateway, config=config)
    result = await model.discover(sources=[source])
    assert result.status is dk.RunStatus.NEEDS_REVIEW
    project = await dk.Client(actor="editor", config=config).get_project(name="recruitment")
    reopened = await project.get_model(name="locators")
    history = await reopened.get_discovery_history(run_id=result.id)
    observed = await project.inspect_retained_data(source_revision=source)
    replies = tuple(
        item.reference for item in observed.items if item.category is dk.DataCategory.MODEL_RESPONSE
    )
    count = len(provider.requests)
    assert count == len(replies) == len(history.invocations[0].requests) > 0
    for target in replies:
        assert (await project.replay_response(payload=target)).output_json
    plan = await project.plan_data_removal(targets=replies)
    assert (await project.remove_data(plan=plan, idempotency_key="remove")).verified
    after = await model.get_discovery_history(run_id=result.id)
    assert len(provider.requests) == count
    for view, expected in (
        (history, dk.ReplayAvailability(request="omitted", response="available")),
        (after, dk.ReplayAvailability(request="omitted", response="removed")),
    ):
        for request in view.invocations[0].requests:
            (attempt,) = request.attempts
            assert attempt.replay == expected
            assert not attempt.replay.available
