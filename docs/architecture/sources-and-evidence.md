# Sources and Evidence

[Architecture overview](../../ARCHITECTURE.md) · [Contract index](README.md)

<a id="4-supply-business-knowledge"></a>

Business knowledge can come from documents, spreadsheets, existing ontologies or conversations with the people who understand how an organization operates.

Domain Kernel provides a consistent way to capture these inputs and preserve their provenance. Authors can then use them as evidence when developing or reviewing domain definitions.

Capturing evidence does not establish that its contents are correct. A spreadsheet may contain outdated information, and two people may describe the same business concept differently. These interpretations belong to the modeling and review lifecycle.

## 1. Source Identity and Provenance

A source represents a logical resource within a project, such as a component catalog or purchasing policy.

Its contents may change over time. Domain Kernel preserves those changes as separate revisions so that previously reviewed definitions remain attributable to the evidence originally used.

| Element | Purpose |
|---|---|
| `SourceId` | Permanent identity of the source within the project. |
| Source `name` | Stable, project-local lookup name. |
| `display_name` | Human-readable label that can change independently of identity. |
| Revision digest | Identifies the exact original file bytes or canonical captured payload. |
| Provider version or ETag | Records upstream resource metadata without replacing the content digest. |
| Processing fingerprint | Identifies the parsing and extraction configuration used. |
| Evidence citation | Identifies a location within a particular source revision. |

File revisions use a SHA-256 hash of the complete original file, even when only selected pages or worksheets are processed.

Processing fingerprints remain separate from source identity. Parsing the same document using a different configuration does not create a new source revision.

### Source names and revisions

Sources follow the shared [naming conventions](workspace-and-configuration.md#project-and-model-names).

The SDK generates a permanent `SourceId`. For `ingest_source` and an
explicit `SourceInput` in `ingest_sources`, the SDK derives a stable lookup
name from the supplied display name unless an explicit name is provided.
Supplying `name` alone is also supported. For example, a file named
`2026.md` with `display_name="Annual order"` gets the lookup name
`annual-order`. The [document methods](#document-intake) derive a file's
lookup name from its path. Supply `name="year-2026"` for this numeric stem.

Source names are unique within the project's source catalog, independently of model names. Display names may repeat.

Names identify catalog entries rather than filesystem locations. Moving a file or changing its display name does not regenerate its stable name or ID.

| Operation | Behaviour |
|---|---|
| `ingest_source()` | Create a logical source and its first revision. |
| `ingest_source_revision()` | Capture new content under an existing source identity. |
| `get_source()` | Retrieve an existing source using its exact name or ID. |

`get_source()` requires exactly one of `name` or `source_id`.

Missing sources raise `SourceNotFoundError`. Foreign source IDs raise `ScopeMismatchError`.

Creating a source with an existing name raises `SourceAlreadyExistsError`, including during concurrent creation. The SDK does not append suffixes or implicitly update an existing source.

Revision hashes exclude catalog naming metadata. Identical file bytes or canonical captured payloads under the same source reuse the same revision.

Existing revision provenance is immutable. Reacquiring the same resource cannot overwrite its original capture information.

## 2. Files and Citations

Domain Kernel supports documents, structured files and ontology resources through configured source readers and parsers.

The `path` argument is shorthand for a location within the configured `inputs` reader, whether that reader accesses a local filesystem or remote storage.

Use `ReaderLocation` when selecting a particular reader explicitly.

### Document intake

Use the [installed example](../../examples/config/document-intake.md) to
choose a local parser, check its assets, run a capture and reopen a repeated
amount after restart. The [qualification matrix](../evidence/dk1-023-document-matrix.md)
identifies the exact digital structures, byte hashes and exclusions.

| [Project operation](../../src/domain_kernel/project.py) | Contract |
|---|---|
| `ingest_document(document=...)` | Create one catalog source and return an exact `IngestedSource`. |
| `ingest_document_revision(source=inspected, document=...)` | Pass the `Source` from `get_source`. Match the project, ID and current version before acquisition and at commit. A renamed file retains both existing catalog names. |
| `ingest_documents(documents=...)` | Preserve explicit order. Use descriptors or `SourceInput` with per-item names, retention choices and retry keys. |
| `ingest_documents(folder=...)` | Commit the complete guarded selection before opening children. Return individual results sorted by normalized relative path. |

Bind the actor on `Client`. Supply exactly one batch selector. A file requires
one relative `path` or a `ReaderLocation`. Paths use the configured `inputs`
reader. The lookup name derives from the normalized relative path without
its final extension. The display label defaults to the filename stem. For
`Year 26/Net.Fees.md` these are `year-26-net-fees` and `Net.Fees`.
Override either independently. Supply distinct names for colliding files.
Use an explicit list when folder defaults would collide.

For an explicit list, the SDK checks each copy permission before opening
that input. A denial leaves other admitted items eligible for processing.
For a folder-wide copy request, the SDK checks permission before listing.
Reuse the returned `SourceInput` to retry a child. Document operations reserve
`dk-document-entry-sha256:` followed by 64 lowercase hexadecimal digits for
[generated child keys](../../src/domain_kernel/sources/application/manifests.py).
An ordinary key that shares only the prefix remains available. Legacy source
operations still accept caller keys without a matching manifest.

A `Statement` or `ParsedSource` needs at least one name on creation.
`name="order-27"` alone supplies both fields. `display_name="Order 27"`
alone derives `order-27`. Supply a valid lookup name explicitly if the
label cannot yield one. The revision operation takes neither naming argument.

For a file, register the selected local parser. The document operations
require normalized coverage. The older `ingest_source` route still permits
original-only acquisition where supported. The document operations support
the checked Markdown, CSV, PDF and conditional Office profiles. Keep ontology
and other format families on their existing routes.

#### Selection and receipt

A PDF uses one-based physical page numbers. Omission and `None` select the
whole document. `4`, `[4]` and `PageRange(start=4, end=4)` are equivalent.
`[8, 4]` selects 4 and 8. `PageRange(start=4, end=8)` includes 5, 6 and 7
as well. Sequences may combine individual numbers and disjoint inclusive
ranges. The [descriptor](../../src/domain_kernel/sources/application/contracts.py)
rejects non-integers, booleans, empty, nonpositive, reversed, duplicate and
overlapping selections. The service checks the highest requested position
before expanding ranges. Conversion checks physical existence. A folder
always requests the full PDF. Exclude it from the folder when using an
explicit subset.

Document operations normalize page order before deriving the request
and processing identities. The older source operations preserve the
order of integer lists in parser options and keyed requests. This lets
an existing citation reparse the original with its recorded options.
Retry an earlier source request with the same page order.

The [document receipt](../../src/domain_kernel/sources/domain/models.py)
distinguishes four questions.

1. `revision` identifies the source, original SHA-256, byte length and first
   acquisition. For authored and host-normalized inputs the hash covers the
   canonical supplied payload.
2. `intake.processing` records the parser ID, version, normalized options
   and processing fingerprint. Equivalent PDF sets share one selection for
   the same input and profile. `intake.policy_fingerprint` separately binds
   the processing and retention policy for replay.
3. `intake.coverage` records processed, empty, unsupported, unreadable and
   deferred locations. `intake.selected_pages` records the actual PDF set.
   `intake.omitted` describes portions excluded from that set or table
   selection. Only addressable material receives citations. A parser span
   across a gap cannot admit unselected text through a derived chunk.
4. A later [evidence reader](discovery-and-reconciliation.md#bounded-evidence-access)
   can narrow a capture further. Intake creates no discovery run and makes
   no inference request. An application must explicitly authorize a later use.

Keep the processing selection with the revision. Two selections on identical
bytes share a revision ID. The revision-only discovery entry point uses the
latest ingestion for that revision. Replaying a previous receipt leaves the
newer ingestion in place. Use the original citation for exact evidence and
the inspected capture for a reader that accepts a capture pin.

An extension must account for every physical page in a full PDF and every
requested page in a subset. Its full inventory starts at one and has no
holes. Report a precise unavailable status for a page with no usable content.
An address marked processed requires corresponding evidence. The SDK
[rejects conflicting statuses](../../src/domain_kernel/sources/domain/coverage_regions.py)
where ranges intersect. Text offsets include the start and exclude the end
within a page and section. Cell ranges include both corners on the same
sheet. For example, an extension that cites `A3:B3` cannot mark `$B$3` as
omitted. A trusted extension remains responsible for reporting the true
last page. For a subset, the SDK
[fills known page gaps](../../src/domain_kernel/sources/domain/page_omissions.py)
while preserving more precise locators. It infers no pages beyond the
last known position. A whole-page interval can use the reserved omission
key `pdf/pages/5-8`. The selection, known extent and detailed omissions
determine identity independently of how whole pages are grouped.
For consecutive `ParsedChunk`
values on one PDF page, start at zero and allow one separator character
between chunks. Each physical page has its own offsets.

Open the original `Evidence` with `get_evidence(evidence=citation)`.
`EvidenceContent.occurrences(text=...)` returns all zero-based character
offsets in that resolved passage, including overlaps. Resolve an exact row
before calling `cell(locator=CellRange(sheet="csv", cells="B3"))`. The
column and row must both belong to the cited sheet and record. Passage
offsets refer to normalized characters. CSV row numbers count logical
records including the header. Before a selected CSV header, the SDK
records each omitted record's actual field count. Adjacent records with
the same width can share an omission range. A one-field title above a
two-field header occupies only `A1`. See [position checks](../../tests/integration/sources/test_document_formats.py)
and [authored and cell checks](../../tests/integration/sources/test_document_intake.py).

For document intake, absolute and relative A1 addresses identify the same
cells. A table can contain its own row citations. Each such row must fit the
table's sheet and columns and occupy one distinct physical row. Independent
parts must have disjoint cell ranges. For example, `C8:D8` and `$D$8:E8`
conflict, while `C8:D8` and `E8:F8` can coexist.

A CSV or Excel extension must return [the selected rectangle](../../src/domain_kernel/sources/domain/table_selection.py)
on each available sheet. Use `csv` for CSV and the original sheet names for
Excel. Start the table at column A on the requested header. Cite data rows
below it, with their full original width. Mark gaps such as blank worksheet
rows explicitly. Report the rows above the header and every unselected
worksheet as omitted. The SDK compares these positions with the original
logical CSV records or the workbook's sheet bindings and cell extents
before issuing a receipt. The extension remains responsible for extracting
the actual values and describing unavailable content accurately.

#### Inclusive resource controls

Inspect `client.inspect_configuration().limits` for setting origins,
`dk.inspect_limits(operation=project.ingest_documents, max_files=4)` for a
batch, and `project.inspect_document_limits(document=descriptor)` for
applicable parser and format ceilings. Successful document receipts carry
`intake.limits`. A resource refusal carries `limit` and `observed` when
known, including on an individual batch failure. Reading `explanation`
uses the detached facts and requires no access to the original.

The configuration and project reports identify the parsing clock with
`ingest_document`. Each document operation reports its own name. The
deadline also covers a reparse of a document citation by `get_evidence`.
A retained excerpt, statement or supplied capture needs no file parser.
For statements and supplied captures the receipt preserves the configured
duration and origin and marks this deadline `INAPPLICABLE`.

| Setting under `processing` | Default | Charged work |
|---|---:|---|
| `max_source_bytes` | 64 MiB | Original file or canonical supplied input |
| `max_expanded_bytes` | 256 MiB | Cumulative archive expansion and normalized content checked at their respective boundaries. Statement text uses UTF-8 bytes. |
| `max_pages` | 1,000 | Selected PDF count and highest physical page, including gaps. Docling also counts selected Excel worksheets. |
| `max_table_cells` | 1,000,000 | Processed table extents, including headers. Excel charges the whole workbook, including omitted sheets. |
| `max_tables` | 128 | Tables in one input, including every worksheet in an Excel workbook |
| `max_concurrent_sources` | 2 | Files, statements and supplied captures share client slots. Excess work queues. |
| `parse_timeout_seconds` | 300 | One monotonic deadline from parser submission through normalization |

One MiB is 1,048,576 bytes. Check the [format bounds](../../src/domain_kernel/sources/domain/bounds.py)
for Office archive sizes, table dimensions, section labels and result
transport. A caller override must be a positive integer. Python `None`
disables the SDK parsing timer only. Folder traversal has its own 60-second
clock. Neither waiting for a slot nor listing spends a document's time.
A new page or internal retry does not restart the document clock.
The [supervisor](../../src/domain_kernel/sources/application/deadlines.py)
samples completion inside the operation, accepts exact equality and discards
late results. Scheduling delays after completion do not extend elapsed time.

The [native mapper](../../src/domain_kernel/sources/infrastructure/mappers/docling_document_mapper.py)
counts text, table contents and chunks produced across the converted interval
before selecting evidence. The SDK also bounds the output of each parser
independently. File excerpts use normalized UTF-8 bytes on reopening. Count
shared table headers once per table within a read. Serialization of coordinates
has a separate storage and transport cost. Statements use canonical source
bytes and expanded text bytes. Both host-supplied byte checks use the
canonical payload size. These checks use the active client's settings.

The [SharePoint reader](../../src/domain_kernel/sources/infrastructure/sharepoint_reader.py)
has a fixed 2 MiB metadata ceiling per response. Configuration inspection
lists `reader.sharepoint.max_metadata_bytes` when this adapter is installed.
Descriptor inspection and receipts include it only for that reader. Original
downloads use `processing.max_source_bytes`.

Use `inspect_limits(operation=project.get_evidence)` to check the active
settings before resolving a citation. The SDK checks the physical page
and cell extent of a retained part before returning it. Reopening an
original also applies the recorded parser's format bounds. A smaller
allowance can refuse a read without changing the saved receipt.
If the page cap still admits the selection, changing only the representation
of an omitted tail preserves the citation. Reusing an acquisition key still
requires the original policy.

Parser identity checks can read local assets. They share the processing
limit and run outside the event loop, including on an exact retry. The SDK
checks the parser ID and version before opening a file, after acquisition
and in the worker. Both fields must be nonblank text. The parsing clock
starts at submission to the worker. Cancellation waits for an active
asset check to release its slot.

An unreadable profile, unavailable local runtime or local I/O failure
during parser inspection, transfer or worker setup produces
`MissingCapabilityError`. A parser that rejects its configuration in the
worker can also report `ConfigurationError` to trigger this diagnosis.
The host retains typed limit failures and cancellation separately.
If the SDK cannot read the provider
scope, list a page or open a selected file, it reports `SourceReadError`
for the access failure.
A batch records the affected item and continues with independent work.
A failed listing admits no children from that folder. See the
[reader recovery checks](../../tests/integration/sources/test_document_selection.py).

The [worker](../../src/domain_kernel/sources/infrastructure/parser_process.py)
owns one terminable parser process and temporary directory. It preserves
the host's vocabulary cache selection separately from scratch space and
[verifies the vocabulary again](../../tests/integration/sources/test_document_assets.py)
before using it. The worker keeps its pipe open after sending a reply.
This lets the parent terminate its process group on POSIX while the leader
still exists. The parent joins the worker before returning its slot.
Host cancellation propagates separately from `ResourceLimitError`. The
process inherits host privileges. The [host isolation and retention rules](data-handling.md#provision-local-assets)
still apply. Extensions must support process spawning. Their declared
`parse_timeout_seconds` ceiling, if any, remains binding when the SDK
clock is disabled. See the [clock and cancellation checks](../../tests/integration/sources/test_document_deadlines.py).

The SDK stops a cancelled local traversal between entries. Each slot stays
occupied until blocking reads, archive verification and original writes
finish. A blocked operating system call or host credential callback can
delay cleanup. Use bounded provider, credential and filesystem operations.
An authorized copy can finish during cancellation. Retry with the same
key to reconcile that copy with its durable intent.

A keyed retry compares the active parser identity, options, source guard
and processing policy before another acquisition. Restore the exact
settings for a replay. Use an intentional new acquisition and fresh key for
a changed policy. A failed parse issues no new revision. A prior receipt
remains addressable subject to [retention and availability](#retention-and-availability).
The [folder replay checks](../../tests/integration/sources/test_document_selection.py)
exercise first-listing failure, changed directories and subset retries.

### Ingest a file

```python id="4n8mxk"
from domain_kernel import PDF, Excel, ReaderLocation

components = await project.ingest_source(
    source=Excel(path="components.xlsx"),
    display_name="Components",
)

policy = await project.ingest_source(
    source=PDF(
        location=ReaderLocation(
            reader="inputs",
            path="catalog-policy.pdf",
        ),
    ),
    display_name="Catalog policy",
)
```

Each operation creates a source and captures its first revision.

Install `domain-kernel[documents]` and configure `[parsers.documents]` with `type = "docling"` to process supported document and tabular formats, including PDF, Word, CSV and Excel.

When a parser is unavailable and the descriptor selects the complete file, ingestion can still capture the original revision without parsing its contents.

The source profile records which selected units were processed and which could not be read.

### Profile structured data

Source profiling helps authors understand the structure of an ingested file before developing domain definitions.

For example, a component spreadsheet may contain columns for component numbers, descriptions and supplier codes. Profiling can identify their observed types, nullability and possible identifier columns.

```python id="ug8kn2"
profile = await project.profile_source(
    revision=components.revision,
)

for table in profile.tables:
    print(f"{table.name}: {table.row_count} rows")

    for column in table.columns:
        print(
            column.name,
            column.inferred_type.value,
            column.nullable,
            column.identifier_candidate,
        )

for issue in profile.issues:
    print(f"{issue.code}: {issue.message}")
```

Profiling describes the source data. It does not use inference to establish business meanings or create domain definitions.

An apparently unique spreadsheet column is an identifier candidate, not an approved business key. Likewise, a column containing no missing values does not establish that the corresponding business attribute must always be present.

These requirements need explicit authoring and review.

### Tabular profiling contracts

Tabular profiles preserve ordered column metadata and candidate identifiers.

Sample citations cover the first sixteen non-empty data rows of each Excel worksheet or the first sixteen CSV data records.

CSV coordinates count logical records rather than physical lines, including records containing quoted multiline cells. Excel coordinates retain the original worksheet row numbers.

`InMemoryProcessing` bounds the number of tables and their rectangular cell extents.

The persisted profile contains metadata and citations. The verified source file remains authoritative for row values.

Recovering a sample requires reopening the exact file revision using its recorded parser version and options.

### Document parsing

Register `DoclingParser()` for the `"pdf"` and `"word"` formats when using the documents extra.

| Configuration | Capability |
|---|---|
| Native PDF pipeline | Extract embedded text without model weights. |
| `DoclingParser(artifacts_path=local_models, ocr=True)` | Enable layout, table and English OCR processing using explicitly configured local model artifacts. |

Normalized PDF evidence spans use offsets within the extracted text of a page.

Word evidence spans use offsets in document order and may identify a heading or table.

Enable `DataRetentionPolicy(extracted_text=True)` to preserve normalized document content for subsequent evidence inspection.

SQLite schema version 10 introduces the retained-document table. Upgrading earlier supported schemas remains an explicit deployment operation.

See [persistence and reliability](persistence-and-reliability.md) for storage, retention and resource limits.

## 3. Batch Ingestion and Folder Selection

Applications can ingest several independently named sources or select files from configured folders in one operation.

`ingest_sources()` accepts `SourceInput` and `SourceFolder` entries.

- `SourceInput` groups a source descriptor with its naming, retention and retry arguments.
- `SourceFolder` expands a folder or storage prefix into individual sources.

Use typed entries for `ingest_sources()`. The [document batch](#document-intake) also accepts bare descriptors in its explicit list. The client actor applies to every item.

A folder is a selection mechanism rather than a combined document. Every selected file retains its own source identity and revision.

### Ingest files and folders

The following example assumes configured `local`, `sharepoint` and `s3` readers and the required parser integrations.

```python id="d3m8vr"
from domain_kernel import (
    CSV,
    PDF,
    Ontology,
    ReaderLocation,
    SourceFolder,
    SourceInput,
    Word,
)

batch = await project.ingest_sources(
    sources=[
        SourceInput(
            display_name="Suppliers",
            source=CSV(
                location=ReaderLocation(
                    reader="local",
                    path="suppliers.csv",
                ),
            ),
        ),
        SourceInput(
            display_name="Catalog rules",
            source=Word(
                location=ReaderLocation(
                    reader="local",
                    path="catalog-rules.docx",
                ),
            ),
        ),
        SourceInput(
            display_name="Company terms",
            source=Ontology(
                location=ReaderLocation(
                    reader="local",
                    path="company-terms.ttl",
                ),
                format="turtle",
            ),
        ),
        SourceInput(
            display_name="Installation guide",
            source=PDF(
                location=ReaderLocation(
                    reader="local",
                    path="installation.pdf",
                ),
            ),
        ),
        SourceFolder(
            location=ReaderLocation(
                reader="sharepoint",
                path="Engineering",
            ),
            recursive=True,
            name_prefix="engineering",
        ),
        SourceFolder(
            location=ReaderLocation(
                reader="local",
                path="policies",
            ),
            recursive=False,
            name_prefix="policies",
        ),
        SourceFolder(
            location=ReaderLocation(
                reader="s3",
                path="specifications",
            ),
            recursive=True,
            include=["**/*.pdf", "**/*.docx"],
            exclude=["**/archive/**", "**/~$*"],
            name_prefix="specifications",
        ),
    ],
)

print(f"Ingested: {len(batch.successes)}")
print(f"Failed: {len(batch.failures)}")
```

The operation inherits the configured size, concurrency and file-selection
limits. A legacy parser receives the configured processing settings, but
`ingest_sources` does not enforce a per-file parsing deadline. Use
`ingest_documents` for supervised parsing and timeout recovery.

Successful revisions remain available even when other independently selected sources fail.

### Folder traversal and filtering

Folder selection follows the same contract across filesystems, SharePoint folders and S3 prefixes.

| Setting | Behaviour |
|---|---|
| `recursive=False` | Select direct files only. |
| `recursive=True` | Include files in descendant folders. |
| `path="."` | Select the configured reader root. |
| `include` | Select matching relative paths. An empty selection includes all files. |
| `exclude` | Remove matching paths from the selection. Exclusion takes precedence. |

Locations are relative to their configured reader.

S3 folder selections use slash-delimited prefixes. Selecting `specifications/` must not include objects under `specifications-old/`.

Filesystem symlinks and SharePoint shortcuts must not be followed. Unsupported links are reported explicitly.

Include and exclude patterns match case-sensitive, slash-separated paths relative to the selected folder.

`*` and `?` match within a path segment. A complete `**` segment matches zero or more directory levels, including direct files.

Absolute paths and traversal patterns are rejected. Filtering cannot override `recursive=False`.

### File format selection

Folder expansion selects descriptors according to recognized file extensions.

| Extension | Descriptor or syntax |
|---|---|
| `.pdf` | `PDF` |
| `.docx` | `Word` |
| `.xlsx` | `Excel` |
| `.csv` | `CSV` |
| `.ttl` | Turtle ontology |
| `.rdf` | RDF/XML ontology |
| `.jsonld` | JSON-LD ontology |
| `.nt` | N-Triples ontology |

Extension dispatch is case-insensitive. Include and exclude patterns remain case-sensitive.

Parsers must validate the actual file content. Unsupported or ambiguous formats and missing adapters produce individual file issues.

Use explicit `SourceInput` entries for files requiring custom names, selected PDF pages, selected Excel worksheets or other descriptor-specific options. Exclude those files from automatic folder selection where necessary.

### Generate source names

Folder expansion derives `display_name` from the filename without its final extension.

The stable source name is generated from the validated optional `name_prefix` and relative path, excluding the final extension.

For example:

| Property | Value |
|---|---|
| Selected folder prefix | `engineering` |
| Relative file path | `Pumps/Maintenance.pdf` |
| Display name | `Maintenance` |
| Stable source name | `engineering-pumps-maintenance` |

IDs remain independently generated by the SDK.

Invalid names and collisions fail rather than receiving suffixes.

For `ingest_sources()`, equivalent overlapping selections referring to the same reader and provider identity are coalesced, linking their retry keys to one outcome. The explicit document list preserves independently named captures of the same file.

Conflicting naming choices, descriptor options or provider pins fail explicitly.

Moving a file does not rename a previously created source.

### Selection and concurrency limits

Source selection and content acquisition are bounded independently.

| `SourceSelectionLimits` setting | Default |
|---|---:|
| Selected files | 1,000 |
| Listing entries | 10,000 |
| Descendant folder depth | 32 levels |
| Enumeration time | 60 seconds |

The operation inherits `processing.max_concurrent_sources` and `source_selection.max_files`.

Positive per-call overrides may lower these ceilings but cannot exceed the configured limits.

A fixed worker pool shares the client's processing capacity across simultaneous batch and individual ingestion operations.

Listing budgets apply across the entire call, including entries removed by filters. The selected-file limit includes unsupported formats and counts each independently named document. The general source batch counts files after deduplication.

The SDK checks the remaining allowance on every continuation. It can probe
one further entry to distinguish an empty page from an exceeded limit.
Custom readers must honor the requested page size, which can decrease
between calls. S3 reduces `MaxKeys`. Graph requires the original opaque
continuation URL. Its metadata byte limit still applies. The reader checks
the returned count before mapping an excess page to drive items.

The SDK expands and checks selections before reading their contents.

Exceeding a limit fails explicitly rather than accepting a silently truncated selection.

Empty folders are valid and produce no document outcomes.

Provider I/O remains outside database transactions.

## 4. Batch Outcomes, Retries and Recovery

A batch may contain valid documents alongside inaccessible files, unsupported formats or conflicting source names.

Applications should inspect those outcomes before deciding whether the successfully captured revisions provide enough evidence to proceed.

### Inspect batch results

`BatchIngestionResult.items` contains typed `IngestionSuccess` and `IngestionFailure` records.

The `successes`, `failures` and `revisions` properties are immutable derived views. Only successful items appear in `revisions`.

Results retain caller order, followed by relative-path order within each folder, regardless of concurrent completion timing.

```python id="ki82vc"
for failure in batch.failures:
    location = failure.location

    label = f"{location.reader}:{location.path}" if location is not None else "Non-file input"

    print(
        f"{label}: {failure.stage.value} — "
        f"{failure.message} "
        f"[code={failure.code}, retryable={failure.retryable}]"
    )
```

Each failure retains its original input, optional location, structured issue, retryability and processing stage.

| Stage | Meaning |
|---|---|
| `IngestionStage.LISTING` | A folder could not be enumerated completely. |
| `IngestionStage.NAMING` | A selected source could not be assigned a valid, compatible catalog name. |
| `IngestionStage.INGESTION` | Acquisition, parsing or another ingestion operation failed. |

The `message`, `code` and `severity` properties expose the corresponding values from the existing structured `issue`. Severity remains an `IssueSeverity` enum.

The issue retains its diagnostic path without duplicating serialized fields.

### Partial success

A listing failure imports no files from the incompletely enumerated folder. Independent selections may continue.

An individual document failure does not roll back previously successful source ingestion.

Invalid batch arguments fail during preflight. Cancellation and fatal coordination failures propagate while retaining earlier durable commits.

An empty batch is not evidence of successful source acquisition. Inspect its outcomes separately.

### Retry a folder selection

A folder can change between requests. Files may arrive, disappear or receive new versions.

To prevent retries from processing a different selection, folder retry keys identify immutable manifests.

A captured manifest records:

- Resolved entries.
- Naming and descriptor options.
- Provider identities and available version tokens.
- Stable per-file operation keys.

Matching retries reuse the recorded selection. Newly arrived files require a new scan.

A failed listing may be retried until its first complete capture.

The SDK renews the selection claim in short transactions while the operation
waits for a slot and lists the folder. The listing clock starts on admission.
Losing the claim stops the listing. Only the current owner can commit the
manifest, attribution and replay outcome together before child ingestion
begins. Each child has its own commit and attribution.

Generated child keys preserve their manifest guards, including when retrying only a subset of the selected files.

For a listed S3 object or SharePoint item, the reader verifies the entry's
identity and ETag before returning bytes. `FileOrigin.provider_version`
records the acquired version. When the verified listing token differs,
`FileOrigin.listing_version` preserves it for guarded replay and copy
recovery. Reopening original bytes still requires the acquired version
and digest. See the [provider checks](../../tests/integration/sources/infrastructure/test_remote_adapters.py).

Explicit `SourceInput` keys retain the ordinary single-source replay contract.

Omitting a key creates fresh invocation intent without a cross-call replay guarantee.

A folder listing is not an atomic snapshot of a live storage system. The SDK hashes file bytes during acquisition and must honor available provider pins or fail.

A new scan does not silently update or remove existing sources. For changed content use `ingest_document_revision()` with the inspected source or the corresponding `ingest_source_revision()` route.

### Single-source transaction guarantees

Individual ingestion commands use the client actor and support scoped idempotency.

A matching retry returns the recorded result before duplicate-name checks or another read of the input. Changed request content under the same key produces a conflict.

New source or revision metadata, audit records and the operation outcome commit together under the applicable unique-name and source-version guards.

Failed ingestion must not leave a partially accepted source or revision.

Provider I/O and explicit original retention follow the external-write recovery contract.

See [persistence and reliability](persistence-and-reliability.md) for transaction boundaries and idempotency.

### Continue to discovery

The application decides whether to proceed with the successfully captured revisions after inspecting all batch failures.

```python id="hdpx4f"
run = await model.discover(
    sources=batch.revisions,
)
```

This is a separate, explicitly initiated operation.

Ingestion and profiling never start discovery automatically.

See [discovery and reconciliation](discovery-and-reconciliation.md).

## 5. Retrieve Supporting Evidence

An evidence citation identifies where supporting information was found. It does not necessarily contain the original passage.

This separation allows Domain Kernel to preserve provenance without automatically retaining every source document or extracted excerpt.

### Inspect an evidence citation

When an ingestion result contains evidence citations, select the relevant citation and retrieve its contents:

```python id="rz4vnp"
if components.evidence:
    citation = components.evidence[0]

    content = await project.get_evidence(
        evidence=citation,
    )

    print(content.excerpt)
```

`get_evidence()` returns `EvidenceContent`, containing the excerpt, its citation and verified acquisition `origin`.

Citations can identify locations such as:

| Source | Evidence location |
|---|---|
| Spreadsheet | Worksheet cells or ranges. |
| CSV | Logical record coordinates. |
| PDF | Page and extracted-text span. |
| Word document | Document-order span, heading or table. |
| Attributed statement | Statement text span. |
| Ontology | Semantic resource location. |
| Host-parsed source | Stable external locator. |

The citation remains separate from the content returned during evidence retrieval.

### Exact processing captures

A catalog may have two processings of the same original, for example a
selected sheet and the whole workbook. The [bounded reader](discovery-and-reconciliation.md#bounded-evidence-access)
pins the inspected ingestion outcome and its own profile in the current
project. Later processing of the revision cannot replace that selection.
Ambiguous profiles, missing citations and conflicting coordinates fail closed.

Every parsed file outcome requires `IngestedSource.normalized_evidence_digest`.
The SDK hashes the exact source and processing coordinates, ordered coverage,
citation IDs and typed normalized parts before it can request an original
copy. The digest preserves integrity without retaining the passages. On a
cache miss Sources verifies retained excerpts or a retained document, or
reopens the exact original with the recorded parser and options. A changed
passage at the same locator fails the digest check. For a parsed file with
no citations, the SDK verifies the coverage and empty citation sequence
before exposing the manifest.

The [file digest](../../src/domain_kernel/sources/application/evidence_integrity.py)
includes the table name and columns with the first spreadsheet row.
Each consecutive row with the same header commits to its own citation,
coordinates and typed values. The delivered row still includes the full
header. For earlier receipts that repeated headers, the reader limits
replay of the full digest input to 256 MiB. Re-ingest larger spreadsheets
to create a new receipt. The SDK leaves existing receipts unchanged.

The SDK rejects file citations without a digest, even when stored text
matches their locators. A later ingestion can populate those same storage
keys. Only unprocessed originals, host payloads and statements use an
explicit `None` for the digest. The revision hash already identifies the
normalized content of a host payload or statement.

See [capture resolution](../../src/domain_kernel/sources/application/capture_access.py)
and [reprocessing and retention checks](../../tests/integration/sources/test_exact_capture_access.py).

### Retention and availability

Original-file retention, normalized-content retention and evidence-excerpt retention are independently configurable.

When retrieving evidence, the SDK may use:

- A retained excerpt.
- Retained normalized content.
- The exact original file recovered through its configured reader.
- A verified archive in a configured readable original store.
- An exact host-parsed capture recovered through its configured resolver.

Every recovery path must match the recorded source revision and processing
contract. Reopening original bytes from either a live file or a managed
archive applies the [current byte limit](../../src/domain_kernel/sources/infrastructure/filesystem_content.py).
A refusal reports the active `get_evidence` setting, the observed length
and the matching explanation. See the [recovery checks](../../tests/integration/sources/test_document_recovery.py).

If a supplier replaces a catalog after a model has been published, the updated document cannot substitute for the original evidence.

Missing or changed evidence produces an explicit failure.

Evidence citations remain available in proposals and published bundles, but their presence does not guarantee that the underlying content will remain accessible.

See [retention policies](persistence-and-reliability.md#retention-policies).

## 6. Manual Definitions and Attributed Statements

Not all business knowledge is documented.

A catalog owner may understand why two apparently identical records represent different business concepts. An engineer may clarify how equipment identifiers are assigned.

Authors can introduce such meanings directly through the [typed authoring API](reference-knowledge-and-domain-types.md#author-connected-domain-definitions).

When the source of the interpretation matters, an attributed statement allows the author to preserve what was said, who said it and where the claim applies.

### Capture an attributed statement

```python id="h8j2wc"
from datetime import datetime, timezone

from domain_kernel import (
    Person,
    PersonId,
    Statement,
    StatementForm,
    StatementIntent,
)

owner = Person(
    id=PersonId(value="person:catalog-owner"),
    name="Catalog owner",
    role="Catalog owner",
)

statement = await project.ingest_source(
    display_name="Component identifier meaning",
    source=Statement(
        text=("Component numbers identify catalog entries, not individual physical units."),
        speaker=owner,
        stated_at=datetime(
            year=2026,
            month=11,
            day=1,
            tzinfo=timezone.utc,
        ),
        context="Component identifiers in the company catalog.",
        form=StatementForm.QUOTATION,
        intent=StatementIntent.ASSERTION,
    ),
)
```

The statement becomes a versioned source that can support manually authored definitions or participate in discovery.

### Statement attribution

A captured statement distinguishes the person supplying information from the person recording it.

| Field | Purpose |
|---|---|
| `speaker` | Stable identity, name and role of the person making the statement. |
| `recorded_by` | Identity of the person or system recording it. |
| `stated_at` | Original time of the statement, if known. |
| `recorded_at` | SDK-assigned capture timestamp. |
| `context` | The circumstances or business scope to which the statement applies. |
| `form` | Whether the captured text is a quotation or summary. |
| `intent` | Whether the statement represents an observation, proposal or assertion. |

`context` is required, non-blank text. It does not replace or modify the model description.

Both `form` and `intent` are required. They describe the captured statement without verifying its correctness.

When `recorded_by` is omitted or `None`, the SDK resolves it once from the ingestion actor and persists that concrete identity. This applies to individual ingestion, batch ingestion and revision ingestion.

Supply `recorded_by` explicitly when the recorder differs from the ingestion actor.

### Statement time and revision identity

An omitted or `None` `stated_at` means the original statement time is unknown.

A supplied timestamp must be timezone-aware.

The SDK must not substitute the ingestion time for an unknown statement time. It records `recorded_at` separately as audit metadata.

Statement revision digests identify the canonical captured payload, including the resolved recorder, context and original statement time.

Unknown statement times use canonical null. The SDK-assigned `recorded_at` timestamp remains outside the revision digest.

Matching retries preserve the original attribution and timestamps.

Recording a statement establishes its provenance, not its business correctness.

When an interpretation requires explicit confirmation, follow the separate [confirmation review contract](review-and-publication.md).

<a id="already-parsed-evidence"></a>

## 7. Host-Parsed Evidence

Some applications already have document acquisition and parsing pipelines.

For example, a Business Analysis Platform or Graph RAG application may extract text and tables from documents before invoking Domain Kernel.

Rather than downloading and parsing those documents again, the application can supply its captured content directly through `ParsedSource`.

### Configure a parsed-source provider

Register a named `ParsedSourceProvider` through `ClientIntegrations.parsed_source_providers` when creating the client.

The provider associates a stable name with the application's `ParsedSourceResolver`.

Registering the provider does not retrieve any content.

`ParsedSourceOrigin.provider` identifies the configured provider. Existing project and model handles reuse the integrations belonging to their client.

The resolver must reproduce the exact captured content under the application's access policies.

### Ingest parsed content

The following example assumes that a provider named `content-platform` has already been configured.

```python id="k7t3ha"
from datetime import datetime, timezone

from domain_kernel import (
    ExternalLocation,
    ParsedSource,
    ParsedSourceOrigin,
    ParsedText,
)

capture = await project.ingest_source(
    display_name="Parsed catalog policy",
    source=ParsedSource(
        origin=ParsedSourceOrigin(
            provider="content-platform",
            document_id="catalog-policy",
            document_revision="v7",
            captured_at=datetime.now(tz=timezone.utc),
        ),
        parts=[
            ParsedText(
                text="A supplier provides catalog components.",
                locator=ExternalLocation(
                    key="section:suppliers",
                ),
            ),
        ],
    ),
)
```

The host provides the upstream document identity, revision and stable locators together with the captured content.

Supported parsed inputs include:

| Type | Content |
|---|---|
| `ParsedText` | Text with a stable external locator. |
| `ParsedTable` | Columns, rows and optional row locations. |
| `ParsedGraph` | Captured semantic statements. |

The SDK uses these inputs as evidence through the ordinary source and modeling contracts.

### Provenance and content integrity

Domain Kernel calculates the revision digest from the canonical parsed payload, including upstream document identity, revision, content and locators.

Acquisition timestamps are excluded.

If the host supplies an original-file digest, it remains an attributed host assertion. The SDK does not claim to have verified original bytes it has not acquired.

External locators are identifiers rather than URLs that the SDK automatically accesses.

When evidence is requested, the SDK retrieves retained content or invokes the configured resolver and verifies the recovered capture digest.

If the exact capture cannot be recovered, evidence access fails.

Default retention settings do not guarantee future replay.

### Discover from parsed evidence

Once captured, host-parsed revisions can participate in the ordinary discovery workflow:

```python id="h2nx7j"
run = await model.discover(
    sources=[capture.revision],
)
```

The model's existing client provides the configured resolver and, where inference is required, the model gateway.

The host continues to own its acquisition pipeline, access policies and transport. Domain Kernel owns the captured source identity, evidence references and their use within the domain model lifecycle.

## Further Reading

| Contract | Reference |
|---|---|
| Source naming, configuration and provider registration | [Workspace and configuration](workspace-and-configuration.md) |
| Discovery and evidence-assisted interpretation | [Discovery and reconciliation](discovery-and-reconciliation.md) |
| Manual authoring and ontology resources | [Reference knowledge and domain types](reference-knowledge-and-domain-types.md) |
| Attributed confirmations and review | [Review and publication](review-and-publication.md) |
| Retention, transactions and recovery | [Persistence and reliability](persistence-and-reliability.md) |
| Application integration | [Host integration](host-integration.md) |
