"""Measure normalized content independently of citation and storage framing."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import chain
from typing import TYPE_CHECKING

from domain_kernel.sources.domain.bounds import check_bound
from domain_kernel.sources.domain.errors.source_revision_mismatch_error import (
    SourceRevisionMismatchError,
)
from domain_kernel.sources.domain.parsed import DocumentSpan, ParsedTable, ParsedText

if TYPE_CHECKING:
    from collections.abc import Iterable

    from domain_kernel.sources.domain.models import ProcessingLimits
    from domain_kernel.sources.domain.parsed import ParsedPart


@dataclass(slots=True, kw_only=True)
class NormalizedBudget:
    """Count material produced at one conversion boundary, including discarded pages."""

    limits: ProcessingLimits
    _expanded: int = field(default=0, init=False)
    _cells: int = field(default=0, init=False)
    _tables: int = field(default=0, init=False)

    def text(self, *, value: str) -> None:
        """Count UTF-8 bytes without allocating a second copy of the input."""
        for offset in range(0, len(value), 8192):
            self._expanded += len(value[offset : offset + 8192].encode())
            check_bound(
                path="processing.max_expanded_bytes",
                observed=self._expanded,
                maximum=self.limits.max_expanded_bytes,
                message="Keep expanded content within the configured limit.",
            )

    def check_shape(self, *, cells: int, new_table: bool = True) -> None:
        """Check the minimum extent before materializing a provider grid."""
        check_bound(
            path="processing.max_tables",
            observed=self._tables + int(new_table),
            maximum=self.limits.max_tables,
            message="Keep parsed tables within configured limits.",
        )
        check_bound(
            path="processing.max_table_cells",
            observed=self._cells + cells,
            maximum=self.limits.max_table_cells,
            message="Keep parsed cells within configured limits.",
        )

    def table(self, *, value: ParsedTable, header: bool = True) -> None:
        """Count each table and its header once, including empty cells in its extent."""
        cells = (len(value.rows) + int(header)) * len(value.columns)
        self.check_shape(cells=cells, new_table=header)
        self._cells += cells
        if header:
            self._tables += 1
            for heading in value.columns:
                self.text(value=heading)
        for row in value.rows:
            for cell in row:
                if isinstance(cell, str):
                    self.text(value=cell)


def check_part_pages(*, part: ParsedPart, limits: ProcessingLimits) -> None:
    """Bound the physical position of the part as well as any cited rows."""
    rows = part.row_locators if isinstance(part, ParsedTable) else ()
    for locator in chain((part.locator,), rows):
        if isinstance(locator, DocumentSpan) and locator.page is not None:
            check_bound(
                path="processing.max_pages",
                maximum=limits.max_pages,
                observed=locator.page,
                message="Use parsed page locators within the configured limit.",
            )


def check_retained_expansion(*, parts: Iterable[ParsedPart], limits: ProcessingLimits) -> None:
    """A retained row repeats its parent's columns. Charge them once per named table."""
    budget = NormalizedBudget(limits=limits)
    tables: set[str] = set()
    for part in parts:
        check_part_pages(part=part, limits=limits)
        if isinstance(part, ParsedText):
            budget.text(value=part.text)
        elif isinstance(part, ParsedTable):
            budget.table(value=part, header=part.name not in tables)
            tables.add(part.name)
        else:
            raise SourceRevisionMismatchError
