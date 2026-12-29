"""Reconcile selected PDF positions with a parser's bounded omission inventory."""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.domain.parsed import DocumentSpan, ExternalLocation

if TYPE_CHECKING:
    from domain_kernel.sources.domain.parsed import EvidenceLocator


_INTERVAL = re.compile(r"pdf/pages/([1-9][0-9]*)-([1-9][0-9]*)")
_INDIVIDUAL_MARKERS = 1_000


@dataclass(frozen=True, slots=True, kw_only=True)
class PageOmissions:
    """Keep the rendered positions separate from the extent and finer-grained details."""

    locations: tuple[EvidenceLocator, ...]
    last_known_page: int
    details: tuple[EvidenceLocator, ...]


def page_omissions(
    *, selected: tuple[int, ...], reported: tuple[EvidenceLocator, ...]
) -> PageOmissions:
    """Account for every gap proved by physical page numbers, without assuming a tail.

    The selected set and last known position determine all excluded pages. Preserve
    more precise omissions in the identity too, independently of whether a reader
    rendered a whole page as one position or as part of a compact interval.
    """
    locations = list(reported)
    positions = [(page, page) for page in selected]
    details: list[EvidenceLocator] = []
    chosen = set(selected)
    for locator in reported:
        if isinstance(locator, DocumentSpan) and locator.page is not None:
            page = locator.page
            positions.append((page, page))
            if page not in chosen and locator == DocumentSpan(page=page, start=0, end=1):
                continue
        if isinstance(locator, ExternalLocation) and (match := _INTERVAL.fullmatch(locator.key)):
            first, last = int(match[1]), int(match[2])
            index = bisect_left(selected, first)
            if last < first or (index < len(selected) and selected[index] <= last):
                raise SourceReadError(message="Keep omitted PDF intervals outside the selection.")
            positions.append((first, last))
            continue
        details.append(locator)

    through = 0
    remaining = _INDIVIDUAL_MARKERS
    for first, last in sorted(positions):
        gap = first - through - 1
        if gap > remaining:
            locations.append(ExternalLocation(key=f"pdf/pages/{through + 1}-{first - 1}"))
        elif gap > 0:
            locations.extend(
                DocumentSpan(page=page, start=0, end=1) for page in range(through + 1, first)
            )
            remaining -= gap
        through = max(through, last)
    return PageOmissions(
        locations=tuple(locations), last_known_page=through, details=tuple(details)
    )
