"""Own the lifetime of timed source operations and their blocking dependencies."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from time import monotonic_ns
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.source_read_error import SourceReadError

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine
    from typing import Never

    from domain_kernel.limits import LimitRecord

_NANOSECONDS = 1_000_000_000
# Limit a single event-loop wait without reducing an arbitrarily large integer budget.
_MAX_WAIT_NS = 86_400 * _NANOSECONDS


async def _drain[T](*, task: asyncio.Task[T]) -> asyncio.CancelledError | None:
    """Wait through repeated cancellation without forwarding it to work in cleanup."""
    cancelled = None
    while not task.done():
        try:
            _ = await asyncio.wait((task,))
        except asyncio.CancelledError as error:
            if cancelled is None:
                cancelled = error
    return cancelled


async def _cancel_timed[T](*, task: asyncio.Task[T], failure: BaseException) -> None:
    """Preserve caller cancellation during expiry and independent work failures."""
    _ = task.cancel()
    cancelled = await _drain(task=task)
    if isinstance(failure, asyncio.CancelledError) or cancelled is not None:
        if not task.cancelled():
            # A completed fault must reach the caller even if it arrived before
            # the supervisor resumed. A late successful result is discarded.
            _ = task.result()
        if cancelled is not None and isinstance(failure, ResourceLimitError):
            raise cancelled
    elif not task.cancelled() and (cause := task.exception()) is not None:
        raise failure from cause


async def run_blocking[T](
    *,
    call: Callable[[], T],
    stop: Callable[[], None] | None = None,
    stop_errors: tuple[type[Exception], ...] = (),
) -> T:
    """Keep the slot until the thread exits. Readers can report a stop as a read refusal."""
    work = asyncio.create_task(asyncio.to_thread(call))
    try:
        try:
            _ = await asyncio.wait((work,))
        finally:
            if stop is not None:
                stop()
    except BaseException:
        # A thread cannot be cancelled. Keep its slot until it exits, even if
        # stop failed, then surface any failure independent of the shutdown.
        _ = await _drain(task=work)
        if not work.cancelled():
            with suppress(SourceReadError, *stop_errors):
                _ = work.result()
        raise
    return work.result()


def _raise_expired(*, limit: LimitRecord, elapsed: int) -> Never:
    label = (
        "Document parsing" if limit.path == "processing.parse_timeout_seconds" else "Folder listing"
    )
    raise ResourceLimitError(
        message=f"{label} timed out after {limit.effective} seconds.",
        limit=limit,
        observed=elapsed / _NANOSECONDS,
    )


async def supervise[T](*, limit: LimitRecord, work: Coroutine[object, object, T]) -> T:
    """Measure completion inside the operation, before scheduling the waiting caller."""
    seconds = limit.effective
    if seconds is None:
        return await work
    finished: int | None = None

    async def timed() -> T:
        nonlocal finished
        try:
            return await work
        finally:
            finished = monotonic_ns()

    started = monotonic_ns()
    task = asyncio.create_task(timed())
    try:
        duration = seconds * _NANOSECONDS
        remaining = duration
        while True:
            timeout = min(remaining, _MAX_WAIT_NS) / _NANOSECONDS
            _ = await asyncio.wait((task,), timeout=timeout)
            elapsed = (finished if finished is not None else monotonic_ns()) - started
            if elapsed > duration:
                _raise_expired(limit=limit, elapsed=elapsed)
            if task.done():
                break
            remaining = duration - elapsed
    except BaseException as failure:
        await _cancel_timed(task=task, failure=failure)
        raise
    finally:
        # The wrapper may have been cancelled before its first instruction.
        if finished is None:
            work.close()
    return task.result()
