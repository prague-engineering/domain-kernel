"""Validate physical cell ownership independently of a locator's A1 spelling."""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.domain.coverage_regions import cell_bounds, require_disjoint_cells
from domain_kernel.sources.domain.parsed import CellRange, ParsedTable

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from domain_kernel.sources.domain.parsed import ParsedPart


_INVALID = "Supply distinct single-row coordinates within the table and its column width."


def _claims(*, table: ParsedTable) -> Iterator[CellRange]:
    """Reserve a parent rectangle once, or individual rows under an opaque parent."""
    width = len(table.columns)
    parent = table.locator
    if not isinstance(parent, CellRange):
        for row in table.row_locators:
            if isinstance(row, CellRange):
                left, top, right, bottom = cell_bounds(locator=row)
                if top != bottom or right - left + 1 != width:
                    raise SourceReadError(message=_INVALID)
                yield row
        return

    left, top, right, bottom = cell_bounds(locator=parent)
    if right - left + 1 != width or bottom - top + 1 < len(table.rows):
        raise SourceReadError(message=_INVALID)
    occupied: set[int] = set()
    for row in table.row_locators:
        if not isinstance(row, CellRange) or row.sheet != parent.sheet:
            raise SourceReadError(message=_INVALID)
        start, first, stop, last = cell_bounds(locator=row)
        if (
            start != left
            or stop != right
            or first != last
            or not top <= first <= bottom
            or first in occupied
            or top == bottom
        ):
            raise SourceReadError(message=_INVALID)
        occupied.add(first)
    yield parent


def _cell_claims(*, parts: Iterable[ParsedPart]) -> Iterator[CellRange]:
    for part in parts:
        if isinstance(part, ParsedTable):
            yield from _claims(table=part)
        elif isinstance(part.locator, CellRange):
            _ = cell_bounds(locator=part.locator)
            yield part.locator


def require_table_coordinates(*, parts: Iterable[ParsedPart]) -> None:
    """Check all cell claims before issuing document evidence, without expanding gaps."""
    require_disjoint_cells(locations=_cell_claims(parts=parts))
