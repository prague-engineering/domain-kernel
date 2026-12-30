# Document intake qualification matrix

This is the controlled input set for [DK1-023](https://github.com/prague-engineering/domain-kernel/issues/95).
Calibration [#93](https://github.com/prague-engineering/domain-kernel/issues/93)
and the tutorial [#97](https://github.com/prague-engineering/domain-kernel/issues/97)
use the same bytes, coordinates, omissions and limits. Use this file's SHA-256
and the revision in the independent verification reports to identify a checked
copy. Require both reports to pass for that revision before relying on it.

The [fixture writer](../../development/public_api/document_ledger.py) constructs
original digital records from a fixed order ledger without calling a parser.
These records are synthetic. All amounts, locations and replacements below are
controlled inputs. They give no evidence about live inference, OCR accuracy,
real orders or arbitrary files from office applications.

## Record ledger

| Input | Bytes | SHA-256 |
|---|---:|---|
| `report.pdf` | 2,482 | `a4a3ef14e65150ef3c247109f0d9edf9c489f10ad0737c176a4c25cf185925f0` |
| `rows.csv` | 39 | `c69b25254d2edb509fc271e62baf1d37851b71ec26155bff6feacb15337b8ffc` |
| `notes.md` | 49 | `2d78e6f6542ecae36150cf79c4e6172b426ae258c5e85bc6fe4ecca51d33aca0` |
| `word.docx` | 2,627 | `6ea31da6ebd142b45b78bf0d8087d2bf4e6227af81d17e0de18423cd1a4dd413` |
| `workbook.xlsx` | 3,170 | `1198007e230f6f2b12603af90164c5be5fc3204f5396c940a039aceb47d12a6c` |

The [authored input checks](../../tests/integration/sources/test_document_intake.py)
construct canonical compact UTF-8 JSON with sorted keys separately from the SDK.
Both prose inputs read `Order 27, €420. Order 27, €420.`. Count characters from
zero. Equal amounts start at 10 and 26. The file matrix uses the shorter
`Order total €420`. Its amount starts at 12.

| Profile and scope | Independent marks and expected result | Boundary |
|---|---|---|
| Attributed statement | Ava, buyer `clerk`, recorded by `recorder` in Invoice review. One quotation and assertion. Canonical SHA-256 `75bc3258bf67d41301c7421c6a7c1c5e089658b89dd2cedb6ec457982c095cf5`. | The host authors this claim into the workspace. Its truth remains unverified. |
| Host normalized prose | Provider `ledger`, document `orders`, revision `1`, external key `order-27`. Canonical SHA-256 `00dea1d21d55ba1373f9860aeb6722eb18df36f674b62e5f2d3cea401c668a2f`. | Requires a registered provider. The normalized capture has its own identity independent of any upstream original. |
| Host table with prose | Add `Amounts!Z7:AA9` to the prose. `Z8` and `Z9` are A and B. Both `AA8` and `AA9` are €420. Reject a different row, sheet, range or column. | Exact row and single cell. No spreadsheet evaluation. |
| Digital PDF, embedded text | Eight physical pages numbered from 1. Pages 4 and 8 each contain `Order total €420` at [0,16). Page 6 contains `Distractor total €420`. Selecting 4 and 8 omits 1–3 and 5–7. The inclusive range admits pages 4–8. | Exact text and page scope. No scans, mixed layout, cross-page reconstruction or OCR guarantee. |
| UTF-8 header CSV | `Order,Amount`. A at row 2 and B at row 3 each have €420. C at row 4 has €42. Use `csv!B3` with `A3` to identify B. | Logical records. Excludes automatic dialect detection and other encodings. |
| UTF-8 Markdown | Heading `Orders`, then two identical paragraphs at normalized offsets [7,23) and [24,40). | Prose only. Excludes embedded resources, active content and source-layout fidelity. |
| DOCX, experimental | Two heading paragraphs at [0,16) and [17,33). The simple table preserves A, B and C in order with the CSV values. | The table has a document span. It lacks independent spreadsheet cell coordinates and physical pagination. Do not claim Word cell or page citations. |
| XLSX, experimental | Inline text with `Orders!A1:B4` and `Notes!A1:B2`. Check the same rows as CSV. Selecting Orders omits Notes. Removing row 3 leaves it empty and C on row 4. | Only these rectangular, inline-value sheets. Formula and embedded-object controls are refused. No Excel calculation, styling, drawing, macro or general workbook guarantee. |

The five file profiles exercise single, ordered list, folder and inspected
revision intake. The [format checks](../../tests/integration/sources/test_document_formats.py)
change the original bytes to carry €480, rename the file, check a stale hash
and stale source, and reopen the first receipt. One revision can have several
processing fingerprints. Check the exact citation on that processing. In the
[installed journey](../../development/public_api/consumers/documents.py) the
first process exits and the input directory is withdrawn. A second process
recovers the original selection, page 8, and B3 for CSV and XLSX.

### Office recovery controls

The [recovery checks](../../tests/integration/sources/test_document_recovery.py)
run each Office input through a recording extension around the native
hierarchical parser. The first receipt completes at a simulated 300 seconds.
The replacement arrives one millisecond late. Further attempts cancel after
the first native output and interrupt storage at receipt insertion. Each
failure preserves the first revision, ingestion and retained document.
An authorized retry succeeds. Withdraw the originals and verify both records.

| Structure | Original and replacement | Coordinate limits |
|---|---|---|
| Word heading | The second heading starts at character 17. Reopen €420 and then €480 at that heading. | Physical pages and individual spreadsheet cells are inapplicable. |
| Excel row | Reopen order B at `Orders!A3` with €420 and then €480 at `Orders!B3`. | Physical pages and paragraph offsets are inapplicable. |

The [replay checks](../../tests/integration/sources/test_document_selection.py)
change only the recording extension version, the SDK timeout or the reported
section ceiling. For each profile the changed setting must conflict and the
restored settings must reproduce the receipt with zero new reads and parses.
Only a fresh acquisition under a new key opens the file and parser again.

## Frozen profiles and bounds

- Python 3.13 and 3.14 with the locked `documents` extra. The native parser is
  `domain-kernel/docling-native-v2` with profile
  `2.159.1/2.110.0/7.29.1/hierarchical-v1`. The numbers identify Docling,
  Docling Core and Docling Parse. The installation includes python-docx 1.2.0
  and openpyxl 3.1.5. Native text and hierarchical chunking need no model
  weights or vocabulary.
- The separate [offline asset control](../../tests/integration/sources/test_document_assets.py)
  uses `2.159.1/2.110.0/7.29.1/hybrid-v1/o200k_base/2048/0.14.0`.
  Its vocabulary has 3,613,922 bytes and SHA-256
  `446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d`.
  Remove it, substitute different bytes, then restore it. Expect two local
  refusals before dependent parsing and a successful retry after restoration.
  No outbound request or substitute parser is permitted.
- Defaults are 64 MiB per original, 256 MiB expanded, 1,000 selected pages
  and highest page 1,000, 1,000,000 cells including headers, 128 tables, two
  concurrent sources and 300 seconds per document. Folders allow 1,000 files,
  10,000 visited entries including exclusions, 32 descendant levels and
  60 seconds for the whole traversal. One MiB equals 1,048,576 bytes.
- On the selected PDF pair, the native parser converts 72 UTF-8 bytes from
  pages 4–8. Hierarchical chunks bring the total to 144. Test each figure
  one byte below, exactly at and one byte above the required allowance.
  The selected base text remains 36 bytes. A retained file excerpt counts
  its normalized content independently of locator and envelope overhead.
- Keep the 512-character section cap on evidence, unavailable and omitted
  locations. The result transport bound is 512 MiB. SharePoint has an
  independent 2 MiB metadata bound per response, checked with local
  [declared and streamed responses](../../tests/integration/sources/infrastructure/test_remote_adapters.py).
  CSV and XLSX allow 16,384 columns. XLSX allows 1,048,576 rows.
  CSV has a 2,147,483,647-character field ceiling. The XML-only Office
  profiles allow 10,000 archive entries. Word also limits a member to
  128 MiB and the expanded archive to 512 MiB. The smaller applicable limit
  wins. These upper bounds do not certify every smaller document.
- For the two-sheet XLSX, Docling charges `processing.max_pages` by selected
  worksheet count. With a limit of one, either Orders alone or Notes alone
  fits, even though Notes is second. Selecting both reports an observed
  count of two and succeeds at limits two and three. The workbook still
  charges two tables and twelve cells for either selection. No physical
  print-page coordinates are inferred. CSV and Excel extensions must account
  for the selected header, omitted prefix, data rows and unselected sheets.
- [Resource checks](../../tests/integration/sources/test_document_resources.py)
  use smaller independent settings around valid inputs. [Office checks](../../tests/integration/sources/test_document_office.py)
  count archive bytes, cells, blank rows and omissions. They refuse a
  disallowed member before opening its payload. [Selection checks](../../tests/integration/sources/test_document_selection.py)
  count listings and opens. [Clock checks](../../tests/integration/sources/test_document_deadlines.py)
  distinguish controlled elapsed times from real stalls and cancellation.
  Completion at 30, 300 or 600 seconds succeeds. One millisecond over fails.
  A six-minute parse succeeds at 600 or with the Python SDK timer disabled.
  A registered 300-second external deadline stays binding.

Use the [setup and recovery guide](../../examples/config/document-intake.md)
and [source contract](../architecture/sources-and-evidence.md#document-intake).
Keep the approved bytes and applicable retention settings with every comparison.
No provider credentials, customer files or model calls are needed.
