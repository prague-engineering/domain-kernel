# Reopen the second order after restart

The two orders have the same total. Identify the second one by its physical
page or by its row and column. The SDK keeps the original revision, the
processed selection and any later model request separate.

## Run the installed example

Start at the repository root with uv and Python 3.13 or 3.14. These commands
install the locked SDK and its optional `documents` dependencies into a
disposable environment. Reinstalling `domain-kernel` makes uv build the
checked-out SDK even if it cached an earlier build with the same version.
The core installation omits Docling and its assets. Prepare dependencies
before disabling outbound access. Use an approved local
directory with no links for the workspace and inputs.

```sh
ROOT=$(pwd -P)
WORK=$(mktemp -d)
export UV_PROJECT_ENVIRONMENT="$WORK/venv"
uv sync --locked --reinstall-package domain-kernel --no-dev --no-editable \
  --extra documents --python 3.13
"$WORK/venv/bin/python" - "$WORK" <<'PY'
from pathlib import Path
import sys
from development.public_api.document_ledger import write_inputs
write_inputs(root=Path(sys.argv[1]))
PY
```

Repeat with `--python 3.14` and a fresh directory to check the other interpreter.
The [fixture writer](../../development/public_api/document_ledger.py) generates
only artificial orders. Keep this workspace separate from customer data.

After setup, deny egress and run the [installed consumer](../../development/public_api/consumers/documents.py).
The script uses the native digital pipeline with hierarchical chunking.
It needs no inference credentials, model weights or token vocabulary.

```sh
(
  cd -P "$WORK" || exit 1
  consumer="$ROOT/development/public_api/consumers/documents.py"
  ./venv/bin/python -I "$consumer" || exit 1
  mv inputs withdrawn || exit 1
  ./venv/bin/python -I "$consumer" \
    sha256:a4a3ef14e65150ef3c247109f0d9edf9c489f10ad0737c176a4c25cf185925f0
)
```

Both processes exit successfully when the checks hold. The first captures
pages 4 and 8, then processes 4 through 8 under the same source. The second
replays the original keys without the input directory. It checks page 8
and order B at B3 in both tables. This example opts into retained extracted
text. To repeat the entire exercise, start with a fresh workspace.

## Choose a profile

Use the [checked ledger and exclusions](../../docs/evidence/dk1-023-document-matrix.md)
for exact input hashes, package versions, settings and expected observations.

| Input | Checked coordinates | Limits on the claim |
|---|---|---|
| `Statement` | Attribution, character span and repeated text offsets | Explicitly authored content persists. |
| `ParsedSource` | External text key, original row and exact cell | Register a local provider and resolver. Preserve its revision. |
| `Document(kind=dk.DocumentFormat.MD, ...)` | Heading and normalized paragraph offsets | UTF-8 prose only. |
| `CSV` | Logical data row and column, including repeated values | UTF-8 header CSV with an explicit dialect. |
| `PDF` | One-based physical page and normalized character span | Digital text. Scanned pages, OCR and complex layout are outside this profile. |
| `Word`, experimental | Digital headings and one simple table | Table-level span only. No cell or page guarantee. |
| `Excel`, experimental | Rectangular inline text, sheet names, original rows and cells | Formulas, macros, embedded objects, external references and general workbooks are excluded. |

Both Office profiles restrict the archive to approved XML parts. An ordinary
editor can add unsupported parts such as thumbnails. Export a reviewed,
simple representation for a new acquisition if the archive is refused.

Docling counts selected Excel worksheets against `processing.max_pages`.
With a limit of one, use `dk.Excel(path="workbook.xlsx", sheets=["Notes"])`
to read just the second worksheet. Set the limit to at least two to select
both sheets. Either way, allow two tables and twelve cells for the complete
workbook under `max_tables` and `max_table_cells`.

### Configure local processing

The following example assumes the generated files are still in `inputs`.
Use a fresh workspace for this example. Put the script entry point under
the main guard so Python can start a clean worker for each document.

```python
import asyncio
import domain_kernel as dk


def client(*, seconds: int | None = 300) -> dk.Client:
    parser = dk.DoclingParser.for_discovery(
        chunking="hierarchical",
        approved_version="2.159.1/2.110.0/7.29.1/hierarchical-v1",
    )
    return dk.Client(
        actor="records",
        config=dk.ClientConfiguration(
            readers=[dk.FilesystemReader(name="inputs", root="inputs")],
            processing=dk.InMemoryProcessing(parse_timeout_seconds=seconds),
            retention=dk.DataRetentionPolicy.confidential().with_changes(
                extracted_text=True,
            ),
            inference=dk.InferencePolicy(offline=True),
        ),
        integrations=dk.ClientIntegrations(
            format_parsers={
                "pdf": parser,
                "csv": parser,
                "document": parser,
                "word": parser,
                "excel": parser,
            },
        ),
    )


async def main() -> None:
    project = await client().create_project(name="orders")
    chosen = dk.PDF(path="report.pdf", pages=[4, 8])
    limits = project.inspect_document_limits(document=chosen)
    print(limits["processing.parse_timeout_seconds"].explanation)
    receipt = await project.ingest_document(document=chosen, idempotency_key="pair")
    assert receipt.intake is not None
    print(receipt.intake.selected_pages, receipt.intake.omitted)
    target = dk.DocumentSpan(page=8, start=0, end=16)
    (citation,) = (item for item in receipt.evidence if item.locator == target)
    reopened = await client().get_project(name="orders")
    exact = await reopened.get_evidence(evidence=citation)
    assert exact.excerpt == "Order total €420"
    assert exact.occurrences(text="€420") == (12,)

    rows = await project.ingest_document(document=dk.CSV(path="rows.csv"))
    record = dk.CellRange(sheet="csv", cells="A3:B3")
    (second,) = (item for item in rows.evidence if item.locator == record)
    row = await reopened.get_evidence(evidence=second)
    assert row.cell(locator=dk.CellRange(sheet="csv", cells="A3")) == "B"
    assert row.cell(locator=dk.CellRange(sheet="csv", cells="B3")) == "€420"


if __name__ == "__main__":
    asyncio.run(main())
```

To select one page use `pages=4`. Use `pages=dk.PageRange(start=4, end=8)`
for five pages including the distractor on page 6. Omit `pages` or pass
`None` for the entire PDF. Use exactly one of `path` and `location`. When
you have independently verified the bytes, supply
`expected_hash=dk.ContentHash(value=original_sha256)` including the
`sha256:` prefix.

For document intake, `[8, 4]` and `[4, 8]` identify the same selection.
When retrying an older `ingest_source` or `ingest_source_revision`
request, keep the original page order. Its key and parser options
include that order.

A successful `IngestedSource` carries the original `revision`,
`processing_fingerprint` and exact `evidence`. Its `intake` records the
parser ID, version and options in `processing`, effective `limits`,
`policy_fingerprint`, `selected_pages` and location-specific `coverage`.
Inspect each unit's `status`. Empty, unsupported, unreadable and deferred
portions have distinct meanings. Check `omitted` for excluded locations.
These include unselected sheets, page gaps and CSV records before a selected
header. A three-field title before a two-field CSV header occupies `A1:C1`.
A long excluded interval can
use one external key of the form `pdf/pages/1001-2300`. A subset reader
that returns only pages 4 and 8 still establishes the gaps 1–3 and 5–7.
It cannot establish how many pages follow page 8 without an inventory.
Completion of a selection makes no claim about omitted input. No model is called.

Save the exact citation if you need to reopen a selected passage. Two
selections on the same bytes can share a revision. Passing only the revision
to discovery can select a later, wider capture. Replaying the earlier key
returns its receipt and leaves the newer capture in place.

Moving a file without changing its bytes can reuse the same revision and
its first acquisition path. If you remove that path and retain no content,
the original citation can become unavailable. Before moving a file, check
your retention policy and preserve an authorized copy or the required
excerpts if the citation must reopen later.

For an existing citation, inspect `dk.inspect_limits(operation=project.get_evidence)`.
The current settings bound the read, even when the SDK has kept the text
or a single excerpt. A read refusal leaves the original citation intact.
Changing the page cap can change how omitted pages are grouped. An existing
citation still resolves if the active settings permit the read and the
original bytes, parser, selection and normalized result match.
If the host denies parser cleanup, restore its ability to stop and collect
its own workers before retrying.

### Recover from a timeout

Use `ingest_document`, `ingest_document_revision` or `ingest_documents`
for a supervised file parser. The older source methods do not enforce this
deadline. Waiting for a slot and checking local parser assets happen before
submission. The SDK starts one monotonic clock at submission and counts
normalization. A file gets 300 seconds by default. Completion exactly
at the deadline succeeds. A positive integer changes the allowance. For
example, TOML supports the following override.

```toml
[processing]
parse_timeout_seconds = 600
```

Only Python supports `dk.InMemoryProcessing(parse_timeout_seconds=None)`.
It disables the SDK parser timer while preserving cancellation and all
other limits. A finite extension ceiling still applies. Never disable a
production timeout without an independent cancellation and resource policy.

For a new source in the example project, catch the specific error and
inspect its bound before choosing a remedy. This example retries once
when the SDK alone controls the default clock. It keeps all other
settings the same and uses a fresh key.

```python
async def capture(*, document: dk.PDF) -> dk.IngestedSource:
    project = await client().get_project(name="orders")
    try:
        return await project.ingest_document(
            document=document, name="another", idempotency_key="attempt-1"
        )
    except dk.ResourceLimitError as error:
        path = "processing.parse_timeout_seconds"
        if error.limit is None or error.limit.controlling != (path,):
            raise
        print(error.limit.explanation)
    retry = await client(seconds=600).get_project(name="orders")
    return await retry.ingest_document(
        document=document, name="another", idempotency_key="attempt-2"
    )
```

If a parser has the same or a tighter deadline, reduce the input or change
that ceiling first. The SDK cannot grant permission or bypass host policy.
A batch reports the same reason and advice on the affected failure.
Do not retry the whole folder under a new key just to retry one item.
Use its returned `SourceInput` with `ingest_documents(documents=[item])`
to preserve the original guard. Leave `dk-document-entry-sha256:` followed
by 64 lowercase hexadecimal digits to the SDK for these child keys.
In an explicit list, a denied request to copy an original affects only
that item. Check each outcome before retrying.

### Resolve other refusals

| Observation | Recovery |
|---|---|
| Invalid selector, overlap, duplicate or absent physical page | Check the original page count and use positive, disjoint integer selections. |
| Missing name, ambiguous lookup or existing source | Supply distinct `name` values. Inspect the existing source before an intentional revision. |
| Stale source, changed digest or changed provider pin | Restore the exact input or review the new bytes. Use `source=await project.get_source(name=...)` with `ingest_document_revision` and a fresh key for a new revision. |
| Idempotency conflict | Restore the original descriptor, actor, parser version and policy for a replay. Reacquire intentionally with a fresh key for changed pins. |
| Unsupported link, path, archive, format or encoding | Place a reviewed regular file under the approved root. Export a supported digital structure without external or embedded content. |
| Reader access failed | Restore read access through the configured reader. Check the listing or file stage. Retry the original selection or its failed item with the same guard. |
| Failed listing or folder ceiling | Inspect `source_selection`, narrow the selection or reduce the tree. A retry can list again only until the first complete manifest commits. |
| SharePoint metadata over 2 MiB | Check `reader.sharepoint.max_metadata_bytes`. Narrow the folder or select the file directly. Increasing the document byte limit leaves this fixed reader ceiling in place. |
| Byte, page, cell, table or transport ceiling | Inspect `limit` and `observed` on the error or item. Reduce that dimension. The tightest known format or parser ceiling still controls. |
| Missing dependency, unapproved asset or incompatible parser | Verify the extra and approved local files. Restore the exact profile before retrying. |
| Incomplete coverage or inaccessible content | Locate the affected units. Restore the authorized original or resolver, or acquire a corrected revision. Preserve prior citations. |
| Cancellation, denied retention or interrupted storage | Let cancellation propagate. Inspect prior outcomes, permission and pending copy intents before retrying. Follow [recovery and removal](../../docs/architecture/data-handling.md). |

## Provision assets and isolate work

For the optional hybrid profile, provision the approved `o200k_base`
vocabulary in a host-managed directory before intake. Verify the SHA-256
against the controlled ledger. Use an absolute `Path` for `asset_root`
and the file inside it for `tokenizer_path`. Inspect requirements without
fetching assets, then check `parser_version` locally before opening a file.

```python
from pathlib import Path
import domain_kernel as dk

assets = Path.cwd() / "approved"
parser = dk.DoclingParser.for_discovery(
    chunking="hybrid",
    asset_root=assets,
    tokenizer_path=assets / "o200k_base.tiktoken",
    approved_version="2.159.1/2.110.0/7.29.1/hybrid-v1/o200k_base/2048/0.14.0",
)
print(parser.required_assets)
print(parser.parser_version)
```

If the asset is missing or substituted, expect `MissingCapabilityError`.
Restore the reviewed bytes at that exact location and repeat the check.
Keep the asset tree read-only during processing. There is no runtime
download or automatic switch to another parser.

Without an explicit file, the hybrid profile checks `TIKTOKEN_CACHE_DIR`.
An empty value disables cache lookup. If the variable is unset, the SDK
uses `data-gym-cache` under the host's default temporary directory. The
worker verifies the selected file again, whether you selected it directly
or through a cache. If access fails after the host check, restore the
pinned vocabulary there before retrying the affected file.

Use trusted, importable, spawn-compatible `FormatParser` implementations.
Supply stable, nonblank text for `parser_id` and `parser_version`. Check
that the host can read the parser configuration and transfer it to a
fresh process, including any independent `parse_timeout_seconds` ceiling.
If an item reports an unavailable parser, restore the local configuration
or assets and retry with the same key and settings. The batch keeps the
other items in order, including successes already committed.
Extensions receive the SDK value in `limits.parse_timeout_seconds` and must
respect limits inside their own libraries and report physical positions
and unavailable portions accurately. Report all physical pages for a full
PDF, even empty pages. Keep processed and omitted positions disjoint. Avoid
process-local state, background services and detached children.

If your parser raises `ResourceLimitError`, supply its typed `limit` and
the measured `observed` amount when known. The SDK uses the applicable
setting from the host to render advice for that operation. It discards
private parser messages. An unknown setting gets general advice.

The folder listing clock starts after admission. The SDK renews the
selection claim during the wait and enumeration. On loss of ownership,
reopen the project and retry the same key to recover the committed
selection. If no selection was committed, the retry can list again.

Set finite timeouts on blocking provider calls and bound access to the
filesystem. A cancelled operation keeps its slot until its reader releases
the outstanding work. Cleanup can take longer than the listing deadline.

The SDK owns a cancellable process and its scratch directory. The host
must isolate untrusted files, deny unapproved filesystem and network
access, limit CPU, memory, process count and disk, protect reader roots
against concurrent changes, and control logs, caches and backups. Parser
processes inherit host permissions. An offline inference policy alone
does not isolate a parser. Retain only approved source copies and derived
content. Structural metadata such as filenames, section labels, headers,
hashes and citations may remain sensitive after payload removal. Explicit
statements persist as authored records.

See the [source contract](../../docs/architecture/sources-and-evidence.md#document-intake)
for selection and limit details and [data handling](../../docs/architecture/data-handling.md)
for retention, access and recovery responsibilities.
