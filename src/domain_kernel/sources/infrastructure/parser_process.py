"""Run one trusted registered parser in a fresh, terminable process."""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import pickle
import signal
import sys
import tempfile
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, final

from domain_kernel.configuration_error import ConfigurationError
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.application.deadlines import run_blocking
from domain_kernel.sources.application.document_parsing import (
    NormalizedFile,
    normalize_document,
    parser_setup,
)
from domain_kernel.sources.domain.bounds import MAX_REPLY_BYTES, BoundExceededError, check_bound
from domain_kernel.sources.infrastructure.local_tokenizer import (
    MissingVocabularyError,
    vocabulary_cache,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from multiprocessing.context import BaseContext
    from multiprocessing.process import BaseProcess

    from domain_kernel.sources.application.document_parsing import DocumentJob
    from domain_kernel.sources.application.ports import FormatParser


_CHECK_WORKER = "Check local parser process and temporary directory access."
_INCAPABLE = (
    "Configure an importable, spawn-compatible local parser. The SDK must be able "
    "to stop it on cancellation or expiry, even with no SDK timer."
)
_BOUNDS = frozenset(
    {
        "processing.max_source_bytes",
        "processing.max_expanded_bytes",
        "processing.max_pages",
        "processing.max_table_cells",
        "processing.max_tables",
        "processing.parse_timeout_seconds",
        "parser.parse_timeout_seconds",
        "format.docx.max_total_bytes",
        "format.max_section_characters",
        "format.max_columns",
        "format.max_rows",
        "format.max_field_characters",
        "format.max_archive_entries",
        "format.max_member_bytes",
        "parser.max_result_bytes",
    }
)


@dataclass(frozen=True, kw_only=True)
class _LimitNotice:
    """Only transmit known setting names and measured amounts, never parser prose."""

    path: str | None
    observed: int | float | None


def _limit_notice(*, error: ResourceLimitError, job: DocumentJob) -> _LimitNotice:
    observed = error.observed
    if isinstance(error, BoundExceededError):
        path = error.path
        if path == "processing.max_expanded_bytes" and observed is None:
            observed = job.limits.max_expanded_bytes + 1
    else:
        path = error.limit.path if error.limit is not None else None
    if not (
        (type(observed) is int and 0 <= observed <= sys.maxsize)
        or (type(observed) is float and isfinite(observed) and observed >= 0)
    ):
        observed = None
    return _LimitNotice(path=path if path in _BOUNDS else None, observed=observed)


class _Transport(Protocol):
    def send_bytes(self, buf: bytes, /) -> None: ...
    def recv_bytes(self, maxlength: int | None = None) -> bytes: ...
    def close(self) -> None: ...


def frame_result(*, wire: bytes) -> bytes:
    """Include the success tag in the transport limit before copying the record."""
    check_bound(
        path="parser.max_result_bytes",
        observed=len(wire) + 1,
        maximum=MAX_REPLY_BYTES,
        message="Reduce the normalized document size.",
    )
    return b"+" + wire


def _reply(*, job: DocumentJob, content: bytes) -> bytes:
    try:
        normalized = normalize_document(job=job, content=content)
        wire = RecordCodec.encode(value=normalized, root_type=NormalizedFile)
        return frame_result(wire=wire)
    except MissingVocabularyError:
        return b"vocabulary"
    except (MissingCapabilityError, ConfigurationError):
        return b"missing"
    except ResourceLimitError as error:
        notice = _limit_notice(error=error, job=job)
        return b"!" + RecordCodec.encode(value=notice, root_type=_LimitNotice)
    except Exception:  # noqa: BLE001 - Never return a parser exception or its input to the host.
        return b"invalid"


def _worker(*, job: DocumentJob, channel: _Transport, directory: str, cache: str) -> None:
    """Isolate scratch and diagnostics. Only bounded typed bytes travel back."""
    try:
        if os.name == "posix":
            os.setsid()
        with Path(os.devnull).open("wb") as silent:
            _ = os.dup2(silent.fileno(), 1)
            _ = os.dup2(silent.fileno(), 2)
        os.environ["TIKTOKEN_CACHE_DIR"] = cache
        tempfile.tempdir = directory
        for key in ("TMPDIR", "TMP", "TEMP"):
            os.environ[key] = directory
        content = channel.recv_bytes(maxlength=job.limits.max_source_bytes)
        channel.send_bytes(_reply(job=job, content=content))
        # Keep the group leader alive until the parent stops the group. Exiting on
        # send can make a concurrent group shutdown fail even after a valid reply.
        # The pipe also closes if the parent exits without collecting its worker.
        with suppress(EOFError):
            _ = channel.recv_bytes(maxlength=0)
    finally:
        channel.close()


def _exchange(*, channel: _Transport, content: bytes) -> bytes:
    channel.send_bytes(content)
    return channel.recv_bytes(maxlength=MAX_REPLY_BYTES)


def _decode(*, reply: bytes) -> NormalizedFile:
    if reply.startswith(b"+"):
        try:
            return RecordCodec.decode(
                content=reply[1:], expected=NormalizedFile, root_type=NormalizedFile
            )
        except (TypeError, ValueError, RecursionError):
            raise SourceReadError(message="Require a valid normalized document result.") from None
    if reply == b"vocabulary":
        raise MissingVocabularyError
    if reply == b"missing":
        raise MissingCapabilityError(
            message="Check the local parser configuration and restore its approved assets."
        )
    if reply.startswith(b"!"):
        try:
            notice = RecordCodec.decode(
                content=reply[1:], expected=_LimitNotice, root_type=_LimitNotice
            )
        except (TypeError, ValueError, RecursionError):
            raise SourceReadError(message="Require a valid parser limit result.") from None
        if notice.path is not None and notice.path in _BOUNDS:
            raise BoundExceededError(
                path=notice.path,
                observed=notice.observed,
                message="Reduce the input to fit the document processing limit.",
            )
        raise ResourceLimitError(
            message="Reduce the input to fit the configured parser limits.",
            observed=notice.observed,
        )
    raise SourceReadError(
        message="Supply a readable document in the selected format, encoding and page range."
    )


def _kill_worker(*, process: BaseProcess) -> None:
    if process.is_alive():
        with suppress(ProcessLookupError):
            process.kill()


def _stop(*, process: BaseProcess) -> None:
    pid = process.pid
    if pid is None:
        return
    try:
        if os.name == "posix":
            with suppress(ProcessLookupError):
                if os.getpgid(pid) == pid:
                    os.killpg(pid, signal.SIGKILL)
    except OSError:
        raise MissingCapabilityError(
            message="Allow parser process group cleanup before retrying this document."
        ) from None
    finally:
        # Cancellation may precede setsid, or the host may deny group cleanup.
        _kill_worker(process=process)


def _reap(*, process: BaseProcess, dispatched: bool) -> None:
    if process.pid is not None:
        if not dispatched:
            # A cancelled start can finish before the parent resumes. No input has
            # crossed the pipe, so only the newly spawned child needs termination.
            _kill_worker(process=process)
        process.join()
    process.close()


async def _join_worker(
    *, process: BaseProcess, dispatched: bool, failure: BaseException | None = None
) -> None:
    """Reap before returning the slot without replacing an earlier parser error."""
    try:
        await run_blocking(call=lambda: _reap(process=process, dispatched=dispatched))
    except asyncio.CancelledError:
        if failure is None:
            raise
    except Exception as cleanup:
        if failure is None or isinstance(failure, asyncio.CancelledError):
            raise
        raise failure from cleanup


@contextmanager
def _transfer_errors() -> Generator[None]:
    """Preflight and spawn each serialize the host configuration independently."""
    try:
        with parser_setup(remedy=_INCAPABLE):
            yield
    except (pickle.PickleError, TypeError, AttributeError):
        raise MissingCapabilityError(message=_INCAPABLE) from None


@contextmanager
def _worker_resources(*, context: BaseContext) -> Generator[tuple[_Transport, _Transport, str]]:
    """Bind the channel and private scratch space to this parser submission."""
    try:
        parent, child = context.Pipe()
        with parent, child, tempfile.TemporaryDirectory(prefix="dk-parser-") as directory:
            yield parent, child, directory
    except OSError:
        raise MissingCapabilityError(message=_CHECK_WORKER) from None


@final
class ParserProcess:
    """A fresh isolated lifetime for every submitted document, independent of the client."""

    def require(self, *, parser: FormatParser) -> None:
        """Check only the trusted host configuration, before any source read or parser call."""
        if multiprocessing.current_process().daemon or "<locals>" in type(parser).__qualname__:
            raise MissingCapabilityError(message=_INCAPABLE)
        with _transfer_errors():
            # Spawn transfers registered host configuration by value. Source content is sent
            # separately as raw bytes. The parent never unpickles anything from the worker.
            _ = pickle.dumps(parser)

    async def normalize(self, *, job: DocumentJob, content: bytes) -> NormalizedFile:
        """Reap the process before releasing the slot, including on repeated cancellation."""
        with ExitStack() as resources:
            with parser_setup(remedy=_CHECK_WORKER):
                context = multiprocessing.get_context("spawn")
                parent, child, directory = resources.enter_context(
                    _worker_resources(context=context)
                )
                process = context.Process(
                    target=_worker,
                    kwargs={
                        "job": job,
                        "channel": child,
                        "directory": directory,
                        "cache": vocabulary_cache(),
                    },
                )
            dispatched = False
            try:
                with _transfer_errors():
                    await run_blocking(call=process.start)
                child.close()
                dispatched = True
                try:
                    reply = await run_blocking(
                        call=lambda: _exchange(channel=parent, content=content),
                        stop=lambda: _stop(process=process),
                        # Stopping the parser closes the other end of the pipe.
                        stop_errors=(OSError, EOFError),
                    )
                except (OSError, EOFError, RuntimeError):
                    raise MissingCapabilityError(
                        message="Check that the local parser worker can return a bounded reply."
                    ) from None
            except BaseException as failure:
                await _join_worker(process=process, dispatched=dispatched, failure=failure)
                raise
            await _join_worker(process=process, dispatched=dispatched)
            return _decode(reply=reply)
