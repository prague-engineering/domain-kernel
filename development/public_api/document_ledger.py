"""Original byte fixtures with manually chosen physical coordinates for DK1-023."""

from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import ZipFile, ZipInfo

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

AMOUNT = "€420"
DUPLICATE = "Order total €420"
DISTRACTOR = "Distractor total €420"
PAGES = ("Cover", "Background", "Costs", DUPLICATE, "Notes", DISTRACTOR, "Appendix", DUPLICATE)
ROWS = (("Order", "Amount"), ("A", AMOUNT), ("B", AMOUNT), ("C", "€42"))
CSV = ("Order,Amount\nA,€420\nB,€420\nC,€42\n").encode()
MARKDOWN = f"# Orders\n\n{DUPLICATE}\n\n{DUPLICATE}\n".encode()
_NS = "http://schemas.openxmlformats.org"
_REL = f"{_NS}/officeDocument/2006/relationships"
_OFFICE = "application/vnd.openxmlformats-officedocument"


def report_pdf(*, pages: Sequence[str] = PAGES) -> bytes:
    """Write one explicit WinAnsi text object per physical page, without a parser."""
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index, text in enumerate(pages):
        stream = f"BT /F1 14 Tf 30 130 Td ({text}) Tj ET".encode("cp1252")
        objects.extend(
            (
                (
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 360 200] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
                ).encode(),
                f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
            )
        )
    wire = bytearray(b"%PDF-1.7\n")
    offsets: list[int] = []
    for index, part in enumerate(objects, start=1):
        offsets.append(len(wire))
        wire.extend(f"{index} 0 obj\n".encode() + part + b"\nendobj\n")
    table = len(wire)
    wire.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        wire.extend(f"{offset:010d} 00000 n \n".encode())
    wire.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()
    )
    return bytes(wire)


def archive(*, entries: Mapping[str, str | bytes]) -> bytes:
    """Use a fixed timestamp and uncompressed XML so every byte is reproducible."""
    with BytesIO() as raw:
        with ZipFile(raw, mode="w") as package:
            for path, data in entries.items():
                member = ZipInfo(filename=path, date_time=(2000, 1, 1, 0, 0, 0))
                member.create_system = 3
                package.writestr(member, data)
        return raw.getvalue()


def _relationships(*, targets: Sequence[tuple[str, str]]) -> str:
    links = "".join(
        f'<Relationship Id="rId{i}" Type="{_REL}/{kind}" Target="{path}"/>'
        for i, (kind, path) in enumerate(targets, start=1)
    )
    return f'<Relationships xmlns="{_NS}/package/2006/relationships">{links}</Relationships>'


def _types(*, overrides: Mapping[str, str]) -> str:
    kinds = (
        f'<Types xmlns="{_NS}/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.'
        'openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
    )
    return (
        kinds
        + "".join(
            f'<Override PartName="/{part}" ContentType="{_OFFICE}.{kind}+xml"/>'
            for part, kind in overrides.items()
        )
        + "</Types>"
    )


def order_docx(*, text: str = DUPLICATE) -> bytes:
    """Two identical heading paragraphs and one plain two-column Word table."""
    heading = f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>'
    rows = "".join(
        "<w:tr>"
        + "".join(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in row)
        + "</w:tr>"
        for row in ROWS
    )
    return archive(
        entries={
            "[Content_Types].xml": _types(
                overrides={
                    "word/document.xml": "wordprocessingml.document.main",
                    "word/styles.xml": "wordprocessingml.styles",
                }
            ),
            "_rels/.rels": _relationships(targets=(("officeDocument", "word/document.xml"),)),
            "word/_rels/document.xml.rels": _relationships(targets=(("styles", "styles.xml"),)),
            "word/styles.xml": (
                f'<w:styles xmlns:w="{_NS}/wordprocessingml/2006/main">'
                '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
                '<w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>'
            ),
            "word/document.xml": (
                f'<w:document xmlns:w="{_NS}/wordprocessingml/2006/main"><w:body>{heading}{heading}'
                '<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1440"/>'
                '<w:gridCol w:w="1440"/></w:tblGrid>'
                f"{rows}</w:tbl><w:sectPr/></w:body></w:document>"
            ),
        }
    )


def _worksheet(*, rows: Sequence[tuple[str, str]]) -> str:
    cells = "".join(
        f'<row r="{row}">'
        + "".join(
            f'<c r="{column}{row}" t="inlineStr"><is><t>{value}</t></is></c>'
            for column, value in zip(("A", "B"), values, strict=True)
        )
        + "</row>"
        for row, values in enumerate(rows, start=1)
    )
    return (
        f'<worksheet xmlns="{_NS}/spreadsheetml/2006/main">'
        f"<sheetData>{cells}</sheetData></worksheet>"
    )


def order_xlsx(*, rows: Sequence[tuple[str, str]] = ROWS) -> bytes:
    """Mark two amounts in Orders B2 and B3 and a distractor in Notes B2."""
    return archive(
        entries={
            "[Content_Types].xml": _types(
                overrides={
                    "xl/workbook.xml": "spreadsheetml.sheet.main",
                    "xl/worksheets/sheet1.xml": "spreadsheetml.worksheet",
                    "xl/worksheets/sheet2.xml": "spreadsheetml.worksheet",
                }
            ),
            "_rels/.rels": _relationships(targets=(("officeDocument", "xl/workbook.xml"),)),
            "xl/workbook.xml": (
                f'<workbook xmlns="{_NS}/spreadsheetml/2006/main" xmlns:r="{_REL}"><sheets>'
                '<sheet name="Orders" sheetId="1" r:id="rId1"/>'
                '<sheet name="Notes" sheetId="2" r:id="rId2"/>'
                "</sheets></workbook>"
            ),
            "xl/_rels/workbook.xml.rels": _relationships(
                targets=(
                    ("worksheet", "worksheets/sheet1.xml"),
                    ("worksheet", "worksheets/sheet2.xml"),
                )
            ),
            "xl/worksheets/sheet1.xml": _worksheet(rows=rows),
            "xl/worksheets/sheet2.xml": _worksheet(rows=(("Type", "Text"), ("Other", DISTRACTOR))),
        }
    )


def write_inputs(*, root: Path) -> None:
    """Pass only original document bytes across the installed-consumer boundary."""
    inputs = root / "inputs"
    inputs.mkdir()
    for name, content in (
        ("report.pdf", report_pdf()),
        ("rows.csv", CSV),
        ("notes.md", MARKDOWN),
        ("word.docx", order_docx()),
        ("workbook.xlsx", order_xlsx()),
    ):
        _ = (inputs / name).write_bytes(content)
