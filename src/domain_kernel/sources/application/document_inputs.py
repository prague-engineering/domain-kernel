"""Verify the bounded digital profiles before a document parser sees any content."""

from __future__ import annotations

import csv
import re
from io import BytesIO, StringIO
from stat import S_IFMT, S_IFREG
from typing import TYPE_CHECKING
from xml.parsers.expat import ParserCreate
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.sources.application.contracts import CSV, Excel, document_kind
from domain_kernel.sources.domain.bounds import (
    ARCHIVE_ENTRIES,
    CSV_FIELD_CHARACTERS,
    DOCX_MEMBER_BYTES,
    DOCX_TOTAL_BYTES,
    MAX_COLUMNS,
    XLSX_ROWS,
    BoundExceededError,
    check_bound,
)
from domain_kernel.sources.domain.document_formats import DocumentFormat

if TYPE_CHECKING:
    from collections.abc import Mapping
    from zipfile import ZipInfo

    from domain_kernel.sources.application.contracts import FileDescriptor
    from domain_kernel.sources.domain.models import ProcessingLimits


_OFFICE = frozenset((DocumentFormat.DOCX, DocumentFormat.XLSX))
_SUPPORTED = _OFFICE | {DocumentFormat.PDF, DocumentFormat.CSV, DocumentFormat.MD}
_COMMON = frozenset(("[Content_Types].xml", "_rels/.rels", "docProps/core.xml", "docProps/app.xml"))
_WORD = frozenset(
    (
        "word/document.xml",
        "word/_rels/document.xml.rels",
        "word/styles.xml",
        "word/settings.xml",
        "word/webSettings.xml",
        "word/fontTable.xml",
        "word/numbering.xml",
        "word/theme/theme1.xml",
    )
)
_EXCEL = frozenset(
    (
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        "xl/styles.xml",
        "xl/sharedStrings.xml",
        "xl/theme/theme1.xml",
    )
)
_SHEET = re.compile(r"xl/worksheets/sheet[1-9][0-9]*\.xml")
_REFUSAL = "Supply a digital Office container with only approved local XML parts."
_BLOCKED = frozenset(
    (
        "object",
        "oleObject",
        "altChunk",
        "externalReference",
        "instrText",
        "fldSimple",
        "drawing",
        "pict",
        "control",
        "f",
        "formula",
        "embeddedPackage",
    )
)


def require_profile(*, descriptor: FileDescriptor) -> None:
    """Refuse an unsupported family or encoding before opening a file."""
    if document_kind(descriptor=descriptor) not in _SUPPORTED:
        raise SourceReadError(message="Select a supported digital document format.")
    if isinstance(descriptor, CSV) and descriptor.encoding.lower().replace("_", "-") not in (
        "utf8",
        "utf-8",
        "utf-8-sig",
    ):
        raise SourceReadError(message="Supply a UTF-8 header CSV for document intake.")


def _approved(*, member: ZipInfo, word: bool) -> bool:
    name = member.filename
    mode = member.external_attr >> 16
    if (
        member.orig_filename != name
        or member.flag_bits & 1
        or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
        or S_IFMT(mode) not in (0, S_IFREG)
        or mode & 0o111
    ):
        return False
    if name in _COMMON:
        return True
    if word:
        return name in _WORD
    return name in _EXCEL or _SHEET.fullmatch(name) is not None


def _check(*, path: str, observed: int, maximum: int) -> None:
    check_bound(
        path=path,
        observed=observed,
        maximum=maximum,
        message="Reduce the selected Office container.",
    )


def check_inventory(*, kind: DocumentFormat, content: bytes, limits: ProcessingLimits) -> None:
    """Decide the complete inventory from the directory, without opening any member."""
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
    except (BadZipFile, UnicodeError, ValueError, OSError):
        raise SourceReadError(message=_REFUSAL) from None
    _check(path="format.max_archive_entries", observed=len(members), maximum=ARCHIVE_ENTRIES)
    word = kind is DocumentFormat.DOCX
    names = {member.filename for member in members}
    required = {
        "[Content_Types].xml",
        "_rels/.rels",
        "word/document.xml" if word else "xl/workbook.xml",
    }
    if (
        len(names) != len(members)
        or not required.issubset(names)
        or not all(_approved(member=member, word=word) for member in members)
    ):
        raise SourceReadError(message=_REFUSAL)
    if word:
        _check(
            path="format.max_member_bytes",
            observed=max(member.file_size for member in members),
            maximum=DOCX_MEMBER_BYTES,
        )
    _check(
        path="processing.max_expanded_bytes",
        observed=sum(member.file_size for member in members),
        maximum=min(limits.max_expanded_bytes, DOCX_TOTAL_BYTES)
        if word
        else limits.max_expanded_bytes,
    )


def _refuse(*_args: object) -> None:
    raise SourceReadError(message=_REFUSAL)


def _check_xml(*, archive: ZipFile, path: str, names: set[str]) -> None:
    """Reject DTDs, embedded content and relationships outside the approved inventory."""
    directory = path.partition("_rels/")[0]

    def start(name: str, attributes: Mapping[str, str]) -> None:
        local = name.rsplit("|", 1)[-1]
        if local in _BLOCKED:
            _refuse()
        if local == "Relationship":
            target = attributes.get("Target", "")
            selected = target[1:] if target.startswith("/") else directory + target
            if attributes.get("TargetMode", "Internal") != "Internal" or selected not in names:
                _refuse()
        if local in ("Default", "Override"):
            media_type = attributes.get("ContentType", "").lower()
            if media_type != "application/xml" and not (
                media_type.startswith("application/vnd.openxmlformats-")
                and media_type.endswith("+xml")
            ):
                _refuse()

    parser = ParserCreate(namespace_separator="|")
    parser.StartDoctypeDeclHandler = _refuse
    parser.StartElementHandler = start
    with archive.open(path) as stream:
        _ = parser.ParseFile(stream)


def _check_csv(*, text: str, separator: str, limits: ProcessingLimits) -> None:
    """Bound logical records before Docling materializes its complete table."""
    first, _, rest = text.partition("\n")
    if first.rstrip("\r") == f"sep={separator}":
        text = rest
    cells = 0
    # This process owns a single conversion. Match Docling's field ceiling.
    previous = csv.field_size_limit(CSV_FIELD_CHARACTERS)
    try:
        for record in csv.reader(StringIO(text, newline=""), delimiter=separator, strict=True):
            if not record:
                continue
            check_bound(
                path="format.max_columns",
                observed=len(record),
                maximum=MAX_COLUMNS,
                message="Select fewer CSV columns.",
            )
            cells += len(record)
            check_bound(
                path="processing.max_table_cells",
                observed=cells,
                maximum=limits.max_table_cells,
                message="Select fewer CSV cells.",
            )
    except csv.Error as error:
        if str(error).startswith("field larger than field limit"):
            raise BoundExceededError(
                path="format.max_field_characters",
                observed=CSV_FIELD_CHARACTERS + 1,
                message="Shorten the CSV field.",
            ) from None
        raise SourceReadError(message="Supply a well-formed UTF-8 header CSV.") from None
    finally:
        _ = csv.field_size_limit(previous)
    if not cells:
        raise SourceReadError(message="Supply a CSV with a header.")


def check_payload(*, descriptor: FileDescriptor, content: bytes, limits: ProcessingLimits) -> None:
    """Check approved content inside the stoppable worker, before parser dispatch."""
    kind = document_kind(descriptor=descriptor)
    if isinstance(descriptor, Excel):
        if limits.max_table_cells < XLSX_ROWS:
            _check(
                path="processing.max_table_cells",
                observed=descriptor.header_row,
                maximum=limits.max_table_cells,
            )
        _check(path="format.max_rows", observed=descriptor.header_row, maximum=XLSX_ROWS)
    if kind in _OFFICE:
        with ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())
            for path in sorted(names):
                _check_xml(archive=archive, path=path, names=names)
    elif kind in (DocumentFormat.CSV, DocumentFormat.MD):
        if b"\x00" in content:
            raise SourceReadError(message="Supply UTF-8 text without NUL characters.")
        text = content.decode(encoding="utf-8-sig")
        check_bound(
            path="processing.max_expanded_bytes",
            observed=len(text.encode()),
            maximum=limits.max_expanded_bytes,
            message="Select fewer decoded UTF-8 bytes.",
        )
        if kind is DocumentFormat.CSV:
            _check_csv(
                text=text,
                separator=descriptor.delimiter if isinstance(descriptor, CSV) else ",",
                limits=limits,
            )
