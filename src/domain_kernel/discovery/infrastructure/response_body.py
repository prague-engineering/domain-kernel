"""Enforce both byte limits before handing a complete entity to a vendor decoder."""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterable


@dataclass(slots=True, kw_only=True)
class ResponseBody:
    """Count pushed chunks at the first controlled boundary, including the overflow chunk."""

    maximum: int
    received: int = 0
    expanded: int = 0

    @property
    def overflow(self) -> bool:
        """Check the wire entity and the decoded content independently."""
        return max(self.received, self.expanded) > self.maximum

    def refusal(self) -> DispatchUncertainError:
        """Never include body fragments or arbitrary header values in a refusal."""
        reason = "exceeds" if self.overflow else "could not be decoded within"
        return DispatchUncertainError(
            message=(
                f"The response {reason} the {self.maximum} byte output budget. "
                "Inspect delivery before retrying."
            )
        )

    async def read(self, *, encoding: str, chunks: AsyncIterable[bytes]) -> bytes:
        """Reject unknown encodings, incomplete streams, trailing data and chained members."""
        if encoding not in ("", "identity", "gzip", "deflate"):
            raise self.refusal()
        decoder = None
        if encoding in ("gzip", "deflate"):
            decoder = zlib.decompressobj(zlib.MAX_WBITS + (16 if encoding == "gzip" else 0))
        result = bytearray()
        try:
            async for chunk in chunks:
                self.received += len(chunk)
                if self.received > self.maximum:
                    if decoder is None:
                        self.expanded = self.received
                    raise self.refusal()
                data = (
                    chunk
                    if decoder is None
                    else decoder.decompress(chunk, self.maximum - self.expanded + 1)
                )
                self.expanded += len(data)
                if self.overflow or (
                    decoder is not None and (decoder.unused_data or decoder.unconsumed_tail)
                ):
                    raise self.refusal()
                result.extend(data)
        except zlib.error:
            raise self.refusal() from None
        if decoder is not None and not decoder.eof:
            raise self.refusal()
        return bytes(result)
