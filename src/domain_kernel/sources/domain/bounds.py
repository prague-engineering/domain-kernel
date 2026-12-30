"""Bind observed resource refusals to the caller's captured limit facts."""

from __future__ import annotations

import sys
from dataclasses import replace
from typing import TYPE_CHECKING

from domain_kernel.limits import LimitConstraint, LimitOrigin, LimitRecord, LimitReport, LimitState
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.sources.domain.document_formats import DocumentFormat

if TYPE_CHECKING:
    from collections.abc import Iterator

ARCHIVE_ENTRIES = 10_000
DOCX_TOTAL_BYTES = 512 * 1024 * 1024
DOCX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_REPLY_BYTES = 512 * 1024 * 1024
SECTION_CHARACTERS = 512
MAX_COLUMNS = 16_384
XLSX_ROWS = 1_048_576
CSV_FIELD_CHARACTERS = 2**31 - 1
TIMEOUT_PATH = "processing.parse_timeout_seconds"


def read_size(*, extent: int, maximum: int) -> int:
    """Probe one byte past the declared extent or budget within platform read sizes."""
    return min(sys.maxsize, min(max(0, extent), maximum) + 1)


def _restrictions(*, kind: DocumentFormat | None) -> Iterator[tuple[str, int, str]]:
    yield "parser.max_result_bytes", MAX_REPLY_BYTES, "bytes"
    yield "format.max_section_characters", SECTION_CHARACTERS, "characters"
    if kind in (DocumentFormat.DOCX, DocumentFormat.XLSX):
        yield "format.max_archive_entries", ARCHIVE_ENTRIES, "count"
    if kind is DocumentFormat.DOCX:
        yield "format.max_member_bytes", DOCX_MEMBER_BYTES, "bytes"
    if kind in (DocumentFormat.XLSX, DocumentFormat.CSV):
        yield "format.max_columns", MAX_COLUMNS, "count"
    if kind is DocumentFormat.XLSX:
        yield "format.max_rows", XLSX_ROWS, "count"
    if kind is DocumentFormat.CSV:
        yield "format.max_field_characters", CSV_FIELD_CHARACTERS, "characters"


def supplied_limits(*, limits: LimitReport) -> LimitReport:
    """Keep the configured timer visible when a host payload needs no reader or parser."""
    inactive = LimitConstraint(path=TIMEOUT_PATH, value=None, state=LimitState.INAPPLICABLE)
    return LimitReport(
        records=tuple(
            replace(item, constraints=(inactive,)) if item.path == TIMEOUT_PATH else item
            for item in limits
            if not item.path.startswith("reader.")
        )
    )


def applied_limits(
    *,
    limits: LimitReport,
    kind: DocumentFormat | None,
    parser_timeout: int | None,
) -> LimitReport:
    """Keep distinct dimensions separate and intersect ceilings only for like units."""
    bounds: dict[str, LimitConstraint] = {}
    if parser_timeout is not None:
        bounds[TIMEOUT_PATH] = LimitConstraint(
            path="parser.parse_timeout_seconds", value=parser_timeout
        )
    if kind is DocumentFormat.DOCX:
        bounds["processing.max_expanded_bytes"] = LimitConstraint(
            path="format.docx.max_total_bytes",
            value=DOCX_TOTAL_BYTES,
        )
    operation = limits[TIMEOUT_PATH].operation
    records = [
        replace(item, constraints=(*item.constraints, bounds[item.path]))
        if item.path in bounds
        else item
        for item in limits
    ]
    records.extend(
        LimitRecord(
            path=path,
            unit=unit,
            operation=operation,
            configured=value,
            origin=LimitOrigin.FORMAT if path.startswith("format.") else LimitOrigin.PARSER,
            constraints=(LimitConstraint(path=path, value=value),),
        )
        for path, value, unit in _restrictions(kind=kind)
    )
    host = "host.parse_timeout_seconds"
    records.append(
        LimitRecord(
            path=host,
            unit="seconds",
            operation=operation,
            configured=None,
            origin=LimitOrigin.HOST,
            constraints=(LimitConstraint(path=host, value=None, state=LimitState.UNKNOWN),),
        )
    )
    return LimitReport(records=tuple(records))


class BoundExceededError(ResourceLimitError):
    """Report one observed dimension from a reader or parser without configuration I/O."""

    path: str

    def __init__(self, *, path: str, observed: float | None, message: str) -> None:
        """Attach the stable setting path before returning across an adapter boundary."""
        self.path = path
        super().__init__(message=message, observed=observed)

    def reported(self, *, limits: LimitReport) -> ResourceLimitError:
        """Keep measured values and the original source of the controlling setting."""
        # A registered parser can report a narrower constraint by its own name.
        # Only the host's applicable records may supply a limit and its remedy.
        record = next(
            (
                limit
                for limit in limits
                if limit.path == self.path or any(c.path == self.path for c in limit.constraints)
            ),
            None,
        )
        return ResourceLimitError(message=str(self), limit=record, observed=self.observed)


def check_bound(*, path: str, observed: int, maximum: int, message: str) -> None:
    """Apply one inclusive bound without discarding the observed amount."""
    if observed > maximum:
        raise BoundExceededError(path=path, observed=observed, message=message)
