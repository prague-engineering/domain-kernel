"""Observe a local document, managed delivery, storage and removal through the public SDK."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel.configuration import DoclingParser, Parsers

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_ORIGINAL = b"upstream-freight-118"
_EXCERPT = b"freight-evidence-215"
_KEY = "credential-must-never-be-stored-482"
_MEANING = b"definition-343"
_REQUEST = b"verified_source_material"
# Unique JSON whitespace distinguishes the raw output from the approved definition.
_RAW = b'concepts\\"            :'
_OUTPUT = (
    '{"concepts"            :[{"name":"cooling","display_name":"Cooling",'
    '"meaning":"Keep freight cold. definition-343","citations":[1],"confidence":null}],'
    '"relationships":[]}'
)


class _Grant:
    def __init__(self, *, target: dk.InferenceDestination) -> None:
        self.target: dk.InferenceDestination = target
        self.approved: bool = False

    def allows(self, *, access: dk.DataAccess) -> bool:
        if access.action is dk.DataAction.TRANSMIT:
            return (
                self.approved
                and access.destination == self.target
                and access.content is not None
                and _EXCERPT in access.content
                and _ORIGINAL not in access.content
            )
        return True


class _Recipient:
    def __init__(self) -> None:
        self.calls: list[bytes] = []

    async def accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        headers = await reader.readuntil(b"\r\n\r\n")
        size = next(
            int(line.split(b":", 1)[1])
            for line in headers.splitlines()
            if line.lower().startswith(b"content-length:")
        )
        self.calls.append(await reader.readexactly(size))
        body = json.dumps(
            {
                "model": "depot",
                "choices": [{"finish_reason": "stop", "message": {"content": _OUTPUT}}],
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


def _inspect_files(*, workspace: Path, retaining: bool, log: str) -> None:
    journal = workspace / "private" / "journal.sqlite3"
    database = workspace / ".domain-kernel" / "state.sqlite3"
    with closing(sqlite3.connect(journal)) as connection:
        assert connection.execute(
            """SELECT digest IS NOT NULL, payload IS NOT NULL, request IS NOT NULL
            FROM responses JOIN captures USING (key)"""
        ).fetchall() == [(1, int(retaining), 0)]
    with closing(sqlite3.connect(database)) as connection:
        dump = "\n".join(connection.iterdump()).encode()
        assert _MEANING in dump or _MEANING.hex().upper().encode() in dump

    # Only the upstream reader has the original. No managed copy may have the key or prompt.
    files = {
        f: f.read_bytes()
        for f in workspace.rglob("*")
        if f.is_file() and f != workspace / "contract.html"
    }
    assert journal in files
    assert database in files
    for path, body in files.items():
        assert _KEY.encode() not in body
        assert _REQUEST not in body
        assert _ORIGINAL not in body
        assert _EXCERPT not in body
        assert (_RAW in body) == (retaining and path == journal)
        if path not in (journal, database) and not path.name.startswith("state.sqlite3-"):
            assert _MEANING not in body
    for marker in (_KEY.encode(), _ORIGINAL, _EXCERPT, _REQUEST, _RAW, _MEANING):
        assert marker not in log.encode()


def _observe_connections(*, monkeypatch: pytest.MonkeyPatch, port: int) -> list[object]:
    attempts: list[object] = []
    original_connect = socket.socket.connect

    def observe(connection: socket.socket, address: tuple[str, int]) -> None:
        attempts.append(address)
        assert address == ("127.0.0.1", port)
        original_connect(connection, address)

    monkeypatch.setattr(socket.socket, "connect", observe)
    return attempts


@pytest.mark.parametrize("retain", [False, True])
async def test_local_document_keeps_exactly_the_approved_copies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    *,
    retain: bool,
) -> None:
    caplog.set_level(logging.INFO)
    recipient = _Recipient()
    server = await asyncio.start_server(recipient.accept, host="127.0.0.1", port=0)
    async with server:
        _, port = TypeAdapter(tuple[str, int]).validate_python(
            server.sockets[0].getsockname(), strict=True
        )
        attempts = _observe_connections(monkeypatch=monkeypatch, port=port)
        target = dk.InferenceDestination(url=f"http://127.0.0.1:{port}/send", deployment="depot")
        grant = _Grant(target=target)
        transport = dk.ManagedInferenceGateway(destination=target, api_key=_KEY)
        config = dk.ClientConfiguration(
            base_dir=tmp_path,
            parsers=Parsers(documents=DoclingParser()),
            retention=dk.DataRetentionPolicy(model_responses=retain),
            model_gateway=dk.LocalReplayGateway(
                gateway=transport,
                path=tmp_path / "private" / "journal.sqlite3",
                profile="freight",
                retain_responses=retain,
            ),
            inference=dk.InferencePolicy(
                authorized_local_destinations=(target,),
                offline=True,
                allow_loopback_http=True,
            ),
        )
        client = dk.Client(
            config=config,
            actor="operator",
            integrations=dk.ClientIntegrations(data_authority=grant),
        )
        snapshot = client.inspect_configuration()
        assert snapshot.inference.permitted_destinations == (target,)
        assert "Docling" in snapshot.local_processing.required_assets
        assert _KEY not in repr(snapshot)
        assert not attempts
        project = await client.create_project(name="freight")
        model = await project.create_model(
            name="cold-chain", description="Cold storage obligations.", kind=dk.ModelKind.PROPOSED
        )
        source = tmp_path / "contract.html"
        _ = source.write_bytes(
            b"<html><!--"
            + _ORIGINAL
            + b"--><body><p>Keep freight cold. "
            + _EXCERPT
            + b"</p></body></html>"
        )
        captured = await project.ingest_source(
            name="contract", source=dk.Document(path=source.name, kind=dk.DocumentFormat.HTML)
        )
        with pytest.raises(dk.DispatchDeniedError) as refused:
            _ = await model.extract_proposals(
                source_revisions=[captured.revision], idempotency_key="work"
            )
        assert not attempts
        assert not recipient.calls
        grant.approved = True
        draft = await model.extract_proposals(
            source_revisions=[captured.revision], idempotency_key="work"
        )
        assert len(draft.proposals) == 1
        audit = await project.get_audit_history()
        summaries = (repr(snapshot), str(refused.value), repr(audit), repr(draft))
        for marker in (_KEY.encode(), _ORIGINAL, _EXCERPT, _REQUEST, _RAW):
            assert all(marker not in summary.encode() for summary in summaries)
        assert attempts == [("127.0.0.1", port)]
        (body,) = recipient.calls
        assert _EXCERPT in body
        assert _REQUEST in body
        assert _ORIGINAL not in body
        await asyncio.to_thread(
            _inspect_files, workspace=tmp_path, retaining=retain, log=caplog.text
        )
        if retain:
            data = await project.inspect_retained_data(source_revision=captured.revision)
            (target_copy,) = (
                i.reference for i in data.items if i.category is dk.DataCategory.MODEL_RESPONSE
            )
            assert (await project.replay_response(payload=target_copy)).output_json == _OUTPUT
            plan = await project.plan_data_removal(targets=(target_copy,))
            removed = await project.remove_data(plan=plan, idempotency_key="forget")
            assert removed.verified
            await asyncio.to_thread(
                _inspect_files, workspace=tmp_path, retaining=False, log=caplog.text
            )
            with pytest.raises(dk.ReplayUnavailableError):
                _ = await project.replay_response(payload=target_copy)
        assert len(recipient.calls) == 1
