"""Cancellation and failure ordering at the lease renewal boundary."""

import asyncio

import pytest

from domain_kernel.shared.application.idempotency.lease_renewal import LeaseRenewal

pytestmark = pytest.mark.asyncio


async def _unexpected_renewal() -> None:
    pytest.fail("The lease was renewed before the interval elapsed")


async def test_completed_work_failure_survives_owner_cancellation() -> None:
    ready = asyncio.Event()
    release = asyncio.Event()
    fault = KeyError("work failed")

    async def work() -> None:
        ready.set()
        _ = await release.wait()
        raise fault

    async with asyncio.timeout(5):
        owner = asyncio.create_task(
            LeaseRenewal.run(work=work(), renew=_unexpected_renewal, interval=60)
        )
        _ = await ready.wait()
        # Queue the child to finish before its owner processes cancellation.
        release.set()
        assert owner.cancel()
        with pytest.raises(KeyError) as raised:
            await owner
        assert raised.value is fault


@pytest.mark.parametrize("fail", [False, True])
async def test_repeated_cancellation_drains_work_once(*, fail: bool) -> None:
    ready = asyncio.Event()
    closing = asyncio.Event()
    release = asyncio.Event()
    closed = asyncio.Event()
    fault = RuntimeError("cleanup failed")

    async def work() -> None:
        ready.set()
        try:
            _ = await asyncio.Event().wait()
        finally:
            closing.set()
            _ = await release.wait()
            closed.set()
            if fail:
                raise fault

    async with asyncio.timeout(5):
        owner = asyncio.create_task(
            LeaseRenewal.run(work=work(), renew=_unexpected_renewal, interval=60)
        )
        _ = await ready.wait()
        assert owner.cancel("first")
        _ = await closing.wait()
        assert owner.cancel("second")
        release.set()
        if fail:
            with pytest.raises(RuntimeError) as raised:
                await owner
            assert raised.value is fault
        else:
            with pytest.raises(asyncio.CancelledError, match="first"):
                await owner
        assert closed.is_set()


@pytest.mark.parametrize("fail", [False, True])
async def test_renewal_failure_drains_work_and_preserves_a_concurrent_fault(*, fail: bool) -> None:
    ready = asyncio.Event()
    closed = asyncio.Event()
    lost = RuntimeError("lease lost")
    fault = KeyError("work failed")

    async def work() -> None:
        ready.set()
        try:
            _ = await asyncio.Event().wait()
        finally:
            closed.set()
            if fail:
                raise fault

    async def renew() -> None:
        _ = await ready.wait()
        raise lost

    async with asyncio.timeout(5):
        with pytest.raises(RuntimeError) as raised:
            await LeaseRenewal.run(work=work(), renew=renew, interval=0)
        assert closed.is_set()
        assert raised.value is lost
        assert raised.value.__cause__ is (fault if fail else None)
