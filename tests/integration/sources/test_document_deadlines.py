"""Observe each monotonic deadline and the lifetime of an actual extension process."""

from __future__ import annotations

import asyncio
import logging
import multiprocessing
import os
import tempfile
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from multiprocessing.connection import wait
from multiprocessing.process import BaseProcess
from pathlib import Path
from threading import Event, get_ident
from typing import TYPE_CHECKING, Never, final

import pytest

import domain_kernel as dk
from domain_kernel.configuration import FilesystemReader, Retention
from domain_kernel.sources.application import deadlines, service
from domain_kernel.sources.infrastructure import parser_process
from domain_kernel.sources.infrastructure.filesystem_reader import FilesystemSourceReader
from tests.support.evidence_reader import OfflineResolver

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterator

    from domain_kernel.shared.application.protocols.transaction import Transaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.sources.application.ports import SourceTransaction


pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_document_dispatch"),
]
_DEFAULT = 300
_SIX_MINUTES = 360_000
_PRIVATE = "fixture-secret"
_SETTING = "processing.parse_timeout_seconds"


@final
class RecordingParser:
    """Report only worker identity, temporary directory and the submitted clock."""

    parser_id: str = "clock-control"
    parser_version: str = "1"

    def __init__(self, *, journal: Path, ceiling: int | None = None) -> None:
        """Capture a controlled recording destination and optional independent ceiling."""
        self.journal = journal
        self.parse_timeout_seconds = ceiling

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        """Cooperate only on ordinary inputs. Stall without yielding on the marked input."""
        assert isinstance(descriptor, dk.Document)
        raw = content.stream.read()
        root = Path(tempfile.gettempdir())
        _ = (root / "worker.tmp").write_bytes(b"disposable")
        with self.journal.open("a") as log:
            _ = log.write(f"{os.getpid()}|{limits.parse_timeout_seconds}|{root}\n")
        if raw == b"stall":
            time.sleep(3600)
        if raw == b"wait":
            while not (self.journal.parent / f"release-{os.getpid()}").exists():
                time.sleep(0.01)
        if raw == b"fail":
            raise ValueError(_PRIVATE)
        yield dk.ParsedText(text="Order", locator=dk.DocumentSpan(start=0, end=5))


def _client(
    *, root: Path, processing: dk.InMemoryProcessing, ceiling: int | None = None
) -> dk.Client:
    (root / "inputs").mkdir(exist_ok=True)
    return dk.Client(
        config=dk.ClientConfiguration(
            base_dir=root,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=processing,
            retention=Retention(extracted_text=True),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"document": RecordingParser(journal=root / "entries", ceiling=ceiling)}
        ),
    )


def _input(*, root: Path, data: bytes = b"go", name: str = "private.md") -> dk.Document:
    _ = (root / "inputs" / name).write_bytes(data)
    return dk.Document(path=name, kind=dk.DocumentFormat.MD)


def _clock(*, patch: pytest.MonkeyPatch, milliseconds: tuple[int, ...]) -> None:
    # Drive just the SDK's monotonic source. The event loop and worker remain real.
    ticks = iter(value * 1_000_000 for value in milliseconds)
    patch.setattr(deadlines, "monotonic_ns", lambda: next(ticks))


@pytest.mark.parametrize("seconds", [30, _DEFAULT, 600])
async def test_exact_document_deadline_including_normalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: int
) -> None:
    processing = (
        dk.InMemoryProcessing()
        if seconds == _DEFAULT
        else dk.InMemoryProcessing(parse_timeout_seconds=seconds)
    )
    project = await _client(root=tmp_path, processing=processing).create_project(name="orders")
    document = _input(root=tmp_path)
    elapsed = seconds * 1000
    _clock(
        patch=monkeypatch,
        milliseconds=(0, elapsed - 1, elapsed, 2 * elapsed, 2 * elapsed, 3 * elapsed + 1),
    )
    first = await project.ingest_document(document=document, name="before")
    exact = await project.ingest_document(document=document, name="at")
    assert exact.intake is not None
    limit = exact.intake.limits[_SETTING]
    assert limit.effective == seconds
    assert limit.origin is (
        dk.LimitOrigin.DEFAULT if seconds == _DEFAULT else dk.LimitOrigin.PYTHON
    )
    inspected = await project.get_source(source_id=first.source_id)
    with pytest.raises(dk.ResourceLimitError) as caught:
        _ = await project.ingest_document_revision(
            source=inspected, document=_input(root=tmp_path, data=b"late")
        )
    error = caught.value
    assert error.limit is not None
    assert error.limit.path == _SETTING
    assert error.observed == (elapsed + 1) / 1000
    assert error.limit.explanation in str(error)
    assert f"{seconds} seconds" in str(error)
    assert f"to {2 * seconds}" in str(error)
    assert "parse_timeout_seconds=None" in str(error)
    assert document.resolved_location().path not in str(error)
    assert (await project.get_source(name="before")) == inspected
    assert [row.split("|")[1] for row in (tmp_path / "entries").read_text().splitlines()] == [
        str(seconds)
    ] * 3


@pytest.mark.parametrize("seconds", [_DEFAULT, 600, None])
async def test_six_minutes_and_batch_timeout(
    tmp_path: Path, seconds: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds)
    ).create_project(name="orders")
    _clock(patch=monkeypatch, milliseconds=(0, _SIX_MINUTES))
    result = await project.ingest_documents(documents=[_input(root=tmp_path)])
    if seconds == _DEFAULT:
        (failure,) = result.failures
        assert failure.code == "resource_limit"
        assert failure.limit is not None
        assert failure.limit.explanation in failure.message
        assert "to 600" in failure.message
        assert "parse_timeout_seconds=None" in failure.message
        assert not (await project.list_sources()).items
    else:
        (success,) = result.successes
        info = success.ingested_source.intake
        assert info is not None
        assert info.limits[_SETTING].configured == seconds
        assert str(seconds) == (tmp_path / "entries").read_text().split("|")[1]


@pytest.mark.parametrize("seconds", [_DEFAULT, 600, None])
async def test_tied_and_tighter_external_ceiling_controls_the_remedy(
    tmp_path: Path, seconds: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _client(
        root=tmp_path,
        processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds),
        ceiling=_DEFAULT,
    ).create_project(name="orders")
    _clock(patch=monkeypatch, milliseconds=(0, 300_001))
    with pytest.raises(dk.ResourceLimitError) as caught:
        _ = await project.ingest_document(document=_input(root=tmp_path))
    error = caught.value
    assert error.limit is not None
    assert error.limit.effective == _DEFAULT
    assert "parser.parse_timeout_seconds" in error.limit.controlling
    assert (_SETTING in error.limit.controlling) == (seconds == _DEFAULT)
    assert "parser.parse_timeout_seconds" in str(error)
    assert "Reduce" in str(error)
    assert "to 600" not in str(error)
    assert ("leaves" in str(error)) == (seconds == _DEFAULT)


async def _entries(*, root: Path, count: int) -> list[tuple[int, Path]]:
    async with asyncio.timeout(30):
        while True:
            journal = root / "entries"
            if journal.exists():
                lines = journal.read_text().splitlines()
                if len(lines) >= count:
                    return [(int(row.split("|")[0]), Path(row.split("|")[2])) for row in lines]
            await asyncio.sleep(0.01)


def _reaped(*, pid: int, scratch: Path) -> None:
    assert not scratch.exists()
    if os.name == "posix":
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


@pytest.mark.skipif(os.name != "posix", reason="POSIX parser process groups")
@pytest.mark.parametrize("deny_cleanup", [False, True])
async def test_worker_group_lives_until_parent_collects_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, deny_cleanup: bool
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=1)
    ).create_project(name="orders")
    stop = os.killpg
    observed: list[int] = []

    def observe(group: int, number: int) -> None:
        # Delay the parent after receiving the reply. A worker that exits on send can
        # lose its group before the parent can terminate and reap it.
        (worker,) = (child for child in multiprocessing.active_children() if child.pid == group)
        assert not wait((worker.sentinel,), timeout=0.25)
        observed.append(group)
        if deny_cleanup:
            raise PermissionError(_PRIVATE)
        stop(group, number)

    with monkeypatch.context() as patch:
        patch.setattr(os, "killpg", observe)
        result = await project.ingest_documents(documents=[_input(root=tmp_path)])
    ((pid, scratch),) = await _entries(root=tmp_path, count=1)
    assert observed == [pid]
    _reaped(pid=pid, scratch=scratch)
    if deny_cleanup:
        (failure,) = result.failures
        assert failure.code == "missing_capability"
        assert "cleanup" in failure.message
        assert _PRIVATE not in failure.message
        assert not (await project.list_sources()).items
        assert (await project.ingest_document(document=_input(root=tmp_path))).intake is not None
    else:
        assert not result.failures
        assert len(result.successes) == 1


@pytest.mark.parametrize("checkpoint", [1, 2])
async def test_cancelling_parser_identity_waits_for_the_local_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkpoint: int
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=1)
    ).create_project(name="orders")
    file = _input(root=tmp_path)
    entered = Event()
    release = Event()
    loop_thread = get_ident()
    calls: list[int] = []

    def version(_parser: RecordingParser) -> str:
        calls.append(get_ident())
        if len(calls) == checkpoint:
            entered.set()
            if calls[-1] != loop_thread:
                assert release.wait(timeout=15)
        return "1"

    with monkeypatch.context() as patch:
        patch.setattr(RecordingParser, "parser_version", property(version))
        task = asyncio.create_task(project.ingest_document(document=file))
        other = asyncio.create_task(asyncio.Event().wait())
        try:
            assert await asyncio.to_thread(entered.wait, timeout=10)
            assert loop_thread not in calls
            _ = other.cancel()
            with pytest.raises(asyncio.CancelledError):
                _ = await other
            assert not task.done()
            _ = task.cancel()
            await asyncio.sleep(0)
            _ = task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
            _ = other.cancel()
            _ = await asyncio.gather(task, other, return_exceptions=True)
        assert task.cancelled()
    assert len(calls) == checkpoint
    assert not (tmp_path / "entries").exists()
    assert not (await project.list_sources()).items
    retry = await project.ingest_document(document=file)
    assert retry.intake is not None


async def test_cancel_during_spawn_reaps_only_the_owned_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _client(
        root=tmp_path,
        processing=dk.InMemoryProcessing(max_concurrent_sources=1, parse_timeout_seconds=None),
    ).create_project(name="orders")
    launching = Event()
    release = Event()
    launched: list[int] = []
    groups: list[int] = []
    start = BaseProcess.start

    def delayed(process: BaseProcess) -> None:
        launching.set()
        assert release.wait(timeout=15)
        start(process)
        assert process.pid is not None
        launched.append(process.pid)

    def no_dispatch(group: int, number: int) -> None:
        del number
        groups.append(group)
        raise PermissionError(_PRIVATE)

    with monkeypatch.context() as patch:
        patch.setattr(BaseProcess, "start", delayed)
        if os.name == "posix":
            patch.setattr(os, "killpg", no_dispatch)
        task = asyncio.create_task(project.ingest_document(document=_input(root=tmp_path)))
        try:
            assert await asyncio.to_thread(launching.wait, 10)
            _ = task.cancel()
            await asyncio.sleep(0.1)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            _ = await task
    (pid,) = launched
    assert not groups
    assert not (tmp_path / "entries").exists()
    assert all(child.pid != pid for child in multiprocessing.active_children())
    assert not (await project.list_sources()).items
    retry = await project.ingest_document(document=_input(root=tmp_path))
    assert retry.intake is not None


async def test_stalled_without_timer_is_cancelled_and_reaped_before_slot_reuse(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processing = dk.InMemoryProcessing(parse_timeout_seconds=None, max_concurrent_sources=1)
    client = _client(root=tmp_path, processing=processing)
    project = await client.create_project(name="orders")
    first = await project.ingest_document(document=_input(root=tmp_path, name="prior.md"))
    current = await project.get_source(source_id=first.source_id)
    elapsed_ns = 0
    monkeypatch.setattr(deadlines, "monotonic_ns", lambda: elapsed_ns)
    stuck = asyncio.create_task(
        project.ingest_document_revision(
            source=current, document=_input(root=tmp_path, data=b"stall")
        )
    )
    _, (pid, scratch) = await _entries(root=tmp_path, count=2)
    assert pid != os.getpid()
    assert scratch.exists()
    elapsed_ns = 3_600 * 1_000_000_000
    await asyncio.sleep(0)
    assert not stuck.done()
    assert (tmp_path / "entries").read_text().splitlines()[-1].split("|")[1] == "None"
    queued = asyncio.create_task(
        project.ingest_document(document=_input(root=tmp_path, name="ready.md"))
    )
    _ = stuck.cancel()
    async with asyncio.timeout(10):
        with pytest.raises(asyncio.CancelledError):
            _ = await stuck
        _reaped(pid=pid, scratch=scratch)
    async with asyncio.timeout(30):
        assert (await queued).intake is not None
    reopened = await client.get_project(name="orders")
    assert await reopened.get_source(name="prior") == current
    assert (await reopened.get_evidence(evidence=first.evidence[0])).excerpt == "Order"
    assert not [
        record
        for record in caplog.records
        if record.name == "asyncio" and record.levelno >= logging.ERROR
    ]


async def test_real_expiry_discards_late_output_and_isolates_extension_failure(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Exercise the documented 30-second override on a real stalled worker, including
    # cold startup under subprocess coverage. Exact ties use the separate clock control.
    seconds = 30
    processing = dk.InMemoryProcessing(parse_timeout_seconds=seconds, max_concurrent_sources=1)
    project = await _client(root=tmp_path, processing=processing).create_project(name="orders")
    async with asyncio.timeout(seconds + 15):
        started = time.monotonic()
        with pytest.raises(
            dk.ResourceLimitError, match=f"timed out after {seconds} seconds"
        ) as expired:
            _ = await project.ingest_document(document=_input(root=tmp_path, data=b"stall"))
        assert time.monotonic() - started >= seconds
        assert expired.value.observed is not None
        assert expired.value.observed >= seconds
        assert (tmp_path / "entries").is_file()
        assert (tmp_path / "entries").read_text().split("|")[1] == str(seconds)
        ((pid, scratch),) = await _entries(root=tmp_path, count=1)
        _reaped(pid=pid, scratch=scratch)
    assert not (await project.list_sources()).items
    restored = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=None)
    ).get_project(name="orders")
    result = await restored.ingest_documents(
        documents=[_input(root=tmp_path, data=b"fail"), _input(root=tmp_path, name="good.md")]
    )
    assert result.items[0] == result.failures[0]
    assert _PRIVATE not in result.failures[0].message
    assert result.items[1] == result.successes[0]
    assert not [
        record
        for record in caplog.records
        if record.name == "asyncio" and record.levelno >= logging.ERROR
    ]


async def test_two_sequential_documents_get_separate_clocks_after_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=1)
    ).create_project(name="orders")
    first = _input(root=tmp_path, name="first.md")
    second = _input(root=tmp_path, name="second.md")
    _clock(patch=monkeypatch, milliseconds=(0, 250_000, 900_000, 1_150_000))
    results = await project.ingest_documents(documents=[first, second])
    assert not results.failures
    assert len(results.successes) == len((first, second))


async def test_processing_gate_releases_one_slot_and_rechecks_inspected_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processing = dk.InMemoryProcessing(max_concurrent_sources=2)
    project = await _client(root=tmp_path, processing=processing).create_project(name="orders")
    prior = await project.ingest_document(document=_input(root=tmp_path, name="prior.md"))
    current = await project.get_source(source_id=prior.source_id)
    left = asyncio.create_task(
        project.ingest_document_revision(
            source=current, document=_input(root=tmp_path, name="left.md", data=b"wait")
        )
    )
    _, (left_pid, _) = await _entries(root=tmp_path, count=2)
    right = asyncio.create_task(
        project.ingest_document_revision(
            source=current, document=_input(root=tmp_path, name="right.md", data=b"wait")
        )
    )
    _, _, (right_pid, _) = await _entries(root=tmp_path, count=3)
    inspected = Event()

    def version(_parser: RecordingParser) -> str:
        inspected.set()
        return "1"

    monkeypatch.setattr(RecordingParser, "parser_version", property(version))
    queued = asyncio.create_task(
        project.ingest_document(document=_input(root=tmp_path, name="third.md", data=b"wait"))
    )
    try:
        # Both registered workers are still blocked, so no third parser may enter.
        await asyncio.sleep(0.25)
        assert not queued.done()
        assert not inspected.is_set()
        admitted = 3  # Prior capture and both blocked revisions.
        assert len((tmp_path / "entries").read_text().splitlines()) == admitted
        (tmp_path / f"release-{left_pid}").touch()
        *_, (third_pid, _) = await _entries(root=tmp_path, count=4)
        assert inspected.is_set()
        assert not right.done()
        _ = await left
        (tmp_path / f"release-{right_pid}").touch()
        with pytest.raises(dk.StaleStateError):
            _ = await right
        (tmp_path / f"release-{third_pid}").touch()
        _ = await queued
        assert (await project.get_source(name="prior")).version == current.version + 1
    finally:
        for task in (left, right, queued):
            _ = task.cancel()
        _ = await asyncio.gather(left, right, queued, return_exceptions=True)


async def test_extension_incapable_of_cancellation_is_refused_before_read(tmp_path: Path) -> None:
    class InProcessOnly:
        parser_id: str = "in-process"
        parser_version: str = "1"

        def parse(
            self,
            *,
            content: dk.AcquiredSource,
            descriptor: dk.FileDescriptor,
            limits: dk.ProcessingLimits,
        ) -> Iterator[dk.ParsedText]:
            """Refuse unexpected dispatch."""
            raise AssertionError((content.byte_length, descriptor.format, limits.max_pages))

    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=None)
        ),
        integrations=dk.ClientIntegrations(format_parsers={"document": InProcessOnly()}),
    ).create_project(name="orders")
    with pytest.raises(dk.MissingCapabilityError, match="cancellation"):
        _ = await project.ingest_document(
            document=dk.Document(path="absent.md", kind=dk.DocumentFormat.MD)
        )
    assert not (await project.list_sources()).items


@pytest.mark.parametrize("seconds", [300, None])
async def test_parser_error_survives_cancellation_during_reap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: int | None
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds)
    ).create_project(name="orders")
    fault = KeyError("exchange failed")
    entered = Event()
    release = Event()
    original = BaseProcess.join

    def fail(**_kwargs: object) -> Never:
        raise fault

    def hold(process: BaseProcess, timeout: float | None = None) -> None:
        entered.set()
        try:
            assert release.wait(timeout=10)
        finally:
            original(process, timeout=timeout)

    monkeypatch.setattr(parser_process, "_exchange", fail)
    monkeypatch.setattr(BaseProcess, "join", hold)
    task = asyncio.create_task(project.ingest_document(document=_input(root=tmp_path)))
    try:
        assert await asyncio.to_thread(entered.wait, timeout=10)
        assert task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(KeyError) as raised:
            _ = await task
        assert raised.value is fault
    finally:
        release.set()
        _ = await asyncio.gather(task, return_exceptions=True)
    assert not (await project.list_sources()).items


async def test_repeated_cancellation_preserves_a_failed_stop() -> None:
    entered = asyncio.Event()
    stopping = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    fault = KeyError("stop failed")

    def work() -> None:
        _ = loop.call_soon_threadsafe(entered.set)
        assert release.wait(timeout=10)

    def stop() -> Never:
        stopping.set()
        raise fault

    task = asyncio.create_task(deadlines.run_blocking(call=work, stop=stop))
    try:
        async with asyncio.timeout(10):
            _ = await entered.wait()
            assert task.cancel()
            _ = await stopping.wait()
            assert task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            release.set()
            with pytest.raises(KeyError) as raised:
                await task
            assert raised.value is fault
    finally:
        release.set()
        _ = await asyncio.gather(task, return_exceptions=True)


async def test_expiry_retains_a_concurrent_cleanup_failure(tmp_path: Path) -> None:
    limit = (
        dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=1)
            )
        )
        .inspect_configuration()
        .limits["processing.parse_timeout_seconds"]
    )
    fault = KeyError("cleanup failed")

    async def stalled() -> None:
        try:
            _ = await asyncio.Event().wait()
        finally:
            raise fault

    with pytest.raises(dk.ResourceLimitError, match="timed out") as expired:
        await deadlines.supervise(limit=limit, work=stalled())
    assert expired.value.__cause__ is fault


async def test_user_cancellation_during_expiry_is_not_swallowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limit = (
        dk.Client(
            config=dk.ClientConfiguration(
                base_dir=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=1)
            )
        )
        .inspect_configuration()
        .limits["processing.parse_timeout_seconds"]
    )
    cleaning = asyncio.Event()
    release = asyncio.Event()
    cleaned = asyncio.Event()
    blocked = asyncio.Event()

    async def stalled() -> None:
        try:
            _ = await blocked.wait()
        finally:
            cleaning.set()
            _ = await release.wait()
            cleaned.set()

    # Supply a monotonic reading one millisecond late when the deadline wakes.
    ticks = iter((0, 1_001_000_000))
    monkeypatch.setattr(deadlines, "monotonic_ns", lambda: next(ticks, 1_001_000_000))
    request = asyncio.create_task(deadlines.supervise(limit=limit, work=stalled()))
    try:
        _ = await asyncio.wait_for(cleaning.wait(), timeout=10)
        _ = request.cancel()
        await asyncio.sleep(0)
        _ = request.cancel()
        await asyncio.sleep(0)
        assert not request.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert cleaned.is_set()


async def test_authored_inputs_wait_for_the_shared_processing_slot(tmp_path: Path) -> None:
    (tmp_path / "inputs").mkdir()
    project = await dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            readers=[FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(max_concurrent_sources=1),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={"document": RecordingParser(journal=tmp_path / "entries")},
            parsed_source_providers=[
                dk.ParsedSourceProvider(name="ledger", resolver=OfflineResolver())
            ],
        ),
    ).create_project(name="orders")
    statement = dk.Statement(
        text="Order total",
        speaker=dk.Person(id=dk.PersonId("clerk"), name="Ava", role="Buyer"),
        context="Orders",
        form=dk.StatementForm.QUOTATION,
        intent=dk.StatementIntent.ASSERTION,
    )
    normalized = dk.ParsedSource(
        origin=dk.ParsedSourceOrigin(
            provider="ledger",
            document_id="orders",
            document_revision="1",
            captured_at=datetime(2026, 12, 1, tzinfo=UTC),
        ),
        parts=(dk.ParsedText(text="Order", locator=dk.ExternalLocation(key="second")),),
    )
    active = asyncio.create_task(
        project.ingest_document(document=_input(root=tmp_path, data=b"wait"))
    )
    ((pid, _),) = await _entries(root=tmp_path, count=1)
    cancelled = asyncio.create_task(project.ingest_document(document=statement, name="cancelled"))
    single = asyncio.create_task(project.ingest_document(document=statement, name="statement"))
    batch = asyncio.create_task(
        project.ingest_documents(documents=[dk.SourceInput(source=normalized, name="normalized")])
    )
    try:
        finished, _ = await asyncio.wait((single, batch, cancelled), timeout=1)
        assert not active.done()
        assert not finished
        _ = cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await cancelled
        assert not (await project.list_sources()).items
    finally:
        (tmp_path / f"release-{pid}").touch()
        _ = await asyncio.gather(active, single, batch, cancelled, return_exceptions=True)
    assert (await active).intake is not None
    assert (await single).intake is not None
    assert not (await batch).failures
    names = {source.name for source in (await project.list_sources()).items}
    assert names.issuperset({"statement", "normalized"})
    assert "cancelled" not in names


@pytest.mark.parametrize(
    ("field", "checkpoint", "failure"),
    [
        ("__getstate__", 1, OSError),
        ("__getstate__", 2, ValueError),
        ("parse_timeout_seconds", 1, OSError),
        ("parser_id", 1, OSError),
        ("parser_version", 1, OSError),
        ("parser_id", 2, OSError),
        ("parser_version", 2, OSError),
        ("parse_timeout_seconds", 1, RuntimeError),
        ("parser_id", 1, RuntimeError),
        ("parser_version", 1, RuntimeError),
        ("parser_id", 2, RuntimeError),
        ("parser_version", 2, RuntimeError),
    ],
)
async def test_batch_isolates_failed_parser_preparation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    checkpoint: int,
    failure: type[Exception],
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=1)
    ).create_project(name="orders")
    file = _input(root=tmp_path)
    other = dk.Statement(
        text="Order received",
        speaker=dk.Person(id=dk.PersonId("clerk"), name="Ava", role="Buyer"),
        context="Orders",
        form=dk.StatementForm.QUOTATION,
        intent=dk.StatementIntent.ASSERTION,
    )
    visits = 0

    def transfer(parser: RecordingParser) -> object:
        nonlocal visits
        visits += 1
        if visits == checkpoint:
            raise failure(_PRIVATE)
        return object.__getstate__(parser)

    def inspect(_parser: RecordingParser) -> str:
        nonlocal visits
        visits += 1
        if visits == checkpoint:
            raise failure(_PRIVATE)
        return "clock-control" if field == "parser_id" else "1"

    with monkeypatch.context() as patch:
        patch.setattr(
            RecordingParser,
            field,
            transfer if field == "__getstate__" else property(inspect),
            raising=field != "parse_timeout_seconds",
        )
        result = await project.ingest_documents(
            documents=[file, dk.SourceInput(source=other, name="following")]
        )
    (failed,) = result.failures
    (accepted,) = result.successes
    assert result.items == (failed, accepted)
    assert failed.code == "missing_capability"
    assert "parser" in failed.message
    assert _PRIVATE not in failed.message
    assert [source.name for source in (await project.list_sources()).items] == ["following"]
    assert not (tmp_path / "entries").exists()
    assert (await project.ingest_document(document=file)).evidence


@pytest.mark.parametrize("file_first", [True, False])
async def test_cancelled_batch_setup_preserves_commits_and_keyed_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, file_first: bool
) -> None:
    processing = dk.InMemoryProcessing(max_concurrent_sources=1)
    project = await _client(root=tmp_path, processing=processing).create_project(name="orders")
    file = dk.SourceInput(source=_input(root=tmp_path), name="file", idempotency_key="read")
    memo = dk.SourceInput(
        source=dk.Statement(
            text="Order received",
            speaker=dk.Person(id=dk.PersonId("clerk"), name="Ava", role="Buyer"),
            context="Orders",
            form=dk.StatementForm.QUOTATION,
            intent=dk.StatementIntent.ASSERTION,
        ),
        name="memo",
        idempotency_key="record",
    )
    inputs = [file, memo] if file_first else [memo, file]

    def interrupted(_parser: RecordingParser) -> Never:
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(RecordingParser, "parser_version", property(interrupted))
        with pytest.raises(asyncio.CancelledError):
            _ = await project.ingest_documents(documents=inputs)

    reopened = await _client(root=tmp_path, processing=processing).get_project(name="orders")
    prior = (await reopened.list_sources()).items
    assert [item.name for item in prior] == ([] if file_first else ["memo"])
    result = await reopened.ingest_documents(documents=inputs)
    assert [item.input.name for item in result.successes] == [item.name for item in inputs]
    assert not result.failures
    if prior:
        assert await reopened.get_source(name="memo") == prior[0]
    assert await reopened.ingest_documents(documents=inputs) == result
    assert len((tmp_path / "entries").read_text().splitlines()) == 1


@pytest.mark.parametrize(
    ("cancel", "legacy"),
    [("first.md", False), ("second.md", False), ("first.md", True), (None, False)],
)
async def test_batch_drains_blocked_readers_before_propagating_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: str | None, *, legacy: bool
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(parse_timeout_seconds=None)
    ).create_project(name="orders")
    inputs = [
        dk.SourceInput(source=_input(root=tmp_path, name=f"{name}.md"), name=name)
        for name in ("first", "second")
    ]
    pending: dict[str, asyncio.Future[dk.AcquiredSource]] = {}
    closed: set[str] = set()
    ready = asyncio.Event()

    @asynccontextmanager
    async def hold(
        _reader: FilesystemSourceReader, *, location: dk.ReaderLocation, **_kwargs: object
    ) -> AsyncGenerator[dk.AcquiredSource]:
        pending[location.path] = asyncio.get_running_loop().create_future()
        if len(pending) == len(inputs):
            ready.set()
        try:
            yield await pending[location.path]
        finally:
            await asyncio.sleep(0)
            closed.add(location.path)

    monkeypatch.setattr(FilesystemSourceReader, "open", hold)
    task = asyncio.create_task(
        project.ingest_sources(sources=inputs, max_concurrent_sources=2)
        if legacy
        else project.ingest_documents(documents=inputs, max_concurrent_sources=2)
    )
    try:
        async with asyncio.timeout(10):
            _ = await ready.wait()
            trigger = task if cancel is None else pending[cancel]
            assert trigger.cancel()
            _ = await asyncio.wait((task,))
            assert task.cancelled()
            assert closed == {"first.md", "second.md"}
            assert not (await project.list_sources()).items
    finally:
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)


async def _interrupt_batch(
    *,
    batch: asyncio.Task[dk.BatchIngestionResult],
    pending: dict[str, asyncio.Future[dk.AcquiredSource]],
    interrupt: str,
    unwinding: asyncio.Event,
    fault: KeyError,
) -> None:
    if interrupt == "one-turn":
        assert batch.cancel()
        # Let the coordinator start cancellation before the reader fails.
        await asyncio.sleep(0)
        pending["fault.md"].set_exception(fault)
        return
    pending["fault.md"].set_exception(fault)
    if interrupt != "same-turn":
        _ = await unwinding.wait()
    trigger = pending["interrupt.md"] if interrupt == "reader" else batch
    assert trigger.cancel()


@pytest.mark.parametrize(
    ("legacy", "interrupt"),
    [
        (False, "reader"),
        (True, "reader"),
        (False, "caller"),
        (False, "same-turn"),
        (False, "one-turn"),
        (True, "one-turn"),
    ],
)
async def test_batch_cancellation_preserves_a_concurrent_reader_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, legacy: bool, interrupt: str
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=3)
    ).create_project(name="orders")
    inputs = [
        dk.SourceInput(
            source=_input(root=tmp_path, name=f"{name}.md"), name=name, idempotency_key=name
        )
        for name in ("fault", "interrupt", "blocked")
    ]
    pending: dict[str, asyncio.Future[dk.AcquiredSource]] = {}
    ready = asyncio.Event()
    unwinding = asyncio.Event()
    drained = asyncio.Event()
    original = service.source_transaction
    fault = KeyError("independent reader failure")

    @asynccontextmanager
    async def hold(
        _reader: FilesystemSourceReader, *, location: dk.ReaderLocation, **_kwargs: object
    ) -> AsyncGenerator[dk.AcquiredSource]:
        pending[location.path] = asyncio.get_running_loop().create_future()
        if len(pending) == len(inputs):
            ready.set()
        try:
            yield await pending[location.path]
        finally:
            if location.path == "blocked.md":
                drained.set()

    @asynccontextmanager
    async def delayed_close(
        *, resources: UnitOfWorkFactory[Transaction]
    ) -> AsyncGenerator[SourceTransaction]:
        async with original(resources=resources) as transaction:
            try:
                yield transaction
            except KeyError:
                # Keep the failed reader's session open until a blocked sibling is cancelled.
                unwinding.set()
                _ = await drained.wait()
                raise

    monkeypatch.setattr(FilesystemSourceReader, "open", hold)
    monkeypatch.setattr(service, "source_transaction", delayed_close)
    task = asyncio.create_task(
        project.ingest_sources(sources=inputs)
        if legacy
        else project.ingest_documents(documents=inputs)
    )
    try:
        async with asyncio.timeout(10):
            _ = await ready.wait()
            await _interrupt_batch(
                batch=task, pending=pending, interrupt=interrupt, unwinding=unwinding, fault=fault
            )
            with pytest.raises(ExceptionGroup) as raised:
                _ = await task
            assert raised.value.exceptions == (fault,)
            assert unwinding.is_set()
            assert drained.is_set()
            assert not (await project.list_sources()).items
    finally:
        drained.set()
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("field", ["parser_id", "parser_version"])
async def test_invalid_parser_identity_is_refused_before_file_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    project = await _client(root=tmp_path, processing=dk.InMemoryProcessing()).create_project(
        name="orders"
    )
    descriptor = dk.Document(kind=dk.DocumentFormat.MD, path="missing.md")
    monkeypatch.setattr(RecordingParser, field, " ")
    with pytest.raises(dk.MissingCapabilityError, match="parser"):
        _ = await project.ingest_document(document=descriptor)
    assert not (await project.list_sources()).items
    assert not (tmp_path / "entries").exists()


@pytest.mark.parametrize("checkpoint", [1, 2])
@pytest.mark.parametrize("revise", [False, True])
async def test_local_parser_failure_preserves_citations_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkpoint: int, *, revise: bool
) -> None:
    processing = dk.InMemoryProcessing(max_concurrent_sources=1)
    project = await _client(root=tmp_path, processing=processing).create_project(name="orders")
    first = await project.ingest_document(document=_input(root=tmp_path, name="prior.md"))
    current = await project.get_source(source_id=first.source_id)
    other = _input(root=tmp_path, name="second.md", data=b"other")
    key = "checked-attempt"

    async def intake(*, session: dk.Project) -> dk.IngestedSource:
        if revise:
            return await session.ingest_document_revision(
                source=current, document=other, idempotency_key=key
            )
        return await session.ingest_document(document=other, idempotency_key=key)

    visits = 0

    def version(_parser: RecordingParser) -> str:
        nonlocal visits
        visits += 1
        if visits == checkpoint:
            raise FileNotFoundError(_PRIVATE)
        return "1"

    with monkeypatch.context() as patch:
        patch.setattr(RecordingParser, "parser_version", property(version))
        with pytest.raises(dk.MissingCapabilityError, match="parser") as failure:
            _ = await intake(session=project)
    assert _PRIVATE not in str(failure.value)
    assert visits == checkpoint
    assert len((tmp_path / "entries").read_text().splitlines()) == 1
    reopened = await _client(root=tmp_path, processing=processing).get_project(name="orders")
    assert await reopened.get_source(name="prior") == current
    assert (await reopened.get_evidence(evidence=first.evidence[0])).excerpt == "Order"
    journal = tmp_path / "entries"
    before = len(journal.read_text().splitlines())
    corrected = await intake(session=reopened)
    assert (corrected.source_id == first.source_id) is revise
    assert corrected.revision_id != first.revision_id
    assert await intake(session=reopened) == corrected
    assert len(journal.read_text().splitlines()) == before + 1


@pytest.mark.parametrize("reason", [PermissionError, RuntimeError])
async def test_unavailable_parser_scratch_precedes_dispatch_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: type[Exception]
) -> None:
    project = await _client(root=tmp_path, processing=dk.InMemoryProcessing()).create_project(
        name="orders"
    )
    document = _input(root=tmp_path)

    def unavailable(*_args: object, **_kwargs: object) -> Never:
        raise reason(_PRIVATE)

    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "mkdtemp", unavailable)
        with pytest.raises(dk.MissingCapabilityError, match="parser") as failure:
            _ = await project.ingest_document(document=document, idempotency_key="work")
    assert _PRIVATE not in str(failure.value)
    assert not (tmp_path / "entries").exists()
    assert not (await project.list_sources()).items
    assert (await project.ingest_document(document=document, idempotency_key="work")).evidence


@pytest.mark.parametrize("fault", [AssertionError, KeyError, NotImplementedError, RecursionError])
async def test_unexpected_parser_programming_fault_is_not_a_setup_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: type[Exception]
) -> None:
    project = await _client(root=tmp_path, processing=dk.InMemoryProcessing()).create_project(
        name="orders"
    )

    def broken(_parser: RecordingParser) -> Never:
        raise fault("incorrect parser invariant")

    monkeypatch.setattr(RecordingParser, "parser_version", property(broken))
    with pytest.raises(fault, match="incorrect parser invariant"):
        _ = await project.ingest_document(document=_input(root=tmp_path))
    assert not (await project.list_sources()).items
    assert not (tmp_path / "entries").exists()


async def test_parser_setup_preserves_typed_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _client(root=tmp_path, processing=dk.InMemoryProcessing()).create_project(
        name="orders"
    )
    error = dk.ResourceLimitError(message="Reduce the input size.", observed=42)

    def limited(_parser: RecordingParser) -> Never:
        raise error

    monkeypatch.setattr(RecordingParser, "parser_id", property(limited))
    with pytest.raises(dk.ResourceLimitError) as caught:
        _ = await project.ingest_document(document=_input(root=tmp_path))
    assert caught.value is error
    assert not (tmp_path / "entries").exists()


@pytest.mark.parametrize(
    ("field", "checkpoint"),
    [
        ("parser_id", 1),
        ("parser_version", 1),
        ("parser_version", 2),
        ("parse_timeout_seconds", 1),
        ("__getstate__", 1),
        ("__getstate__", 2),
    ],
)
async def test_missing_parser_configuration_allows_guarded_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str, checkpoint: int
) -> None:
    project = await _client(
        root=tmp_path, processing=dk.InMemoryProcessing(max_concurrent_sources=1)
    ).create_project(name="orders")
    file = dk.SourceInput(
        source=_input(root=tmp_path),
        name="record",
        display_name="Order record",
        idempotency_key="saved",
    )
    sibling = dk.SourceInput(
        source=dk.Statement(
            text="Order received",
            speaker=dk.Person(id=dk.PersonId("clerk"), name="Ava", role="Buyer"),
            context="Orders",
            form=dk.StatementForm.QUOTATION,
            intent=dk.StatementIntent.ASSERTION,
        ),
        name="statement",
        display_name="Order statement",
        idempotency_key="prior",
    )
    settings = tmp_path / "parser-profile.toml"
    visits = 0

    def load_profile() -> None:
        nonlocal visits
        visits += 1
        if visits >= checkpoint:
            _ = dk.ClientConfiguration.from_toml(path=settings)

    def transfer(parser: RecordingParser) -> object:
        load_profile()
        return object.__getstate__(parser)

    def setting(_parser: RecordingParser) -> str | int:
        load_profile()
        if field == "parse_timeout_seconds":
            return 600
        return "clock-control" if field == "parser_id" else "1"

    monkeypatch.setattr(
        RecordingParser,
        field,
        transfer if field == "__getstate__" else property(setting),
        raising=field != "parse_timeout_seconds",
    )
    failed = await project.ingest_documents(documents=[sibling, file])
    (error,) = failed.failures
    (committed,) = failed.successes
    assert failed.items == (committed, error)
    assert committed.input == sibling
    assert error.input == file
    assert error.code == "missing_capability"
    assert "parser" in error.message
    assert settings.name not in error.message
    assert visits == checkpoint
    assert not (tmp_path / "entries").exists()
    assert [item.name for item in (await project.list_sources()).items] == ["statement"]

    _ = settings.write_text("[processing]\nparse_timeout_seconds = 600\n")
    recovered = await project.ingest_documents(documents=[sibling, file])
    original, restored = recovered.successes
    assert original == committed
    assert restored.input == file
    assert await project.ingest_documents(documents=[sibling, file]) == recovered
    assert len((tmp_path / "entries").read_text().splitlines()) == 1
