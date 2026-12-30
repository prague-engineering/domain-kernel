"""Controlled importable extension for exercising the public document API."""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass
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


def office_input(*, inputs: Path, excel: bool, revised: bool = False) -> dk.Excel | dk.Word:
    """Replace the marked amount without changing the address or the Office profile."""
    # Detached adapter tests use TextParser without the checkout's Office fixtures.
    from development.public_api import document_ledger as ledger  # noqa: PLC0415

    if excel:
        rows = (*ledger.ROWS[:2], ("B", "€480"), ledger.ROWS[3]) if revised else ledger.ROWS
        _ = (inputs / "orders.xlsx").write_bytes(ledger.order_xlsx(rows=rows))
        return dk.Excel(path="orders.xlsx")
    content = ledger.order_docx(text="Order total €480" if revised else ledger.DUPLICATE)
    _ = (inputs / "orders.docx").write_bytes(content)
    return dk.Word(path="orders.docx")


@dataclass(frozen=True, kw_only=True)
class ObservedOfficeParser:
    """Count native conversions and optionally pause after their first actual output."""

    counter: Path
    parser_version: str
    parser_id: str = "observed-office"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.ParsedText | dk.ParsedTable | dk.CoverageUnit]:
        """Run the same hierarchical parser used by the installed consumer."""
        parser = dk.DoclingParser.for_discovery(chunking="hierarchical")
        with self.counter.open("a", encoding="utf-8") as journal:
            _ = journal.write(self.parser_version + "\n")
        for part in parser.parse(content=content, descriptor=descriptor, limits=limits):
            yield part
            if (self.counter.parent / "hold").exists():
                scratch = tempfile.gettempdir()
                _ = (self.counter.parent / "active").write_text(f"{os.getpid()}|{scratch}")
                time.sleep(120)
                raise AssertionError("The host should have stopped the parser.")
