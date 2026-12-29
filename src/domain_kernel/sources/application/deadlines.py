"""Own a single monotonic deadline from submission to completed, normalized work."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from time import monotonic_ns
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from domain_kernel.limits import LimitRecord

_NANOSECONDS = 1_000_000_000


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
    """Accept an exact tie. Cancel and join a stalled operation before returning its slot."""
    seconds = limit.effective
    if seconds is None:
        return await work
    started = monotonic_ns()
    task = asyncio.create_task(work)
    try:
        remaining = seconds
        while True:
            _ = await asyncio.wait((task,), timeout=remaining)
            elapsed = monotonic_ns() - started
            if elapsed > seconds * _NANOSECONDS:
                raise _expired(limit=limit, elapsed=elapsed)
            if task.done():
                return task.result()
            remaining = seconds - elapsed / _NANOSECONDS
    finally:
        if not task.done():
            _ = task.cancel()
        while not task.done():
            with suppress(asyncio.CancelledError, Exception):
                _ = await asyncio.shield(task)
        if not task.cancelled():
            _ = task.exception()
