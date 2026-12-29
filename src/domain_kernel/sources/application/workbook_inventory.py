"""Bind original workbook sheet names to the checked local worksheet parts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.domain.bounds import check_bound
from domain_kernel.sources.domain.table_selection import TableSelection
from domain_kernel.sources.domain.worksheet import WorksheetExtent

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from domain_kernel.sources.domain.models import ProcessingLimits


_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main|"
_RELATION = "http://schemas.openxmlformats.org/officeDocument/2006/relationships|id"
_INVALID = "Supply named worksheets with distinct parts and an existing selected header."


@dataclass(slots=True, kw_only=True)
class WorkbookInventory:
    """Collect only sheet bindings and dimensions during the required XML pass."""

    limits: ProcessingLimits
    _names: dict[str, str] = field(default_factory=dict, init=False)
    _parts: dict[str, str] = field(default_factory=dict, init=False)
    _extents: dict[str, WorksheetExtent] = field(default_factory=dict, init=False)
    _cells: int = field(default=0, init=False)

    def bind(self, *, attributes: Mapping[str, str], target: str) -> None:
        """Track a workbook relationship only after its local target was verified."""
        key = attributes.get("Id")
        if not key or key in self._parts:
            raise SourceReadError(message=_INVALID)
        self._parts[key] = target

    def observe(self, *, path: str, tag: str, attributes: Mapping[str, str]) -> None:
        """Keep worksheet names and extents independent of archive member order."""
        if path == "xl/workbook.xml" and tag == f"{_SHEET}sheet":
            name = attributes.get("name")
            binding = attributes.get(_RELATION)
            if not name or not binding or name in self._names:
                raise SourceReadError(message=_INVALID)
            self._names[name] = binding
        elif tag == f"{_SHEET}worksheet":
            if path in self._extents:
                raise SourceReadError(message=_INVALID)
            check_bound(
                path="processing.max_tables",
                observed=len(self._extents) + 1,
                maximum=self.limits.max_tables,
                message="Keep workbook sheets within configured limits.",
            )
            self._extents[path] = WorksheetExtent(
                previous_cells=self._cells, limit=self.limits.max_table_cells
            )
        elif path in self._extents:
            sheet = self._extents[path]
            if tag == f"{_SHEET}row":
                sheet.start_row(number=attributes.get("r"))
            elif tag == f"{_SHEET}c":
                sheet.add_cell(reference=attributes.get("r"))

    def finish_part(self, *, path: str) -> None:
        """Charge even a completely empty worksheet to the cumulative budget."""
        if path in self._extents:
            self._cells += self._extents[path].cells
            check_bound(
                path="processing.max_table_cells",
                observed=self._cells,
                maximum=self.limits.max_table_cells,
                message="Keep Excel cells within configured limits.",
            )

    def selection(self, *, sheets: Sequence[str] | None, header: int) -> dict[str, TableSelection]:
        """Resolve the requested names to measured grids without opening a second workbook."""
        selected = set(self._names if sheets is None else sheets)
        if not selected or not selected.issubset(self._names):
            raise SourceReadError(message=_INVALID)
        accounted: set[str] = set()
        result: dict[str, TableSelection] = {}
        for name, binding in self._names.items():
            path = self._parts.get(binding)
            if path is None or path not in self._extents or path in accounted:
                raise SourceReadError(message=_INVALID)
            accounted.add(path)
            sheet = self._extents[path]
            if name in selected and header > sheet.height:
                raise SourceReadError(message=_INVALID)
            result[name] = TableSelection(
                width=sheet.width, height=sheet.height, header=header if name in selected else None
            )
        if accounted != self._extents.keys():
            raise SourceReadError(message=_INVALID)
        return result
