"""Verify page coverage and capture identity across equivalent parser reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

import domain_kernel as dk
from domain_kernel.sources.application.document_parsing import (
    DocumentJob,
    NormalizedFile,
    normalize_document,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@dataclass(frozen=True, kw_only=True)
class _PageInventory:
    total: int
    extra: dk.DocumentSpan | dk.ExternalLocation | None = None
    parser_id: str = "positions"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.CoverageUnit | dk.ParsedText]:
        assert isinstance(descriptor, dk.PDF)
        assert content.stream.read() == b"recorded"
        selected = descriptor.selected_pages(max_pages=limits.max_pages)
        assert selected
        for page in selected:
            yield dk.ParsedText(text="A", locator=dk.DocumentSpan(page=page, start=0, end=1))
        if self.extra is not None:
            yield dk.CoverageUnit(locator=self.extra, status=dk.CoverageStatus.OMITTED)
        # The reader returns only the selected spans and a known trailing inventory.
        for page in range(selected[-1] + 1, limits.max_pages + 1):
            yield dk.CoverageUnit(
                locator=dk.DocumentSpan(page=page, start=0, end=1),
                status=dk.CoverageStatus.OMITTED,
            )
        if limits.max_pages < self.total:
            yield dk.CoverageUnit(
                locator=dk.ExternalLocation(key=f"pdf/pages/{limits.max_pages + 1}-{self.total}"),
                status=dk.CoverageStatus.OMITTED,
            )


def _normalize(
    *,
    pages: set[int],
    total: int,
    cap: int,
    extra: dk.DocumentSpan | dk.ExternalLocation | None = None,
) -> NormalizedFile:
    return _capture(
        descriptor=dk.PDF(path="orders.pdf", pages=sorted(pages)),
        parser=_PageInventory(total=total, extra=extra),
        cap=cap,
    )


def _capture(*, descriptor: dk.FileDescriptor, parser: dk.FormatParser, cap: int) -> NormalizedFile:
    original = b"recorded"
    assert isinstance(descriptor.path, str)
    digest = "sha256:" + sha256(original).hexdigest()
    origin = dk.FileOrigin(
        reader="inputs",
        provider_scope="local",
        location=descriptor.path,
        acquired_at=datetime(2026, 12, 1, tzinfo=UTC),
        provider_version=None,
    )
    job = DocumentJob(
        parser=parser,
        descriptor=descriptor,
        limits=dk.ProcessingLimits(
            max_source_bytes=100, max_expanded_bytes=100, max_pages=cap, max_concurrent_sources=1
        ),
        revision=dk.SourceRevision(
            project_id=dk.ProjectId("p"),
            source_id=dk.SourceId("s"),
            revision_id=dk.SourceRevisionId(digest),
            byte_length=len(original),
            origin=origin,
        ),
        origin=origin,
        digest=dk.ContentHash(digest),
        implementation=(parser.parser_id, parser.parser_version),
    )
    return normalize_document(job=job, content=original)


@given(
    pages=st.sets(st.integers(min_value=1, max_value=20), min_size=1),
    visible=st.integers(min_value=0, max_value=5),
    compact=st.integers(min_value=1, max_value=5),
)
@settings(max_examples=40)
@example(pages={1}, visible=0, compact=1)
def test_equivalent_omissions_keep_identity_but_a_different_inventory_changes_it(
    pages: set[int], visible: int, compact: int
) -> None:
    cap = max(pages) + visible
    total = cap + compact
    bounded = _normalize(pages=pages, total=total, cap=cap)
    expanded = _normalize(pages=pages, total=total, cap=total)
    different = _normalize(pages=pages, total=total + 1, cap=cap)
    assert bounded.selected_pages == expanded.selected_pages == tuple(sorted(pages))
    assert bounded.profile.processing == expanded.profile.processing
    assert different.profile.processing != bounded.profile.processing
    assert bounded.evidence == expanded.evidence
    assert bounded.normalized_digest == expanded.normalized_digest
    expected = set(range(1, total + 1)) - pages
    assert len(expanded.omitted) == len(expected)
    assert set(expanded.omitted) == {dk.DocumentSpan(page=p, start=0, end=1) for p in expected}
    assert dk.ExternalLocation(key=f"pdf/pages/{cap + 1}-{total}") in bounded.omitted


def test_large_sparse_selection_reports_one_interval_for_a_known_gap() -> None:
    last = 100_001
    result = _normalize(pages={last}, total=last, cap=last)
    assert result.selected_pages == (last,)
    assert result.omitted == (dk.ExternalLocation(key="pdf/pages/1-100000"),)


@pytest.mark.parametrize("interval", ["3-2", "3-4", "1-5"])
def test_invalid_or_overlapping_whole_page_omissions_are_refused(interval: str) -> None:
    with pytest.raises(dk.SourceReadError):
        _ = _normalize(
            pages={2, 4}, total=4, cap=4, extra=dk.ExternalLocation(key=f"pdf/pages/{interval}")
        )


def test_detailed_gap_is_preserved_once_and_changes_identity() -> None:
    gap = dk.DocumentSpan(page=2, section="Notes", start=1, end=6)
    implied = _normalize(pages={1, 3}, total=3, cap=3)
    detailed = _normalize(pages={1, 3}, total=3, cap=3, extra=gap)
    assert detailed.omitted == (gap,)
    assert detailed.profile.processing != implied.profile.processing


@dataclass(frozen=True, kw_only=True)
class _Portions:
    markers: tuple[dk.CoverageUnit, ...]
    parser_id: str = "portions"
    parser_version: str = "1"

    def parse(
        self,
        *,
        content: dk.AcquiredSource,
        descriptor: dk.FileDescriptor,
        limits: dk.ProcessingLimits,
    ) -> Iterator[dk.CoverageUnit | dk.ParsedText]:
        assert isinstance(descriptor, dk.Document)
        assert content.byte_length <= limits.max_source_bytes
        yield dk.ParsedText(
            text="€420", locator=dk.DocumentSpan(page=2, section="Order", start=3, end=7)
        )
        yield from self.markers


def _check(*, markers: tuple[dk.CoverageUnit, ...], refuse: bool) -> None:
    def parse() -> NormalizedFile:
        return _capture(
            descriptor=dk.Document(kind=dk.DocumentFormat.MD, path="inputs.md"),
            parser=_Portions(markers=markers),
            cap=10,
        )

    if refuse:
        with pytest.raises(dk.SourceReadError):
            _ = parse()
    else:
        (citation,) = parse().evidence
        assert citation.locator == dk.DocumentSpan(page=2, section="Order", start=3, end=7)


@pytest.mark.parametrize(
    ("other", "refuse"),
    [
        (dk.DocumentSpan(page=2, section="Order", start=0, end=3), False),
        (dk.DocumentSpan(page=2, section="Order", start=7, end=8), False),
        (dk.DocumentSpan(page=2, section="Other", start=4, end=6), False),
        (dk.DocumentSpan(page=3, section="Order", start=4, end=6), False),
        (dk.DocumentSpan(page=2, section="Order", start=2, end=4), True),
        (dk.DocumentSpan(page=2, section="Order", start=6, end=9), True),
        (dk.DocumentSpan(page=2, section="Order", start=0, end=9), True),
        (dk.DocumentSpan(page=2, section="Order", start=4, end=6), True),
    ],
)
def test_text_coverage_uses_half_open_intervals_in_each_page_and_section(
    other: dk.DocumentSpan, *, refuse: bool
) -> None:
    for status in dk.CoverageStatus:
        if status is not dk.CoverageStatus.PROCESSED:
            _check(markers=(dk.CoverageUnit(locator=other, status=status),), refuse=refuse)


type _Area = tuple[str, int, int, int, int, dk.CoverageStatus]
_COLUMNS = ("Y", "Z", "AA", "AB", "AC")
_UNAVAILABLE = (dk.CoverageStatus.EMPTY, dk.CoverageStatus.UNREADABLE, dk.CoverageStatus.OMITTED)
_COLUMN = st.integers(min_value=0, max_value=len(_COLUMNS) - 1)
_ROW = st.integers(min_value=8, max_value=12)


@given(
    areas=st.lists(
        st.tuples(
            st.sampled_from(("A", "B")),
            _COLUMN,
            _COLUMN,
            _ROW,
            _ROW,
            st.sampled_from(_UNAVAILABLE),
        ),
        min_size=1,
        max_size=9,
    )
)
@settings(max_examples=100)
@example(
    areas=[
        ("A", 0, 3, 8, 11, dk.CoverageStatus.EMPTY),
        ("A", 3, 4, 11, 12, dk.CoverageStatus.OMITTED),
    ]
)
@example(
    areas=[
        ("A", 1, 2, 8, 8, dk.CoverageStatus.EMPTY),
        ("A", 1, 2, 8, 8, dk.CoverageStatus.UNREADABLE),
    ]
)
def test_cell_dispositions_match_a_small_grid_oracle(areas: list[_Area]) -> None:
    markers: list[dk.CoverageUnit] = []
    observed: dict[tuple[str, int, int], set[dk.CoverageStatus]] = {}
    for index, (sheet, x, other_x, y, other_y, status) in enumerate(areas):
        left, right = sorted((x, other_x))
        top, bottom = sorted((y, other_y))
        for row in range(top, bottom + 1):
            for column in range(left, right + 1):
                observed.setdefault((sheet, row, column), set()).add(status)
        prefix = "$" if index % 2 else ""
        start = f"{prefix}{_COLUMNS[left]}{prefix}{top}"
        end = f"{prefix}{_COLUMNS[right]}{prefix}{bottom}"
        locator = dk.CellRange(sheet=sheet, cells=start if start == end else f"{start}:{end}")
        markers.append(dk.CoverageUnit(locator=locator, status=status))
    conflict = any(len(statuses) > 1 for statuses in observed.values())
    _check(markers=tuple(markers), refuse=conflict)


def test_large_rectangles_are_checked_at_their_boundaries() -> None:
    empty = dk.CoverageUnit(
        locator=dk.CellRange(sheet="A", cells="A1:XFC1048576"), status=dk.CoverageStatus.EMPTY
    )
    for column in ("XFC", "XFD"):
        skipped = dk.CoverageUnit(
            locator=dk.CellRange(sheet="A", cells=f"{column}1:{column}1048576"),
            status=dk.CoverageStatus.OMITTED,
        )
        _check(markers=(empty, skipped), refuse=column == "XFC")
