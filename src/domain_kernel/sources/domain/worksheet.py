"""Count the physical rectangle visited by a spreadsheet reader without filling gaps."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from domain_kernel.sources.domain.bounds import MAX_COLUMNS, XLSX_ROWS, check_bound

_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")


@dataclass(slots=True, kw_only=True)
class WorksheetExtent:
    """Track ascending workbook positions, including sparse and implicit addresses."""

    previous_cells: int
    limit: int
    _row: int = field(default=0, init=False)
    _column: int = field(default=0, init=False)
    width: int = field(default=1, init=False)

    @property
    def height(self) -> int:
        """An empty sheet still occupies its first row and column."""
        return max(1, self._row)

    @property
    def cells(self) -> int:
        """Charge skipped rows and columns within the observed extent."""
        return self.height * self.width

    def start_row(self, *, number: str | None) -> None:
        """Advance to a declared row or the next implicit position."""
        row = self._row + 1 if number is None else int(number)
        if row <= self._row:
            raise ValueError("Use ascending Excel row coordinates.")
        check_bound(
            path="format.max_rows",
            observed=row,
            maximum=XLSX_ROWS,
            message="Keep Excel row coordinates within worksheet limits.",
        )
        self._row = row
        self._column = 0
        self._check_cells()

    def add_cell(self, *, reference: str | None) -> None:
        """Check that the cell belongs to this row and follows the previous column."""
        column = self._column + 1
        if reference is not None:
            match = _CELL.fullmatch(reference)
            if match is None or int(match[2]) != self._row:
                raise ValueError("Use valid and consistent Excel cell coordinates.")
            column = 0
            for letter in match[1]:
                column = column * 26 + ord(letter) - ord("A") + 1
        if not self._row or column <= self._column:
            raise ValueError("Use ascending Excel column coordinates within a row.")
        check_bound(
            path="format.max_columns",
            observed=column,
            maximum=MAX_COLUMNS,
            message="Keep Excel columns within worksheet limits.",
        )
        self._column = column
        self.width = max(self.width, column)
        self._check_cells()

    def _check_cells(self) -> None:
        check_bound(
            path="processing.max_table_cells",
            observed=self.previous_cells + self.cells,
            maximum=self.limit,
            message="Keep Excel cells within the configured worksheet limit.",
        )
