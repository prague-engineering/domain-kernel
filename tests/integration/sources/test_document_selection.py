"""Observe folder I/O, committed guards and byte acquisition with an independent reader."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime, timedelta
from threading import Event, get_ident
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel.sources.application import batch, deadlines
from domain_kernel.sources.application.ports import SourceBuffer
from domain_kernel.sources.application.service import source_transaction
from domain_kernel.sources.domain import bounds
from domain_kernel.sources.infrastructure.filesystem_reader import FilesystemSourceReader
from domain_kernel.sources.infrastructure.mappers.filesystem_entry_mapper import (
    FilesystemEntryMapper,
)
from tests.support.document_parser import ObservedOfficeParser, TextParser, office_input
from tests.support.persistence.client import client_with_transactions
from tests.support.persistence.slow_operation_clock import SlowOperationClock

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path
    from typing import BinaryIO, Never

    from domain_kernel.shared.application.protocols.transaction import Transaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.sources.application.ports import SourceTransaction
    from tests.support.persistence.database_backend import DatabaseBackend


pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_TIMER = "source_selection.listing_timeout_seconds"
_ROOT = dk.ReaderLocation(reader="inputs", path="Reports")


def _durable(*, root: Path) -> tuple[int, int, int, int]:
    with closing(sqlite3.connect(database=root / ".domain-kernel/state.sqlite3")) as db:
        rows: list[tuple[int, int, int, int]] = db.execute(
            """SELECT
               (SELECT count(*) FROM dk_source_manifest),
               (SELECT count(*) FROM dk_source_manifest_entry),
               (SELECT count(*) FROM dk_audit
                  WHERE action='capture_source_manifest' AND actor='clerk'),
               (SELECT count(*) FROM dk_operation WHERE result_kind='source_manifest@1')"""
        ).fetchall()
        return rows[0]


class _Reader:
    def __init__(self, *, root: Path) -> None:
        self.root: Path = root
        self.local: dk.SourceReader = FilesystemSourceReader(root=root / "inputs")
        self.listed: list[str] = []
        self.page_sizes: list[tuple[int, int]] = []
        self.opened: list[tuple[str, dk.SourceEntry | None]] = []
        self.durable: list[tuple[int, int, int, int]] = []
        self.interrupt: bool = False
        self.stall: bool = False
        self.closed: bool = False
        self.unavailable: set[str] = set()
        self.io_failure: bool = False

    def _refuse(self, *, message: str) -> Never:
        if self.io_failure:
            raise PermissionError("fixture path detail")
        raise dk.SourceReadError(message=message)

    @property
    def provider_scope(self) -> str:
        return self.local.provider_scope

    @asynccontextmanager
    async def open(
        self,
        *,
        location: dk.ReaderLocation,
        limits: dk.ProcessingLimits,
        expected: dk.SourceRevision | None = None,
        expected_entry: dk.SourceEntry | None = None,
    ) -> AsyncGenerator[dk.AcquiredSource]:
        self.durable.append(_durable(root=self.root))
        self.opened.append((location.path, expected_entry))
        if location.path in self.unavailable:
            self._refuse(message="Restore the selected input.")
        async with self.local.open(
            location=location, limits=limits, expected=expected, expected_entry=expected_entry
        ) as acquired:
            yield acquired

    async def list_children(
        self,
        *,
        location: dk.ReaderLocation,
        limits: dk.SourceSelectionLimits,
        limit: int = 100,
        cursor: dk.PageCursor | None = None,
    ) -> dk.Page[dk.SourceEntry]:
        self.listed.append(location.path)
        self.page_sizes.append((limit, limits.max_listing_entries))
        if self.stall:
            try:
                _ = await asyncio.Event().wait()
            finally:
                self.closed = True
        if self.interrupt and cursor is not None:
            self._refuse(message="Listing interrupted.")
        return await self.local.list_children(
            location=location, limits=limits, limit=min(limit, 1), cursor=cursor
        )


def _client(*, reader: _Reader, limits: dk.SourceSelectionLimits | None = None) -> dk.Client:
    return dk.Client(
        actor="clerk",
        config=dk.ClientConfiguration(
            base_dir=reader.root,
            source_selection=limits or dk.SourceSelectionLimits(),
            processing=dk.InMemoryProcessing(parse_timeout_seconds=None),
        ),
        integrations=dk.ClientIntegrations(
            source_readers={"inputs": reader}, format_parsers={"document": TextParser()}
        ),
    )


async def _interrupted_listing(
    *, project: dk.Project, reader: _Reader, folder: dk.SourceFolder
) -> None:
    with pytest.raises(ValueError, match="exactly one"):
        _ = await project.ingest_documents(folder=folder, documents=[])
    with pytest.raises(ValueError, match="exactly one"):
        _ = await project.ingest_documents()
    assert not reader.opened
    assert not reader.listed
    reader.interrupt = True
    failed = await project.ingest_documents(folder=folder)
    assert failed.failures[0].stage is dk.IngestionStage.LISTING
    assert reader.listed == ["Reports", "Reports"]
    assert not reader.opened
    assert _durable(root=reader.root) == (0, 0, 0, 0)
    reader.interrupt = False


async def test_visible_manifest_before_first_read_and_frozen_child_retries(tmp_path: Path) -> None:
    reports = tmp_path / "inputs" / "Reports"
    (reports / "Skip").mkdir(parents=True)
    (reports / "Nested").mkdir()
    for path in ("a.md", "b.md", "c.MD", "Skip/ignored.md", "Nested/d.md", "Nested/e.md"):
        _ = (reports / path).write_text("Order")
    folder = dk.SourceFolder(
        location=_ROOT,
        recursive=True,
        include=("**/*.md",),
        exclude=("Skip/**", "**/e.md"),
        idempotency_key="selection",
    )
    reader = _Reader(root=tmp_path)
    client = _client(reader=reader)
    project = await client.create_project(name="orders")
    await _interrupted_listing(project=project, reader=reader, folder=folder)
    reader.unavailable.update(("Reports/a.md", "Reports/b.md"))
    first = await project.ingest_documents(folder=folder, max_concurrent_sources=1)
    assert "Reports/Skip" not in reader.listed
    paths = ["Reports/Nested/d.md", "Reports/a.md", "Reports/b.md"]
    assert [path for path, _ in reader.opened] == paths
    assert reader.durable == [(1, 3, 1, 1)] * len(paths)
    assert all(guard is not None for _, guard in reader.opened)
    one, two = first.failures
    assert isinstance(one.input, dk.SourceInput)
    assert isinstance(two.input, dk.SourceInput)
    assert one.input.idempotency_key
    assert two.input.idempotency_key
    reader.unavailable.clear()
    reader.listed.clear()
    guard = reader.opened[1]
    reader.opened.clear()
    reopened = await client.get_project(name="orders")
    subset = await reopened.ingest_documents(documents=[one.input])
    assert not subset.failures
    assert reader.opened == [guard]
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await reopened.ingest_document(
            document=two.input.source, idempotency_key=one.input.idempotency_key
        )
    foreign = await client.create_project(name="foreign")
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await foreign.ingest_document(
            document=two.input.source, idempotency_key=two.input.idempotency_key
        )
    with pytest.raises(dk.IdempotencyConflictError):
        _ = await reopened.ingest_source(
            source=two.input.source, idempotency_key=two.input.idempotency_key
        )
    assert reader.opened == [guard]
    _ = (reports / "b.md").write_text("Changed order")
    _ = (reports / "new.md").write_text("Added")
    retry = await reopened.ingest_documents(folder=folder)
    assert not reader.listed
    assert len(retry.items) == len(paths)
    assert retry.items[0] == first.items[0]
    assert retry.failures[0].code == "source_revision_mismatch"
    assert _durable(root=tmp_path) == (1, 3, 1, 1)
    fresh = await reopened.ingest_documents(
        folder=folder.model_copy(
            update={"idempotency_key": "another-selection", "name_prefix": "new"}
        )
    )
    assert reader.listed
    assert not fresh.failures, [(item.code, item.message) for item in fresh.failures]
    assert len(fresh.items) == len(paths) + 1
    assert _durable(root=tmp_path) == (2, 7, 2, 2)


@pytest.mark.parametrize("dimension", ["max_files", "max_listing_entries", "max_listing_depth"])
@pytest.mark.parametrize("value", [1, 2, 3])
async def test_independent_selection_bounds(tmp_path: Path, dimension: str, value: int) -> None:
    reports = tmp_path / "inputs" / "Reports"
    reports.mkdir(parents=True)
    reader = _Reader(root=tmp_path)
    if dimension == "max_listing_depth":
        target = reports
        for _ in range(value):
            target /= "layer"
            target.mkdir()
        _ = (target / "a.md").write_text("Order")
    else:
        _ = (reports / "a.md").write_text("Order")
        for index in range(value - 1):
            suffix = "txt" if dimension == "max_listing_entries" else "md"
            _ = (reports / f"b-{index}.{suffix}").write_text("Order")
    maximum = 2
    limits = dk.SourceSelectionLimits.model_validate({dimension: maximum})
    project = await _client(reader=reader, limits=limits).create_project(name="orders")
    result = await project.ingest_documents(
        folder=dk.SourceFolder(
            location=_ROOT, recursive=True, include=["**/*.md"], exclude=["**/*.txt"]
        )
    )
    if value > maximum:
        (failure,) = result.failures
        assert failure.limit is not None
        assert failure.limit.path == f"source_selection.{dimension}"
        assert failure.limit.effective == maximum
        assert failure.observed == value
        assert failure.limit.explanation in failure.message
        assert "parse_timeout_seconds" not in failure.message
        assert not reader.opened
        assert _durable(root=tmp_path) == (0, 0, 0, 0)
    else:
        assert not result.failures, [
            (item.stage, item.code, item.message) for item in result.failures
        ]
        assert len(result.successes) == (value if dimension == "max_files" else 1)


@pytest.mark.parametrize("elapsed", [59_999, 60_000, 60_001])
async def test_listing_clock_survives_disabled_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, elapsed: int
) -> None:
    reports = tmp_path / "inputs" / "Reports"
    reports.mkdir(parents=True)
    _ = (reports / "a.md").write_text("Order")
    reader = _Reader(root=tmp_path)
    project = await _client(reader=reader).create_project(name="orders")
    ticks = iter((0, elapsed * 1_000_000))
    monkeypatch.setattr(deadlines, "monotonic_ns", lambda: next(ticks))
    result = await project.ingest_documents(folder=dk.SourceFolder(location=_ROOT))
    if elapsed > 60 * 1000:
        (failure,) = result.failures
        assert failure.limit == dk.inspect_limits(operation=project.ingest_documents)[_TIMER]
        assert _TIMER in failure.message
        assert "parse_timeout_seconds" not in failure.message
        assert not reader.opened
    else:
        assert result.successes
        assert not result.failures


async def test_stalled_listing_is_cancelled_with_no_document_timer(tmp_path: Path) -> None:
    reader = _Reader(root=tmp_path)
    reader.stall = True
    project = await _client(
        reader=reader, limits=dk.SourceSelectionLimits(listing_timeout_seconds=1)
    ).create_project(name="orders")
    async with asyncio.timeout(5):
        result = await project.ingest_documents(folder=dk.SourceFolder(location=_ROOT))
    assert reader.closed
    assert _TIMER in result.failures[0].message
    assert not reader.opened


async def _interrupt_listing(
    *,
    order: str,
    task: asyncio.Task[dk.BatchIngestionResult],
    pending: asyncio.Future[dk.Page[dk.SourceEntry]],
    fault: KeyError,
    witnessed: asyncio.Event,
) -> None:
    if order in {"cancel-first", "cleanup"}:
        assert task.cancel()
    if order == "typed":
        pending.set_exception(dk.SourceReadError(message="Retry listing."))
    elif order != "cleanup":
        pending.set_exception(fault)
    if order in {"witnessed", "cleanup"}:
        _ = await witnessed.wait()
    if order != "cancel-first":
        assert task.cancel()


async def _verify_listing_retry(*, reader: _Reader, folder: dk.SourceFolder, legacy: bool) -> None:
    assert not reader.opened
    assert _durable(root=reader.root) == (0, 0, 0, 0)
    reopened = await _client(reader=reader).get_project(name="orders")
    retry = (
        await reopened.ingest_sources(sources=[folder])
        if legacy
        else await reopened.ingest_documents(folder=folder)
    )
    assert sorted(path for path, _ in reader.opened) == ["Reports/a.md", "Reports/b.md"]
    assert not retry.failures
    assert _durable(root=reader.root) == (1, 2, 1, 1)


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("order", ["cancel-first", "fault-first", "witnessed", "cleanup", "typed"])
async def test_listing_cancellation_preserves_reader_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: str, *, legacy: bool
) -> None:
    reports = tmp_path / "inputs" / "Reports"
    reports.mkdir(parents=True)
    for name in ("a.md", "b.md"):
        _ = (reports / name).write_text("Order")
    reader = _Reader(root=tmp_path)
    project = await _client(reader=reader).create_project(name="orders")
    folder = dk.SourceFolder(location=_ROOT, idempotency_key="frozen")
    entered = asyncio.Event()
    witnessed = asyncio.Event()
    release = asyncio.Event()
    pending: asyncio.Future[dk.Page[dk.SourceEntry]] = asyncio.get_running_loop().create_future()
    fault = KeyError("independent listing failure")
    original = reader.list_children

    async def hold(
        *,
        location: dk.ReaderLocation,
        limits: dk.SourceSelectionLimits,
        cursor: dk.PageCursor | None,
    ) -> dk.Page[dk.SourceEntry]:
        if cursor is None:
            return await original(location=location, limits=limits)
        entered.set()
        try:
            return await pending
        except KeyError:
            witnessed.set()
            raise
        except asyncio.CancelledError:
            if order != "cleanup":
                raise
            witnessed.set()
            _ = await release.wait()
            raise fault from None

    with monkeypatch.context() as patch:
        patch.setattr(reader, "list_children", hold)
        task = asyncio.create_task(
            project.ingest_sources(sources=[folder])
            if legacy
            else project.ingest_documents(folder=folder)
        )
        try:
            async with asyncio.timeout(10):
                _ = await entered.wait()
                await _interrupt_listing(
                    order=order, task=task, pending=pending, fault=fault, witnessed=witnessed
                )
                release.set()
                if order == "typed":
                    with pytest.raises(asyncio.CancelledError):
                        _ = await task
                else:
                    with pytest.raises(KeyError) as raised:
                        _ = await task
                    assert raised.value is fault
        finally:
            release.set()
            _ = task.cancel()
            _ = await asyncio.gather(task, return_exceptions=True)
    await _verify_listing_retry(reader=reader, folder=folder, legacy=legacy)


async def test_blocking_listing_failure_survives_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = _Reader(root=tmp_path)
    project = await _client(reader=reader).create_project(name="orders")
    entered = Event()
    fault = KeyError("listing thread failed")

    def hold(_reader: FilesystemSourceReader, *, cancelled: Event, **_kwargs: object) -> Never:
        entered.set()
        assert cancelled.wait(timeout=10)
        raise fault

    monkeypatch.setattr(FilesystemSourceReader, "_list", hold)
    task = asyncio.create_task(project.ingest_documents(folder=dk.SourceFolder(location=_ROOT)))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        assert task.cancel()
        with pytest.raises(KeyError) as raised:
            _ = await task
        assert raised.value is fault
    finally:
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)
    assert _durable(root=tmp_path) == (0, 0, 0, 0)


async def test_listing_failure_survives_cancellation_during_session_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = _Reader(root=tmp_path)
    project = await _client(reader=reader).create_project(name="orders")
    folder = dk.SourceFolder(location=_ROOT, idempotency_key="closing")
    closing_session = asyncio.Event()
    release = asyncio.Event()
    fault = KeyError("listing failed")

    async def fail(**_kwargs: object) -> Never:
        raise fault

    @asynccontextmanager
    async def delayed_close(
        *, resources: UnitOfWorkFactory[Transaction]
    ) -> AsyncGenerator[SourceTransaction]:
        async with source_transaction(resources=resources) as transaction:
            try:
                yield transaction
            except KeyError:
                closing_session.set()
                _ = await release.wait()
                raise

    monkeypatch.setattr(reader, "list_children", fail)
    monkeypatch.setattr(batch, "source_transaction", delayed_close)
    task = asyncio.create_task(project.ingest_documents(folder=folder))
    try:
        async with asyncio.timeout(10):
            _ = await closing_session.wait()
            assert task.cancel()
            release.set()
            with pytest.raises(KeyError) as raised:
                _ = await task
            assert raised.value is fault
    finally:
        release.set()
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)
    assert _durable(root=tmp_path) == (0, 0, 0, 0)


def _source_rows(*, root: Path) -> tuple[str, ...]:
    """Compare every stored capture, operation pin and audit field byte for byte."""
    with closing(sqlite3.connect(database=root / ".domain-kernel/state.sqlite3")) as db:
        return tuple(
            statement
            for statement in db.iterdump()
            if statement.startswith(
                (
                    'INSERT INTO "dk_source',
                    'INSERT INTO "dk_operation',
                    'INSERT INTO "dk_audit',
                    'INSERT INTO "dk_evidence',
                )
            )
        )


@pytest.mark.parametrize("kind", ["md", "docx", "xlsx"])
@pytest.mark.parametrize(("version", "seconds"), [("2", 300), ("1", 600), ("1", 300)])
async def test_key_replay_checks_all_pins_in_a_fresh_client_without_reading(
    tmp_path: Path, kind: str, version: str, seconds: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "inputs"
    root.mkdir()
    document: dk.FileDescriptor
    if kind == "md":
        _ = (root / "orders.md").write_text("Order total €420")
        document = dk.Document(path="orders.md", kind=dk.DocumentFormat.MD)
    else:
        document = office_input(inputs=root, excel=kind == "xlsx")
    path = document.resolved_location().path
    default_timeout = 300
    journal = tmp_path / "parser-entries"
    reader = _Reader(root=tmp_path)
    original_section_limit = bounds.SECTION_CHARACTERS
    changed_ceiling = version == "1" and seconds == default_timeout

    def fresh(*, changed: bool) -> dk.Client:
        # Emulate an SDK revision that changes only the reported format constraint.
        monkeypatch.setattr(
            bounds,
            "SECTION_CHARACTERS",
            original_section_limit - 1 if changed and changed_ceiling else original_section_limit,
        )
        parser: TextParser | ObservedOfficeParser
        active_version = version if changed else "1"
        if kind == "md":
            parser = TextParser()
            parser.parser_version = active_version
            parser.counter = journal
        else:
            parser = ObservedOfficeParser(counter=journal, parser_version=active_version)
        return dk.Client(
            actor="clerk",
            config=dk.ClientConfiguration(
                base_dir=tmp_path,
                processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds)
                if changed and seconds != default_timeout
                else dk.InMemoryProcessing(),
            ),
            integrations=dk.ClientIntegrations(
                source_readers={"inputs": reader}, format_parsers={document.format: parser}
            ),
        )

    created = await fresh(changed=False).create_project(name="orders")
    first = await created.ingest_document(document=document, idempotency_key="frozen")
    assert first.intake is not None
    assert first.intake.processing.parser_version == "1"
    before = _source_rows(root=tmp_path)
    assert before
    for changed in (True, False):
        project = await fresh(changed=changed).get_project(name="orders")
        if changed:
            with pytest.raises(dk.IdempotencyConflictError, match="reacquire"):
                _ = await project.ingest_document(document=document, idempotency_key="frozen")
        else:
            assert (
                await project.ingest_document(document=document, idempotency_key="frozen") == first
            )
        assert _source_rows(root=tmp_path) == before
        assert reader.opened == [(path, None)]
        assert journal.read_text().splitlines() == ["1"]
    project = await fresh(changed=True).get_project(name="orders")
    new = await project.ingest_document_revision(
        source=await project.get_source(source_id=first.source_id),
        document=document,
        idempotency_key="explicit",
    )
    assert new.intake is not None
    assert new.intake.processing.parser_version == version
    assert new.intake.limits["processing.parse_timeout_seconds"].effective == seconds
    assert journal.read_text().splitlines() == ["1", version]
    assert reader.opened == [(path, None)] * 2


async def test_single_and_folder_links_are_refused_with_no_target_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inbox = tmp_path / "inputs" / "Reports"
    directory = inbox / "Nested"
    directory.mkdir(parents=True)
    file = directory / "direct.md"
    _ = file.write_text("Order")
    outside = tmp_path / "outside.md"
    _ = outside.write_text("Other")
    (inbox / "local.md").symlink_to(file)
    (inbox / "foreign.md").symlink_to(outside)
    (inbox / "link").symlink_to(directory, target_is_directory=True)
    reader = _Reader(root=tmp_path)
    project = await _client(reader=reader).create_project(name="orders")
    targets = {file.stat().st_ino, outside.stat().st_ino}
    reads: list[int] = []
    opened = os.fstat

    def observe(fd: int, /) -> os.stat_result:
        metadata = opened(fd)
        if metadata.st_ino in targets:
            reads.append(metadata.st_ino)
        return metadata

    monkeypatch.setattr(os, "fstat", observe)
    for name in ("local.md", "foreign.md", "link/direct.md"):
        with pytest.raises(dk.SourceReadError, match="links"):
            _ = await project.ingest_document(
                document=dk.Document(path="Reports/" + name, kind=dk.DocumentFormat.MD)
            )
    assert not reads
    folder = await project.ingest_documents(folder=dk.SourceFolder(location=_ROOT))
    assert not folder.successes
    assert [failure.code for failure in folder.failures] == ["source_link"] * 3
    assert not reads
    assert "Reports/Nested" not in reader.listed
    direct = await project.ingest_document(
        document=dk.Document(path="Reports/Nested/direct.md", kind=dk.DocumentFormat.MD)
    )
    assert direct.evidence
    assert set(reads) == {file.stat().st_ino}


async def test_reader_root_cannot_hide_a_link_in_an_ancestor(tmp_path: Path) -> None:
    reports = tmp_path / "approved" / "inputs" / "Reports"
    reports.mkdir(parents=True)
    _ = (reports / "one.md").write_text("Order")
    (tmp_path / "alias").symlink_to(tmp_path / "approved", target_is_directory=True)
    client = dk.Client(
        actor="clerk",
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="alias/inputs")],
        ),
        integrations=dk.ClientIntegrations(format_parsers={"document": TextParser()}),
    )
    project = await client.create_project(name="orders")
    with pytest.raises(dk.SourceReadError, match="links"):
        _ = await project.ingest_document(
            document=dk.Document(path="Reports/one.md", kind=dk.DocumentFormat.MD)
        )
    folder = await project.ingest_documents(folder=dk.SourceFolder(location=_ROOT))
    (failure,) = folder.failures
    assert "links" in failure.message
    assert _durable(root=tmp_path) == (0, 0, 0, 0)


async def test_listing_passes_remaining_budget_and_rejects_mixed_selectors_before_io(
    tmp_path: Path,
) -> None:
    reports = tmp_path / "inputs" / "Reports"
    nested = reports / "Nested"
    nested.mkdir(parents=True)
    _ = (reports / "excluded.txt").write_text("Ignore")
    _ = (nested / "one.md").write_text("Order")
    reader = _Reader(root=tmp_path)
    project = await _client(
        reader=reader, limits=dk.SourceSelectionLimits(max_listing_entries=3)
    ).create_project(name="orders")
    folder = dk.SourceFolder(location=_ROOT, recursive=True, exclude=["**/*.txt"])
    one = dk.Document(path="Reports/Nested/one.md", kind=dk.DocumentFormat.MD)
    with pytest.raises(ValueError, match="exactly one"):
        _ = await project.ingest_documents()
    with pytest.raises(ValueError, match="exactly one"):
        _ = await project.ingest_documents(documents=[one], folder=folder)
    with pytest.raises(dk.SourceAlreadyExistsError):
        _ = await project.ingest_documents(documents=[one, one])
    assert not reader.opened
    assert not reader.listed
    result = await project.ingest_documents(folder=folder)
    assert not result.failures
    assert reader.page_sizes == [(3, 3), (2, 3), (1, 1)]
    assert [path for path, _ in reader.opened] == ["Reports/Nested/one.md"]
    _ = (nested / "excluded.txt").write_text("Ignore")
    after = await project.ingest_documents(folder=folder)
    (over,) = after.failures
    assert over.limit is not None
    assert over.limit.path == "source_selection.max_listing_entries"
    assert over.observed == 4  # noqa: PLR2004 - Two directory entries at each level.
    assert len(reader.opened) == 1


@pytest.mark.parametrize("expire", [False, True])
async def test_release_folder_slot_only_after_filesystem_listing_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, expire: bool
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    client = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            source_selection=dk.SourceSelectionLimits(listing_timeout_seconds=1),
            processing=dk.InMemoryProcessing(max_concurrent_sources=1, parse_timeout_seconds=None),
        ),
        integrations=dk.ClientIntegrations(format_parsers={"document": TextParser()}),
    )
    project = await client.create_project(name="orders")
    folder = dk.SourceFolder(location=dk.ReaderLocation(reader="inputs", path="."))
    entered = Event()
    release = Event()
    exited = Event()
    overlap = Event()
    original = FilesystemEntryMapper.identity

    def held(*, metadata: os.stat_result) -> str:
        if not entered.is_set():
            entered.set()
            try:
                assert release.wait(timeout=15)
                return original(metadata=metadata)
            finally:
                exited.set()
        if not exited.is_set():
            overlap.set()
        return original(metadata=metadata)

    monkeypatch.setattr(FilesystemEntryMapper, "identity", staticmethod(held))
    task = asyncio.create_task(project.ingest_documents(folder=folder))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        if expire:
            await asyncio.sleep(1.1)
        else:
            _ = task.cancel()
            await asyncio.sleep(0)
            _ = task.cancel()
        retry = asyncio.create_task(project.ingest_documents(folder=folder))
        await asyncio.sleep(0.25)
        departed = task.done()
    finally:
        release.set()
    if expire:
        result = await task
        assert result.failures[0].limit is not None
        assert result.failures[0].limit.path == "source_selection.listing_timeout_seconds"
    else:
        with pytest.raises(asyncio.CancelledError):
            _ = await task
    assert not (await retry).failures
    assert not departed
    assert exited.is_set()
    assert not overlap.is_set()


async def test_acquired_stream_consumption_keeps_the_host_loop_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "order.md").write_bytes(b"Order")
    project = await _client(reader=_Reader(root=tmp_path)).create_project(name="orders")
    loop_thread = get_ident()
    reading_threads: list[int] = []
    read = SourceBuffer.read

    def observe(stream: SourceBuffer, *, size: int = -1) -> bytes:
        reading_threads.append(get_ident())
        return read(stream, size=size)

    monkeypatch.setattr(SourceBuffer, "read", observe)
    document = dk.Document(kind=dk.DocumentFormat.MD, path="order.md")
    captured = await project.ingest_document(document=document)
    (citation,) = captured.evidence
    assert (await project.get_evidence(evidence=citation)).excerpt == "Order"
    _ = await project.copy_source_original(
        revision=captured.revision, destination=dk.CopyTo(store="artifacts")
    )
    assert len(reading_threads) == len(("acquire", "reopen", "copy"))
    assert loop_thread not in reading_threads


def _delay_read(*, patch: pytest.MonkeyPatch, stage: str) -> tuple[Event, Event, Event]:
    entered = Event()
    release = Event()
    exited = Event()
    read = SourceBuffer.read

    def hold_buffer(stream: SourceBuffer, *, size: int = -1) -> bytes:
        entered.set()
        try:
            assert release.wait(timeout=15)
            return read(stream, size=size)
        finally:
            exited.set()

    def hold(*, source: BinaryIO, max_bytes: int) -> tuple[bytes, os.stat_result]:
        before = os.fstat(source.fileno())
        entered.set()
        try:
            assert release.wait(timeout=15)
            return source.read(min(before.st_size, max_bytes)), before
        finally:
            exited.set()

    if stage == "file":
        patch.setattr(
            "domain_kernel.sources.infrastructure.filesystem_reader.read_original_file", hold
        )
    else:
        patch.setattr(SourceBuffer, "read", hold_buffer)
    return entered, release, exited


@pytest.mark.parametrize("stage", ["file", "buffer"])
async def test_cancelled_file_read_closes_descriptor_before_releasing_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    raw = b"Order"
    _ = (inputs / "order.md").write_bytes(raw)
    reader = _Reader(root=tmp_path)
    config = dk.ClientConfiguration(
        base_dir=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=1)
    )
    client = dk.Client(
        config=config,
        integrations=dk.ClientIntegrations(
            source_readers={"inputs": reader}, format_parsers={"document": TextParser()}
        ),
    )
    project = await client.create_project(name="orders")
    document = dk.Document(kind=dk.DocumentFormat.MD, path="order.md")
    with monkeypatch.context() as patch:
        entered, release, exited = _delay_read(patch=patch, stage=stage)
        original = asyncio.create_task(project.ingest_document(document=document))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            _ = original.cancel()
            await asyncio.sleep(0)
            _ = original.cancel()
            retry = asyncio.create_task(project.ingest_document(document=document))
            await asyncio.sleep(0.25)
            departed = original.done()
            outstanding = len(reader.opened)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            _ = await original
        assert exited.is_set()
        assert (await retry).evidence
    assert not departed
    assert outstanding == 1
    assert [s.name for s in (await project.list_sources()).items] == ["order"]


@pytest.mark.parametrize("prohibited", [False, True])
async def test_explicit_copy_denial_stays_with_its_item(
    tmp_path: Path, *, prohibited: bool
) -> None:
    class NoCopies:
        def allows(self, *, access: dk.DataAccess) -> bool:
            return not (
                access.action is dk.DataAction.RETAIN
                and access.category is dk.DataCategory.ORIGINAL
            )

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    _ = (inputs / "allowed.md").write_text("Order")
    reader = _Reader(root=tmp_path)
    retention = dk.DataRetentionPolicy.confidential() if prohibited else dk.DataRetentionPolicy()
    client = dk.Client(
        config=dk.ClientConfiguration(base_dir=tmp_path, retention=retention),
        integrations=dk.ClientIntegrations(
            source_readers={"inputs": reader},
            format_parsers={"document": TextParser()},
            data_authority=NoCopies(),
        ),
    )
    project = await client.create_project(name="orders")
    allowed = dk.Document(kind=dk.DocumentFormat.MD, path="allowed.md")
    restricted = dk.SourceInput(
        source=dk.Document(kind=dk.DocumentFormat.MD, path="absent.md"),
        retain_original=dk.CopyTo(store="artifacts"),
    )
    result = await project.ingest_documents(documents=[allowed, restricted])
    (success,) = result.successes
    (failure,) = result.failures
    assert result.items == (success, failure)
    assert failure.code == "retention_denied"
    assert reader.opened == [("allowed.md", None)]
    with pytest.raises(dk.RetentionDeniedError):
        _ = await project.ingest_documents(
            folder=dk.SourceFolder(location=_ROOT, retain_original=dk.CopyTo(store="artifacts"))
        )
    assert not reader.listed
    assert reader.opened == [("allowed.md", None)]
    reopened = await client.get_project(name="orders")
    assert [s.name for s in (await reopened.list_sources()).items] == ["allowed"]


@pytest.mark.parametrize(("duration", "allowed"), [(60, 60), (75, 90)])
async def test_bound_folder_renews_its_claim_while_listing(
    tmp_path: Path,
    database_backend: DatabaseBackend,
    monkeypatch: pytest.MonkeyPatch,
    duration: int,
    allowed: int,
) -> None:
    clock = SlowOperationClock()
    epoch = clock()

    def now() -> datetime:
        return epoch + timedelta(seconds=duration) if clock.finished else clock()

    def elapsed() -> int:
        return (now() - epoch) // timedelta(microseconds=1) * 1000

    monkeypatch.setattr(deadlines, "monotonic_ns", elapsed)
    clock.observe_renewals(monkeypatch=monkeypatch)
    monkeypatch.setattr(
        "domain_kernel.sources.application.service._SOURCE_HEARTBEAT_SECONDS", 0.005
    )
    reports = tmp_path / "inputs" / "Reports"
    reports.mkdir(parents=True)
    file = reports / "one.md"
    _ = file.write_bytes(b"An order")
    entered: list[str] = []

    original = FilesystemSourceReader.list_children

    async def hold(
        self: FilesystemSourceReader,
        *,
        location: dk.ReaderLocation,
        limits: dk.SourceSelectionLimits,
        limit: int | None = None,
        cursor: dk.PageCursor | None = None,
    ) -> dk.Page[dk.SourceEntry]:
        entered.append(location.path)
        await asyncio.to_thread(clock.wait_for_renewal)
        return await original(self, location=location, limits=limits, limit=limit, cursor=cursor)

    monkeypatch.setattr(FilesystemSourceReader, "list_children", hold)

    def open_client() -> dk.Client:
        return client_with_transactions(
            config=database_backend.config.model_copy(
                update={
                    "source_selection": dk.SourceSelectionLimits(listing_timeout_seconds=allowed)
                }
            ),
            transactions=database_backend.factory(clock=now),
            integrations=dk.ClientIntegrations(
                source_readers={"inputs": FilesystemSourceReader(root=tmp_path / "inputs")},
                format_parsers={"document": TextParser()},
            ),
        )

    project = await open_client().create_project(name="orders")
    folder = dk.SourceFolder(location=_ROOT, idempotency_key="frozen")
    result = await project.ingest_documents(folder=folder)
    assert clock.finished
    assert len(result.successes) == 1
    assert not result.failures
    file.unlink()
    reopened = await open_client().get_project(name="orders")
    assert await reopened.ingest_documents(folder=folder) == result
    assert entered == ["Reports"]


async def test_expired_listing_drains_after_takeover_and_replays_the_winner(
    tmp_path: Path, database_backend: DatabaseBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(tz=UTC)
    monkeypatch.setattr("domain_kernel.sources.application.service._SOURCE_HEARTBEAT_SECONDS", 0.05)
    root = tmp_path / "inputs"
    reports = root / "Reports"
    reports.mkdir(parents=True)
    file = reports / "winner.md"
    _ = file.write_bytes(b"An order")
    entered = asyncio.Event()
    drained = asyncio.Event()
    original = FilesystemSourceReader.list_children

    async def hold_first(
        self: FilesystemSourceReader,
        *,
        location: dk.ReaderLocation,
        limits: dk.SourceSelectionLimits,
        limit: int | None = None,
        cursor: dk.PageCursor | None = None,
    ) -> dk.Page[dk.SourceEntry]:
        if not entered.is_set():
            entered.set()
            try:
                _ = await asyncio.Event().wait()
            finally:
                drained.set()
        return await original(self, location=location, limits=limits, limit=limit, cursor=cursor)

    monkeypatch.setattr(FilesystemSourceReader, "list_children", hold_first)

    def client() -> dk.Client:
        return client_with_transactions(
            config=database_backend.config,
            transactions=database_backend.factory(clock=lambda: now),
            integrations=dk.ClientIntegrations(
                source_readers={"inputs": FilesystemSourceReader(root=root)},
                format_parsers={"document": TextParser()},
            ),
        )

    project = await client().create_project(name="orders")
    competitor = await client().get_project(name="orders")
    folder = dk.SourceFolder(location=_ROOT, idempotency_key="frozen")
    original_owner = asyncio.create_task(project.ingest_documents(folder=folder))
    try:
        _ = await asyncio.wait_for(entered.wait(), timeout=15)
        pending = await competitor.ingest_documents(folder=folder)
        (busy,) = pending.failures
        assert busy.code == "operation_in_progress"
        now += timedelta(minutes=2)
        result = await competitor.ingest_documents(folder=folder)
        _ = await asyncio.wait_for(drained.wait(), timeout=15)
        (lost,) = (await original_owner).failures
        assert lost.code == "stale_state"
    finally:
        _ = original_owner.cancel()
        _ = await asyncio.gather(original_owner, return_exceptions=True)
    assert len(result.successes) == 1
    assert not result.failures
    file.unlink()
    assert await project.ingest_documents(folder=folder) == result
    assert len((await project.list_sources()).items) == 1


@pytest.mark.parametrize("route", ["single", "explicit", "folder", "listing"])
async def test_local_reader_error_preserves_admitted_items_and_retry(
    tmp_path: Path, route: str
) -> None:
    reports = tmp_path / "inputs" / "Reports"
    reports.mkdir(parents=True)
    for name in ("a.md", "b.md"):
        _ = (reports / name).write_text("Order")
    folder = dk.SourceFolder(location=_ROOT, idempotency_key="reports")
    reader = _Reader(root=tmp_path)
    reader.io_failure = True
    reader.interrupt = route == "listing"
    if not reader.interrupt:
        reader.unavailable.add("Reports/a.md")
    client = _client(reader=reader)
    project = await client.create_project(name="orders")
    first = dk.Document(kind=dk.DocumentFormat.MD, path="Reports/a.md")
    if route == "single":
        with pytest.raises(dk.SourceReadError) as failure:
            _ = await project.ingest_document(document=first, idempotency_key="one")
        assert "fixture path detail" not in str(failure.value)
        assert not (await project.list_sources()).items
        reader.unavailable.clear()
        assert (await project.ingest_document(document=first, idempotency_key="one")).evidence
        return
    if route == "explicit":
        other = dk.Document(kind=dk.DocumentFormat.MD, path="Reports/b.md")
        batch = await project.ingest_documents(documents=[first, other], max_concurrent_sources=1)
    else:
        batch = await project.ingest_documents(folder=folder, max_concurrent_sources=1)
    (refusal,) = batch.failures
    assert refusal.code == "source_read"
    assert "fixture path detail" not in refusal.message
    resumed = await client.get_project(name="orders")
    if route == "listing":
        assert refusal.stage is dk.IngestionStage.LISTING
        assert not reader.opened
        assert _durable(root=tmp_path) == (0, 0, 0, 0)
        reader.interrupt = False
        recovered = await resumed.ingest_documents(folder=folder)
        assert [item.input.name for item in recovered.successes] == ["reports-a", "reports-b"]
    else:
        (success,) = batch.successes
        assert batch.items == (refusal, success)
        assert success.input.name == "reports-b"
        assert isinstance(refusal.input, dk.SourceInput)
        reader.unavailable.clear()
        reader.listed.clear()
        retry = await resumed.ingest_documents(documents=[refusal.input])
        assert [item.input.name for item in retry.successes] == ["reports-a"]
        assert not reader.listed


@pytest.mark.parametrize("route", ["explicit", "folder"])
@pytest.mark.parametrize("failure", ["unavailable", "blank"])
async def test_reader_scope_failure_allows_a_guarded_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str, failure: str
) -> None:
    reports = tmp_path / "inputs" / "Reports"
    reports.mkdir(parents=True)
    _ = (reports / "a.md").write_text("Order")
    folder = dk.SourceFolder(location=_ROOT, idempotency_key="folder")
    reader = _Reader(root=tmp_path)
    project = await _client(reader=reader).create_project(name="orders")
    file = dk.SourceInput(
        source=dk.Document(kind=dk.DocumentFormat.MD, path="Reports/a.md"), idempotency_key="item"
    )

    def scope(_reader: _Reader) -> str:
        if failure == "unavailable":
            raise PermissionError("fixture binding detail")
        return " "

    async def intake() -> dk.BatchIngestionResult:
        if route == "folder":
            return await project.ingest_documents(folder=folder)
        return await project.ingest_documents(documents=[file])

    with monkeypatch.context() as patch:
        patch.setattr(_Reader, "provider_scope", property(scope))
        (refused,) = (await intake()).failures
    assert refused.code == "source_read"
    assert "reader" in refused.message
    assert "fixture binding detail" not in refused.message
    assert not reader.opened
    assert not reader.listed
    assert _durable(root=tmp_path) == (0, 0, 0, 0)
    restored = await intake()
    assert len(restored.successes) == 1
    assert await intake() == restored
    assert len(reader.opened) == 1
