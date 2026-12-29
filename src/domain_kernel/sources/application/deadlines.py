"""Own the lifetime of timed source operations and their blocking dependencies."""

from __future__ import annotations

import asyncio
from time import monotonic_ns
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from domain_kernel.limits import LimitRecord

_NANOSECONDS = 1_000_000_000
# Limit a single event-loop wait without reducing an arbitrarily large integer budget.
_MAX_WAIT_NS = 86_400 * _NANOSECONDS


async def _drain[T](*, task: asyncio.Task[T]) -> None:
    """Collect owned work even if the caller is cancelled again during cleanup."""
    cancelled = None
    while not task.done():
        try:
            _ = await asyncio.wait((task,))
        except asyncio.CancelledError as error:
            cancelled = error
    if not task.cancelled():
        _ = task.exception()
    if cancelled is not None:
        raise cancelled


async def run_blocking[T](*, call: Callable[[], T], stop: Callable[[], None] | None = None) -> T:
    """Keep the caller's slot and buffers until its bounded blocking work has stopped."""
    work = asyncio.create_task(asyncio.to_thread(call))
    try:
        _ = await asyncio.wait((work,))
        return work.result()
    finally:
        try:
            if stop is not None:
                stop()
        finally:
            await _drain(task=work)


def _expired(*, limit: LimitRecord, elapsed: int) -> ResourceLimitError:
    label = (
        "Document parsing" if limit.path == "processing.parse_timeout_seconds" else "Folder listing"
    )
    return ResourceLimitError(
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
                raise _expired(limit=limit, elapsed=elapsed)
            if task.done():
                return task.result()
            remaining = duration - elapsed
    finally:
        if not task.done():
            _ = task.cancel()
        try:
            await _drain(task=task)
        finally:
            # The wrapper may have been cancelled before its first instruction.
            if finished is None:
                work.close()
