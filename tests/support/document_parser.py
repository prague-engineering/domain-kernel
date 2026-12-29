"""Controlled importable extension for exercising the public document API."""

from __future__ import annotations

from typing import TYPE_CHECKING

import domain_kernel as dk

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


class TextParser:
    """An importable extension backed only by the submitted stream."""

    parser_id: str = "fixture-prose"
    parser_version: str = "1"
    counter: Path | None = None

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText]:
        """Return the single marked paragraph."""
        assert isinstance(descriptor, dk.Document)
        assert descriptor.kind is dk.DocumentFormat.MD
        assert content.byte_length <= limits.max_source_bytes
        if self.counter is not None:
            with self.counter.open("a", encoding="utf-8") as journal:
                _ = journal.write(self.parser_version + "\n")
        text = content.stream.read().decode()
        yield dk.ParsedText(text=text, locator=dk.DocumentSpan(start=0, end=len(text)))
