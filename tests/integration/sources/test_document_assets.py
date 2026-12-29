"""Observe attempted egress and resolver entries on both sides of the worker boundary."""

from __future__ import annotations

import asyncio
import os
import socket
import sys
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from multiprocessing.process import BaseProcess
from pathlib import Path
from threading import get_ident
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from development.public_api import document_ledger as ledger

if TYPE_CHECKING:
    from collections.abc import Iterator


pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_ASSET = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
_CACHE_KEY = "fb374d419588a4632f3f557e76b4b70aebbca790"


@dataclass(kw_only=True)
class _Instrumented:
    selected: dk.DoclingParser
    journal: Path
    asset: Path
    owner: int
    loop_thread: int
    installed: bool = False

    def _record(self, *, event: str) -> None:
        with self.journal.open("a", encoding="utf-8") as log:
            _ = log.write(event + "\n")

    def _audit(self, event: str, args: tuple[object, ...]) -> None:
        if event == "open" and args[0] == str(self.asset):
            self._record(event="worker-asset")
        if event in {
            "socket.connect",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.sendto",
        }:
            self._record(event="network")
            raise OSError("No network permitted")

    @property
    def parser_id(self) -> str:
        if os.getpid() != self.owner and not self.installed:
            sys.addaudithook(self._audit)
            self.installed = True
        return self.selected.parser_id

    @property
    def parser_version(self) -> str:
        if os.getpid() == self.owner and get_ident() == self.loop_thread:
            self._record(event="blocked-loop")
        self._record(event="host-resolver" if os.getpid() == self.owner else "worker-resolver")
        return self.selected.parser_version

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.ParsedTable | dk.CoverageUnit]:
        self._record(event="parser")
        yield from self.selected.parse(content=content, descriptor=descriptor, limits=limits)


async def _observe_identity_checks(
    *, journal: Path, project: dk.Project, source: dk.Document, first: dk.IngestedSource
) -> list[str]:
    log = (await asyncio.to_thread(journal.read_text)).splitlines()
    assert {"parser", "host-resolver", "worker-resolver", "worker-asset"} <= set(log)
    assert log.count("parser") == 1
    assert "network" not in log
    replayed = await project.ingest_document(document=source, idempotency_key="initial")
    assert replayed == first
    after_replay = (await asyncio.to_thread(journal.read_text)).splitlines()
    assert after_replay[len(log) :] == ["host-resolver"]
    _ = await project.get_evidence(evidence=first.evidence[0])
    log = (await asyncio.to_thread(journal.read_text)).splitlines()
    assert "host-resolver" in log[len(after_replay) :]
    assert "blocked-loop" not in log
    return log


def _hybrid_parser(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lookup: str
) -> tuple[dk.DoclingParser, Path, bytes]:
    cache = Path(
        os.environ.get("TIKTOKEN_CACHE_DIR", Path(tempfile.gettempdir()) / "data-gym-cache")
    )
    original = (cache / _CACHE_KEY).read_bytes()
    assert sha256(original).hexdigest() == _ASSET
    approved = tmp_path / ("data-gym-cache" if lookup == "default" else "approved")
    approved.mkdir()
    if lookup == "pinned":
        asset = approved / "o200k_base.tiktoken"
        selected = dk.DoclingParser.for_discovery(tokenizer_path=asset, asset_root=approved)
    else:
        asset = approved / _CACHE_KEY
        if lookup == "configured":
            monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(approved))
        else:
            monkeypatch.delenv("TIKTOKEN_CACHE_DIR", raising=False)
            monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        selected = dk.DoclingParser.for_discovery()
    return selected, asset, original


@pytest.mark.parametrize("lookup", ["pinned", "configured", "default"])
async def test_hybrid_restores_pinned_local_asset_without_fetch_or_substitution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lookup: str
) -> None:
    selected, asset, original = _hybrid_parser(
        tmp_path=tmp_path, monkeypatch=monkeypatch, lookup=lookup
    )
    _ = asset.write_bytes(original)
    _ = (tmp_path / "orders.md").write_bytes(ledger.MARKDOWN)
    journal = tmp_path / "entries"
    probed = _Instrumented(
        selected=selected, journal=journal, asset=asset, owner=os.getpid(), loop_thread=get_ident()
    )
    host_calls: list[str] = []

    def deny(*_args: object, **_kwargs: object) -> None:
        host_calls.append("network")
        raise OSError("No network permitted")

    for name in ("getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, deny)
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, deny)
    with pytest.raises(OSError, match="permitted"):
        _ = socket.getaddrinfo("observer.invalid", 0)
    assert host_calls.pop() == "network"
    client = dk.Client(
        config=dk.ClientConfiguration(base_dir=tmp_path),
        integrations=dk.ClientIntegrations(format_parsers={"document": probed}),
    )
    project = await client.create_project(name="orders")
    source = dk.Document(kind=dk.DocumentFormat.MD, path="orders.md")
    if lookup == "default":
        with monkeypatch.context() as disabled:
            disabled.setenv("TIKTOKEN_CACHE_DIR", "")
            with pytest.raises(dk.MissingCapabilityError, match="o200k_base"):
                _ = await project.ingest_document(document=source, idempotency_key="initial")
        assert not (await project.list_sources()).items
    first = await project.ingest_document(document=source, idempotency_key="initial")
    assert first.intake is not None
    assert "/hybrid-v1/o200k_base/" in first.intake.processing.parser_version
    log = await _observe_identity_checks(
        journal=journal, project=project, source=source, first=first
    )
    asset.unlink()
    inspected = await project.get_source(source_id=first.source_id)
    key = "recover"
    for missing in (True, False):
        if not missing:
            _ = asset.write_bytes(b"unapproved")
        with pytest.raises(dk.MissingCapabilityError, match="o200k_base"):
            _ = await project.ingest_document_revision(
                source=inspected, document=source, idempotency_key=key
            )
        current = journal.read_text().splitlines()
        assert current[len(log) :] == ["host-resolver"]
        assert not host_calls
        assert await project.get_source(source_id=first.source_id) == inspected
        log = current
    _ = asset.write_bytes(original)
    restored = await project.ingest_document_revision(
        source=inspected, document=source, idempotency_key=key
    )
    assert restored.evidence == first.evidence
    current = journal.read_text().splitlines()
    assert current.count("parser") == log.count("parser") + 1
    assert "blocked-loop" not in current
    assert "network" not in current
    assert not host_calls


async def test_worker_rechecks_vocabulary_after_host_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected, asset, original = _hybrid_parser(
        tmp_path=tmp_path, monkeypatch=monkeypatch, lookup="pinned"
    )
    _ = asset.write_bytes(original)
    _ = (tmp_path / "orders.md").write_bytes(ledger.MARKDOWN)
    journal = tmp_path / "entries"
    probed = _Instrumented(
        selected=selected, journal=journal, asset=asset, owner=os.getpid(), loop_thread=get_ident()
    )
    project = await dk.Client(
        config=dk.ClientConfiguration(base_dir=tmp_path),
        integrations=dk.ClientIntegrations(format_parsers={"document": probed}),
    ).create_project(name="orders")
    source = dk.Document(kind=dk.DocumentFormat.MD, path="orders.md")
    start = BaseProcess.start

    def change_asset(process: BaseProcess) -> None:
        _ = asset.write_bytes(b"changed after preflight")
        start(process)

    with monkeypatch.context() as patch:
        patch.setattr(BaseProcess, "start", change_asset)
        with pytest.raises(dk.MissingCapabilityError, match="o200k_base") as failure:
            _ = await project.ingest_document(document=source, idempotency_key="missing")
    assert str(tmp_path) not in str(failure.value)
    events = journal.read_text().splitlines()
    assert {"host-resolver", "worker-resolver", "worker-asset"} <= set(events)
    assert "parser" not in events
    assert "network" not in events
    assert not (await project.list_sources()).items

    _ = asset.write_bytes(original)
    assert (await project.ingest_document(document=source, idempotency_key="missing")).evidence
