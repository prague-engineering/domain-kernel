"""Coordinate lease renewal during asynchronous application work."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine


@final
class LeaseRenewal:
    """Keep an operation's existing lease active while its work runs."""

    @staticmethod
    async def run[T](
        *,
        work: Coroutine[object, object, T],
        renew: Callable[[], Awaitable[None]],
        interval: float,
    ) -> T:
        """Run work while periodically renewing its lease.

        Run the coroutine in its own task. If it is still pending after the
        interval, await the renewal callback and wait again. The caller
        acquires and releases the lease and controls the renewal transaction.

        If renewal fails or the caller is cancelled, cancel and await the pending
        work task so its coroutine cleanup can run before control returns to the
        caller. A work failure takes precedence over caller cancellation. If
        renewal and work both fail, raise the renewal error with the work error
        as its cause.

        Args:
            work: The coroutine to run under an already acquired lease.
            renew: A callback that extends the current lease when awaited.
            interval: Seconds to wait for work before requesting renewal. Allow
                enough time for the callback to finish before the lease expires.

        Returns:
            The result of the work coroutine.
        """
        child = asyncio.create_task(work)

        try:
            while not child.done():
                done, _ = await asyncio.wait((child,), timeout=interval)
                if not done:
                    await renew()
        except BaseException as interrupted:
            if not child.done():
                _ = child.cancel()

            # A second cancellation must not interrupt the child's cleanup.
            while not child.done():
                with suppress(asyncio.CancelledError):
                    _ = await asyncio.wait((child,))

            if not child.cancelled():
                if isinstance(interrupted, asyncio.CancelledError):
                    # The child may already have failed before we could cancel it.
                    _ = child.result()
                elif (failure := child.exception()) is not None:
                    raise interrupted from failure
            raise

        return child.result()
