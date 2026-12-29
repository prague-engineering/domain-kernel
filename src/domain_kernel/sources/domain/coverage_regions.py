"""Keep contradictory coverage out of a normalized document without expanding its ranges."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import chain
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.domain.coverage import CoverageStatus
from domain_kernel.sources.domain.parsed import (
    CellRange,
    DocumentSpan,
    ExternalLocation,
    cell_corners,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from domain_kernel.sources.domain.coverage import CoverageUnit
    from domain_kernel.sources.domain.parsed import EvidenceLocator


_CONFLICT = "Require distinct locations and consistent document coverage."
type _Span = tuple[int, int, CoverageStatus]
type _SheetEntry = tuple[CellRange, CoverageStatus]


def _check_spans(*, spans: list[_Span]) -> None:
    """Within a page and section, touching half-open spans have no shared character."""
    end = 0
    current = None
    for start, stop, status in sorted(spans):
        if start < end and status is not current:
            raise SourceReadError(message=_CONFLICT)
        end = max(end, stop)
        current = status


@dataclass(slots=True, kw_only=True)
class _ColumnCounts:
    """Sparse Fenwick tree of active endpoints, logarithmic in the last column."""

    last: int
    _counts: dict[int, int] = field(default_factory=dict, init=False)

    def adjust(self, *, column: int, delta: int) -> None:
        while column <= self.last:
            self._counts[column] = self._counts.get(column, 0) + delta
            column += column & -column

    def through(self, *, column: int) -> int:
        total = 0
        while column:
            total += self._counts.get(column, 0)
            column &= column - 1
        return total


def cell_bounds(*, locator: CellRange) -> tuple[int, int, int, int]:
    """Return the inclusive left, top, right and bottom of an ordered cell range."""
    try:
        (left, first_row), (right, last_row) = cell_corners(locator=locator)
        top, bottom = int(first_row), int(last_row)
    except ValueError:
        raise SourceReadError(message="Supply supported cell coordinates.") from None
    if left > right or top > bottom:
        raise SourceReadError(message="Use ordered row and column coordinates.")
    return left, top, right, bottom


def require_disjoint_cells(*, locations: Iterable[CellRange]) -> None:
    """Prevent separate records or tables from owning the same physical cell."""
    sheets: dict[str, list[_SheetEntry]] = defaultdict(list)
    for locator in locations:
        sheets[locator.sheet].append((locator, CoverageStatus.PROCESSED))
    for entries in sheets.values():
        if len(entries) > 1:
            _check_sheet(entries=entries, distinct=True)


def _check_sheet(*, entries: list[_SheetEntry], distinct: bool = False) -> None:
    """Sweep row boundaries, removing closed ranges before adding the next row."""
    if not distinct and len({status for _, status in entries}) == 1:
        return
    events: list[tuple[int, int, int, int, CoverageStatus]] = []
    last = 0
    for locator, status in entries:
        left, top, right, bottom = cell_bounds(locator=locator)
        last = max(last, right)
        events.append((top, 1, left, right, status))
        events.append((bottom + 1, -1, left, right, status))
    active: dict[CoverageStatus, tuple[_ColumnCounts, _ColumnCounts]] = {}
    for _, delta, left, right, status in sorted(events):
        if delta > 0:
            # Starts through the right edge minus ends before the left edge counts
            # every active rectangle sharing at least one column, including aliases.
            for other, (starts, ends) in active.items():
                if (distinct or other is not status) and starts.through(
                    column=right
                ) > ends.through(column=left - 1):
                    raise SourceReadError(message=_CONFLICT)
        if status not in active:
            active[status] = (_ColumnCounts(last=last), _ColumnCounts(last=last))
        starts, ends = active[status]
        starts.adjust(column=left, delta=delta)
        ends.adjust(column=right, delta=delta)


def require_consistent_coverage(
    *,
    coverage: Sequence[CoverageUnit],
    omitted: Sequence[EvidenceLocator],
    evidence: Sequence[EvidenceLocator],
) -> None:
    """Require a witness for every processed location and one status per position."""
    available = set(evidence)
    if not coverage or len(available) != len(evidence):
        raise SourceReadError(message=_CONFLICT)
    hidden: list[tuple[EvidenceLocator, CoverageStatus]] = []
    for unit in coverage:
        if unit.status is CoverageStatus.PROCESSED:
            if unit.locator not in available:
                raise SourceReadError(message=_CONFLICT)
        else:
            hidden.append((unit.locator, unit.status))
    hidden.extend((locator, CoverageStatus.OMITTED) for locator in omitted)
    if not hidden:
        return

    _check_regions(hidden=hidden, available=available)


def _check_regions(
    *, hidden: list[tuple[EvidenceLocator, CoverageStatus]], available: set[EvidenceLocator]
) -> None:
    # Only group evidence on sheets and axes that also carry a non-processed status.
    text: dict[tuple[int | None, str | None] | None, list[_Span]] = defaultdict(list)
    sheets: dict[str, list[_SheetEntry]] = defaultdict(list)
    opaque: dict[ExternalLocation, CoverageStatus] = {}
    visible = ((locator, CoverageStatus.PROCESSED) for locator in available)
    for locator, status in chain(hidden, visible):
        if isinstance(locator, CellRange):
            if status is not CoverageStatus.PROCESSED or locator.sheet in sheets:
                sheets[locator.sheet].append((locator, status))
        elif isinstance(locator, ExternalLocation):
            if opaque.setdefault(locator, status) is not status:
                raise SourceReadError(message=_CONFLICT)
        else:
            axis = (locator.page, locator.section) if isinstance(locator, DocumentSpan) else None
            if status is not CoverageStatus.PROCESSED or axis in text:
                text[axis].append((locator.start, locator.end, status))
    for spans in text.values():
        _check_spans(spans=spans)
    for entries in sheets.values():
        _check_sheet(entries=entries)
