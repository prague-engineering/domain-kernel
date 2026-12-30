"""Canonical capture bytes with stable wire tags independent of Python type names."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from domain_kernel.shared.canonical_json import CanonicalJson
from domain_kernel.shared.domain.codecs.decimal_text import DecimalText
from domain_kernel.shared.domain.value_objects.blank_node import BlankNode
from domain_kernel.shared.domain.value_objects.iri import Iri
from domain_kernel.sources.domain.bounds import check_bound
from domain_kernel.sources.domain.normalized_budget import check_part_pages
from domain_kernel.sources.domain.parsed import (
    DocumentSpan,
    ExternalLocation,
    ParsedGraph,
    ParsedTable,
    ParsedText,
    StatementSpan,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel.shared.domain.value_objects.rdf_literal import RdfLiteral
    from domain_kernel.shared.json_value import JsonValue
    from domain_kernel.sources.domain.models import ProcessingLimits
    from domain_kernel.sources.domain.parsed import (
        CellValue,
        EvidenceLocator,
        ParsedPart,
        ParsedPayload,
    )


def _locator(*, value: EvidenceLocator) -> JsonValue:
    if isinstance(value, ExternalLocation):
        return {"kind": "external", "key": value.key}
    if isinstance(value, DocumentSpan):
        return {
            "kind": "document_span",
            "start": value.start,
            "end": value.end,
            "page": value.page,
            "section": value.section,
        }
    if isinstance(value, StatementSpan):
        return {"kind": value.kind, "start": value.start, "end": value.end}
    return {"kind": "cells", "sheet": value.sheet, "cells": value.cells}


def _term(*, value: Iri | BlankNode | RdfLiteral | None) -> JsonValue:
    if value is None:
        return None
    if isinstance(value, Iri):
        return {"kind": "iri", "value": value.value}
    if isinstance(value, BlankNode):
        return {"kind": "blank_node", "id": value.id}
    return {
        "kind": "literal",
        "value": value.value,
        "language": value.language,
        "datatype": None if value.datatype is None else value.datatype.value,
    }


def cell_value(*, value: CellValue) -> JsonValue:
    """Represent a typed cell identically in a capture and its verified references."""
    if value is None or isinstance(value, (bool, int, str)):
        kind = {type(None): "null", bool: "boolean", int: "integer", str: "string"}[type(value)]
        return {"kind": kind, "value": value}
    if isinstance(value, float):
        return {"kind": "float", "value": value.hex()}
    if isinstance(value, datetime):
        return {"kind": "datetime", "value": value.astimezone(UTC).isoformat()}
    if isinstance(value, date):
        return {"kind": "date", "value": value.isoformat()}
    return {"kind": "decimal", "value": DecimalText.canonical_decimal_text(value=value)}


def table_body(*, table: ParsedTable) -> dict[str, JsonValue]:
    """Encode the coordinates and typed values separately from the table header."""
    return {
        "locator": _locator(value=table.locator),
        "rows": tuple(tuple(cell_value(value=cell) for cell in row) for row in table.rows),
        "row_locators": tuple(_locator(value=item) for item in table.row_locators),
    }


def part_value(*, part: ParsedPart) -> JsonValue:
    """Represent one exact supplied part using only its declared wire fields."""
    if isinstance(part, ParsedText):
        return {"kind": "text", "locator": _locator(value=part.locator), "text": part.text}
    if isinstance(part, ParsedTable):
        return {
            "kind": "table",
            "name": part.name,
            "columns": part.columns,
            **table_body(table=part),
        }
    return {
        "kind": "graph",
        "locator": _locator(value=part.locator),
        "statements": tuple(
            {
                "subject": _term(value=item.subject),
                "predicate": _term(value=item.predicate),
                "object": _term(value=item.object),
                "graph": _term(value=item.graph),
            }
            for item in part.statements
        ),
    }


def check_capture_size(*, size: int, limits: ProcessingLimits) -> None:
    """Apply both byte ceilings to the canonical host-supplied capture."""
    for path, maximum in (
        ("processing.max_source_bytes", limits.max_source_bytes),
        ("processing.max_expanded_bytes", limits.max_expanded_bytes),
    ):
        check_bound(
            path=path,
            maximum=maximum,
            observed=size,
            message="Supply a parsed capture within the configured byte limit.",
        )


def check_capture_parts(*, parts: Sequence[ParsedPart], limits: ProcessingLimits) -> None:
    """Bound a host capture or the portion authorized for exact evidence retrieval."""
    approximate_bytes = cells = tables = 0
    for part in parts:
        if isinstance(part, ParsedText):
            approximate_bytes += len(part.text)
        elif isinstance(part, ParsedGraph):
            approximate_bytes += len(part.statements)
        else:
            tables += 1
            cells += len(part.columns) * (1 + len(part.rows))
            check_bound(
                path="processing.max_tables",
                maximum=limits.max_tables,
                observed=tables,
                message="Supply fewer tables.",
            )
            check_bound(
                path="processing.max_table_cells",
                maximum=limits.max_table_cells,
                observed=cells,
                message="Supply fewer table cells.",
            )
            approximate_bytes += len(part.columns) * len(part.rows)
        check_capture_size(size=approximate_bytes, limits=limits)
        check_part_pages(part=part, limits=limits)


def canonical_capture(*, payload: ParsedPayload, limits: ProcessingLimits) -> bytes:
    """Hash normalized content independently of the time the host captured it."""
    check_capture_parts(parts=payload.parts, limits=limits)
    wire = capture_bytes(payload=payload)
    check_capture_size(size=len(wire), limits=limits)
    return wire


def capture_bytes(*, payload: ParsedPayload) -> bytes:
    """Reconstruct the bytes addressed by a host-supplied capture revision."""
    origin = payload.origin
    claimed = origin.claimed_original_digest
    return CanonicalJson.encode(
        value={
            "format": "normalized",
            "schema_version": payload.schema_version,
            "origin": {
                "kind": "supplied",
                "provider": origin.provider,
                "document_id": origin.document_id,
                "document_revision": origin.document_revision,
                "claimed_original_digest": None if claimed is None else claimed.value,
            },
            "parts": tuple(part_value(part=item) for item in payload.parts),
        },
    )
