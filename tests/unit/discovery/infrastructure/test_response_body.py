"""Drive the same byte reader as both managed HTTP profiles."""

from __future__ import annotations

import gzip
import zlib
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel.discovery.infrastructure.response_body import ResponseBody

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio
_LIMIT = 1024


@pytest.mark.parametrize("encoding", ["identity", "gzip", "deflate"])
@pytest.mark.parametrize("extra", [0, 1])
async def test_stop_at_first_observable_overflow(encoding: str, extra: int) -> None:
    payload = b"x" * (_LIMIT + extra)
    compressed = {
        "identity": payload,
        "gzip": gzip.compress(payload),
        "deflate": zlib.compress(payload),
    }[encoding]

    async def pushed() -> AsyncIterator[bytes]:
        yield compressed[:1]
        yield compressed[1:]
        if extra:
            pytest.fail("The driver requested bytes beyond the first overflow.")

    body = ResponseBody(maximum=_LIMIT)
    if extra:
        with pytest.raises(dk.DispatchUncertainError, match="1024 byte"):
            _ = await body.read(encoding=encoding, chunks=pushed())
    else:
        assert await body.read(encoding=encoding, chunks=pushed()) == payload
    assert body.received == len(compressed)
    assert body.expanded == len(payload)


@pytest.mark.parametrize(
    "encoded",
    [gzip.compress(b"x")[:-1], gzip.compress(b"ok") + b"trailing", b"malformed"],
    # Python 3.13 embeds the current time in gzip bytes. CI recollects these IDs.
    ids=["truncated", "trailing-data", "malformed"],
)
async def test_refuse_damaged_compression(encoded: bytes) -> None:
    async def pushed() -> AsyncIterator[bytes]:
        yield encoded

    with pytest.raises(dk.DispatchUncertainError, match="decoded"):
        _ = await ResponseBody(maximum=_LIMIT).read(encoding="gzip", chunks=pushed())
