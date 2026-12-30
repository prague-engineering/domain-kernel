"""Reconcile a parser's table coverage with the selected source rectangles."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.domain.coverage import CoverageStatus
from domain_kernel.sources.domain.coverage_regions import cell_bounds
from domain_kernel.sources.domain.parsed import CellRange

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from domain_kernel.sources.domain.coverage import CoverageUnit
    from domain_kernel.sources.domain.parsed import EvidenceLocator, ParsedTable


_INVALID = "Match the selected worksheets, header, records and omitted cells exactly."
type _Rows = tuple[int, int, int, CoverageStatus]


@dataclass(frozen=True, slots=True, kw_only=True)
class TableSelection:
    """A physical input extent with no header selected on excluded sheets."""

    width: int
    height: int
    header: int | None
    preamble_widths: tuple[int, ...] = ()

    def require_table(self, *, table: ParsedTable, area: CellRange) -> None:
        """Check the selected header and the full width before considering citations."""
        left, top, right, bottom = cell_bounds(locator=area)
        if left != 1 or top != self.header or right != self.width or bottom > self.height:
            raise SourceReadError(message=_INVALID)
        if not table.rows and top != bottom:
            raise SourceReadError(message=_INVALID)

    def _require_width(self, *, start: int, stop: int, width: int) -> None:
        if self.preamble_widths and stop <= len(self.preamble_widths):
            if any(self.preamble_widths[n] != width for n in range(start - 1, stop)):
                raise SourceReadError(message=_INVALID)
        elif width != self.width:
            raise SourceReadError(message=_INVALID)

    def require_coverage(self, *, groups: list[_Rows], table: ParsedTable | None) -> None:
        """Walk contiguous groups, charging the header once and preserving blank rows."""
        position = 1
        for start, stop, width, status in sorted(groups):
            if position == self.header and table is not None and table.rows:
                position += 1
            if position != start or stop > self.height:
                raise SourceReadError(message=_INVALID)
            if self.header is None or start < self.header:
                if status is not CoverageStatus.OMITTED or (
                    self.header is not None and stop >= self.header
                ):
                    raise SourceReadError(message=_INVALID)
            elif status is CoverageStatus.OMITTED or (
                start == self.header and table is not None and status is not CoverageStatus.EMPTY
            ):
                raise SourceReadError(message=_INVALID)
            self._require_width(start=start, stop=stop, width=width)
            position = stop + 1
        if position != self.height + 1:
            raise SourceReadError(message=_INVALID)


def require_table_selection(
    *,
    selection: Mapping[str, TableSelection],
    tables: Sequence[ParsedTable],
    coverage: Sequence[CoverageUnit],
    omitted: Sequence[EvidenceLocator],
) -> None:
    """Reject missing, broader or unanchored output before assigning a processing identity."""
    by_sheet: dict[str, ParsedTable] = {}
    for table in tables:
        area = table.locator
        if not isinstance(area, CellRange) or area.sheet not in selection or area.sheet in by_sheet:
            raise SourceReadError(message=_INVALID)
        selection[area.sheet].require_table(table=table, area=area)
        by_sheet[area.sheet] = table

    groups: dict[str, list[_Rows]] = defaultdict(list)

    def record(*, locator: EvidenceLocator, status: CoverageStatus) -> None:
        if not isinstance(locator, CellRange) or locator.sheet not in selection:
            raise SourceReadError(message=_INVALID)
        left, top, right, bottom = cell_bounds(locator=locator)
        if left != 1:
            raise SourceReadError(message=_INVALID)
        groups[locator.sheet].append((top, bottom, right, status))

    for unit in coverage:
        record(locator=unit.locator, status=unit.status)
    for locator in omitted:
        record(locator=locator, status=CoverageStatus.OMITTED)
    for sheet, extent in selection.items():
        extent.require_coverage(groups=groups[sheet], table=by_sheet.get(sheet))
