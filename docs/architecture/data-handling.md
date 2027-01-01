# Inspect data handling and control inference

A freight operator wants to extract delivery obligations from a confidential
contract. A reviewer may need a quotation supporting a temperature limit.
Keeping that quotation, storing the PDF, recording a model response and sending
a prompt to another organization are four separate choices.

## Start with the workspace disconnected

```python
from pathlib import Path
import domain_kernel as dk

workspace = Path("freight").resolve()
retention = dk.DataRetentionPolicy.confidential().with_changes(evidence_excerpts=True)
client = dk.Client(
    actor="freight:reviewer",
    config=dk.ClientConfiguration(
        base_dir=workspace,
        retention=retention,
        inference=dk.InferencePolicy(offline=True, call_timeout_seconds=950.0),
    ),
)
report = client.inspect_configuration()
for copy in report.retention:
    print(copy.category, copy.disposition, copy.locations, copy.explanation)
print(report.inference.intended_routes, report.inference.permitted_destinations)
print(report.local_processing.required_assets)
print(report.limits.call_timeout.explanation)
print(report.limits["discovery.call_timeout"].explanation)
page = dk.inspect_limits(operation=dk.Model.list_review_cases, limit=25)
print(page.page_size.explanation)
```

Construction captures settings, including an explicitly supplied TOML file and
referenced environment variables. Synchronous inspection uses that snapshot.
It does not reopen the file, probe the workspace, invoke the gateway, inspect
the host's custom code or call the authority. The report lists logical stores
by purpose. For example, an entry named `vault` in `ClientIntegrations.original_stores`
appears under `ORIGINAL` when copies are allowed. A separate `artifact_stores`
entry named `published` appears under `EXPORT`. An override of an existing
store name appears once.
Treat the existing `source_path` and `base_dir` members as private metadata.
Their values are omitted from the representation. Use opaque store names and
non-secret route fields. Avoid logging a serialized configuration.

Workspace access is required to check actual records, parser assets, effective
file permissions, compatible journals and completeness of a removal.
`await client.inspect_database()` checks SQLite compatibility. An actual
connection is needed to verify the peer, TLS, credentials and service behavior.
A report gives no dispatch permission. The optional authority can narrow access
at use. An empty list of permitted destinations denies all managed sends.

### Understand a limit

Iterate `report.limits` or select a stable path. Each [record](../../src/domain_kernel/limits.py)
has an operation, a numeric configured value and origin, unit, individual
constraints, effective value, state, controlling settings, next action and an
explanation derived from the same fields. An undisclosed host ceiling leaves
the SDK value an upper bound. Tied ceilings appear together. A disabled
optional gateway cap, an unknown external ceiling and an inapplicable run
deadline have different meanings. Omitting a gateway limit reports a default.
Passing the same value explicitly reports Python as its origin, including
an explicit `None` on an optional cap. Client binding preserves this distinction
for nested providers and stage routes. A source override of `None` inherits the
configured ceiling. Invalid keywords or a foreign callable are refused.

- Standalone inference has a 300-second call timeout. The example allows
  up to 950 seconds. A configured 45-second gateway ceiling still wins.
- Coordinated discovery also has a 600-second stage timer and a 2,400-second
  run timer. The shortest active remainder controls handoff. With a
  950-second run and 600 seconds spent, a new stage gets at most 350 seconds.
  A call with the default timeout gets at most 300. Later consolidations
  share the remaining run time. The document parser clock is independent.
- With a `HostManagedGateway`, `discovery.max_attempts` reports an upper bound.
  The host may allow one attempt even when the SDK allows four. Only execution
  reads the host's `discovery_stage_attempts` property.
- Read the [configuration reference](workspace-and-configuration.md#configure-execution-limits)
  for independent timeouts, call counting and the migration from the old setting.
- The independent [document parser clock](sources-and-evidence.md#inclusive-resource-controls)
  defaults to 300 seconds per file. Configuration and project reports
  identify `ingest_document` as its default operation. Inspect the bound
  revision or batch method for that operation's limits. Only an explicit Python
  `processing.parse_timeout_seconds=None` disables the SDK parser timer.
  A declared parser ceiling still controls. An undisclosed host limit
  remains unknown. Listing retains its separate 60-second default. The
  legacy source methods do not supervise the document parsing deadline.
- `dk.inspect_limits(operation=model.iter_review_cases, page_size=25)`
  inspects a bound iterator. `dk.inspect_limits(operation=project.ingest_sources,
  max_files=4)` uses that project's ceilings. Detached operations such as
  `dk.DomainModelBundle.deserialize` can be inspected with `max_bytes`.
  [Supported operation identities](../../src/domain_kernel/operation_limits.py)
  are checked without invoking the operation. Execution rechecks mutable state.

## Choose a retention policy

[DataRetentionPolicy](../../src/domain_kernel/configuration.py) is immutable.
Use `with_changes` for validated overrides. Changing a policy affects future
operations. Existing copies need their own read decision and removal procedure.

| New managed copy | Default | `confidential()` | `archive()` |
|---|---|---|---|
| `document_copies` | `ON_REQUEST` | `PROHIBITED` | `AUTOMATIC` |
| `extracted_text` | Off | Off | On |
| `evidence_excerpts` | Off | Off | On |
| `discovery_guidance` | On | Off | On |
| `model_requests` | Off | Off | Off |
| `model_responses` | Off | Off | Off |

`ON_REQUEST` allows an explicit `retain_original=dk.CopyTo(store="artifacts")`
or `project.copy_source_original`. `PROHIBITED` refuses both before reading
the source. `AUTOMATIC` requests a copy at ingestion. The default destination
is the configured artifact store. Existing schema-1 `originals=false` maps to
`on_request` and `true` maps to `automatic`. Choose one spelling in TOML.

```toml
[retention]
document_copies = "prohibited"
evidence_excerpts = true
discovery_guidance = false
```

Discovery stores custom additional instructions, prompt overrides and
competency questions with the workflow. With guidance off, omit these inputs.
The SDK raises `RetentionDeniedError` on a conflicting request before run
registration. To read or reuse stored instructions, the current actor needs
`READ` for `DISCOVERY_GUIDANCE`. Inspection checks this grant even without a
gateway. A denied run prevents returning the entire requested page. Resuming
or continuing a run also checks permission to retain its guidance.

Submitting a `Statement` explicitly authors text and actor
information into the workspace even under confidential retention. Use a
document source for a file you do not want copied into the workspace.

### What can survive removal

| Information and origin | Managed location and retention owner | Consequence of removal or loss |
|---|---|---|
| Original file from a reader | Optional copy in an approved original store. Host owns upstream. | Reopening the exact citation may need another verified copy. |
| Parsed content and evidence excerpts | Separate opt-ins in the SQLite or PostgreSQL workspace | Removing one leaves the other. Excerpts can themselves reproduce confidential information. |
| Evidence identity, locators, source hashes and processing fingerprints | Structural workspace records and evidence-bearing outputs | Remain even when the referenced content is unavailable. |
| Authored statements, workflow guidance, generated definitions, quotations, review decisions and reasons | Workspace, retained derived checkpoints and reviewed publications where included | Remain independently. Treat free text, identities, paths, quotations and inferences as potentially sensitive. |
| Selected reference definitions, ontology terms or axioms, pack documentation and applicable notices | Source catalog, workspace and exported model as used. Host checks applicable rights. | Withdrawing a pack affects future access. Published material remains pinned. |
| Model request, response and stage data | Optional private journals. Request capture stores the SDK request fields without transport credentials. Response capture stores normalized model output and metadata. | Removed bodies lose exact replay. A separately stored checkpoint, result or approved quotation may still exist. |
| Execution identities and attribution | Workspace audit, pending dispatches in the workspace operation table, private journal fingerprints and pending attempt keys in `.domain-kernel/inference/dispatch.sqlite3` | Remain where needed for audit and recovery. Do not clear an unresolved key to retry. |
| Logs, diagnostics, caches | SDK diagnostics use metadata. Host controls log sinks, exception capture, provider and parser caches. | Apply independent access, redaction and cleanup. Keep debug and request tracing off. |
| Exports and backups | Explicit destinations, host snapshots, replicas, database logs and earlier copies | Host must manage distribution, expiry, restore filters and removal. Restoring a backup can restore a removed payload. |

Local access, publication, a pack pin or a publisher's declaration grant no
permission to transmit. A model handoff can include source text, evidence,
guidance and selected reference material. Review the complete prepared body,
including notices, with the destination. A provider can retain its own copy.

Treat each copy independently. For example, a depot can allow processing of
the contract and retention of an excerpt, refuse transmission to a hosted
deployment and later withdraw permission to read the excerpt. The stored
bytes stay in place until the host removes them. Likewise, a write grant can
allow a first capture while a subsequent read of the same checkpoint fails.

## Authorize one route

Use the `inference` extra. This example assumes the host has preapproved one
isolated workspace's entire synthetic input for a particular loopback service.
For mixed rights, replace the example's check with the application's decision
over the actual bytes, actor, purpose, notices and destination. The offline
setting limits inference. Use local readers and stores for a disconnected
workspace. The host controls network access by third-party code.

```python
target = dk.InferenceDestination(
    url="http://127.0.0.1:8080/v1/chat/completions",
    deployment="freight-rules",
)


class FreightAuthority:
    def allows(self, *, access: dk.DataAccess) -> bool:
        if access.actor != "freight:reviewer":
            return False
        if access.category is dk.DataCategory.MODEL_REQUEST:
            return (
                access.action in (dk.DataAction.PROCESS, dk.DataAction.TRANSMIT)
                and access.destination == target
                and access.content is not None
            )
        return access.action in (dk.DataAction.PROCESS, dk.DataAction.RETAIN, dk.DataAction.READ)


policy = dk.InferencePolicy(
    offline=True,
    authorized_local_destinations=(target,),
    allow_loopback_http=True,
)
gateway = dk.ManagedInferenceGateway(destination=target, api_key=host_supplied_key)
client = dk.Client(
    actor="freight:reviewer",
    config=dk.ClientConfiguration(
        base_dir=workspace,
        inference=policy,
        model_gateway=gateway,
        retention=retention,
    ),
    integrations=dk.ClientIntegrations(
        data_authority=FreightAuthority(),
        format_parsers={"pdf": dk.DoclingParser()},
    ),
)
project = await client.create_project(name="freight")
model = await project.create_model(
    name="agreements",
    kind=dk.ModelKind.PROPOSED,
    description="Delivery obligations.",
)
capture = await project.ingest_source(name="contract", source=dk.PDF(path="contract.pdf"))
draft = await model.extract_proposals(source_revisions=[capture.revision])
```

The host supplies the endpoint key and a preinstalled parser. Keep credentials
out of URLs. The authority is trusted code. It must not persist the sensitive
`content` argument. A managed call requires both an exact route grant and
explicit processing and transmission grants. For ordinary local storage the
configured retention and existing workspace permissions apply unless an
installed authority narrows them. A read grant never enables new capture.

For discovery, a host that returns `True` from `DataAuthority.allows` for
processing or transmission must keep that grant valid through entry into
the exact operation, including the SDK's remaining checks. Return `False`
if the host cannot do so. For example, refuse transmission if the approval
could expire while the SDK checks processing permission. The SDK cannot
infer a host's expiry from a Boolean.

Entry means the start of the HTTP send for those bytes and destination,
the call to the selected host gateway, or the call to the selected reader.
The grant does not cover completion, a retry or another operation. Answer
each check independently. The SDK honors a refusal on recheck and does
not cache grants across operations. Authorization does not establish
the gateway's capability or profile, the reader's descriptor, remaining
time, lease ownership or restoration clearance. Those checks still apply.

For an approved external deployment, replace the target and policy, bind the
new target in the host decision and build a new client.

```python
target = dk.InferenceDestination(
    url="https://models.example.org/v1/chat/completions",
    deployment="freight-eu",
)
policy = dk.InferencePolicy(authorized_remote_destinations=(target,))
```

An adapter selecting `freight-us` on the same host fails with
`DispatchDeniedError`. Correct the selected route or obtain permission.
The allowlist never chooses a provider or grants a spending allowance.

The [managed handoff](../../src/domain_kernel/discovery/infrastructure/http_handoff.py)
checks scheme, exact host and effective port, path, permitted routing query,
deployment and final body. It refuses ambiguous or hidden routes, URL
credentials and remote cleartext. HTTP needs a numeric loopback address,
explicit opt-in and a matching connected peer. SDK delivery disables proxies,
automatic redirects, vendor retries and fallbacks. A redirect can mean the
original recipient received the request. There is no automatic follow-up.

For LiteLLM use one OpenAI-compatible deployment, a matching `api_base` and
the exact configured model string including any `openai/` prefix. The checked
endpoint ends in `/chat/completions`. Set `LITELLM_LOCAL_MODEL_COST_MAP=True`
before importing LiteLLM. Disable callbacks, caches, debugging and alternate
routes. An enabled classifier uses a separate destination and needs its own
grant. A replay miss checks its delegate.

The managed LiteLLM path accepts one choice with a `stop` or `length`
finish reason. It checks the reply before LiteLLM can log or normalize an
unknown reason. A truncated reply still reports truncation. An unsupported
reply after dispatch leaves delivery unresolved. Both managed routes
preserve measured bytes, timing and reported zeroes across an interruption
before the adapter accepts a reply. Inspect the pending attempt and
reconcile delivery before any repeat. SDK usage logs omit the provider's
finish text.

An application-owned implementation keeps `generate(*, request)`. To release
inputs to that code explicitly, use
`dk.HostManagedGateway(gateway=extension, integration_id="company")`.
The SDK cannot inspect or isolate its subsequent transport. Offline or
destination-restricted clients refuse this route. Unknown generation-only
adapters are refused on use. The application owns credentials, content rights,
process isolation, network controls, endpoint forwarding and downstream
provider retention. Use a restricted process, read-only approved assets,
bounded resources, private temporary space and denied external egress for
untrusted parsers and third-party integrations.

### Keep gateway observations valid through discovery entry

For each discovery operation, the host must keep the structured-output
capability and effective configuration it reports, including the execution
profile and applicable stage limits, valid through entry into the selected
gateway's `generate` call. This includes all intervening final checks.
The same obligation applies to host gateways selected by a staged route or
called on a replay miss. A replay hit does not call the provider.

For example, if reading the profile takes time, the capability reported
before that lookup must still hold when execution starts. The reverse also
applies. If the host cannot maintain either observation, it must decline
before entry. It can return `False` from `supports_schema_discovery` when
it cannot ensure a stable configuration. A `None` profile only means the
gateway supplies no profile. Waiting until `generate` to refuse is too late
to prevent handoff.

The SDK still checks the effective policy against the run and rejects
observed capability loss or configuration drift. Binding a host gateway
does not freeze it. If the host silently changes either observation after
its last check, the SDK can hand off a request with stale information.
These obligations end at entry and must be met again on each retry. They
do not replace the separate authorization, lease, deadline or restoration
checks and do not apply to a custom reader's descriptor.

## Protect discovery receipts

Coordinated discovery keeps [structural request history](discovery-and-reconciliation.md#inspect-a-possible-send)
even when both payload categories are off. The SDK generates a 32-byte
workspace key in `.domain-kernel/inference/receipt-key.sqlite3`. Keep the
directory and file owner-only. Preserve them separately from the relational
backup for an authorized recovery. Workers sharing a database need the
same protected inference state to match a new discovery submission to
a saved intent or to resume a run. Reusing an existing protected run key
requires its original key version. If that version is unavailable, the
SDK refuses the submission without creating replacement key material.
A continuation retry resolves its registered child first, even if a new
caller key refers to that child through the parent. A new child can use a
different key version from its parent.
An inaccessible or stale experiment parent also fails before provisioning.
The SDK exposes a version identifier and HMAC-SHA256 commitments. Never
copy the key into a log, issue, verification report or model bundle.

The run, its prompt under the guidance policy, derived drafts and private
response journal have different retention boundaries. The detached
`get_discovery_history()` view contains the structural observations. It
does not return prompt text, model output, witness handles or credentials.
An application can read that view without a gateway. Only a configured
journal with current read permission and the original key can establish
that retained bodies still match. Inspecting availability reads authorized
bodies locally and releases no data to a provider.

Host integrations must supply public model and request identifiers and
keep credentials out of responses. Coordinated discovery refuses
recognizable authentication metadata before journal capture or admission.
Both managed routes check provider identifiers before normalizing full
or truncated replies. A rejected reply can still report usage. Reading
a coordinated journal also checks its identifiers before returning data.
A host still controls its own diagnostics and private transport.

An interrupted worker can leave an unvalidated reply available for local
recovery. When stage validation rejects that reply, the SDK clears the
matching body in each configured journal and preserves the receipt and
observed usage. A truncated reply can replay its diagnostic without
retaining its fragment. Neither gives the caller a replayable model output.

For nested journals, inspection checks each body independently across
authorized stores for that attempt. A journal that omitted a reply cannot
mask a matching reply in another store.
The request and response each report `available`, `omitted`, `removed`,
`restricted` or `unknown`. An omitted body was never committed for capture.
An inaccessible store or missing key can leave availability restricted.
A missing or purged body loses availability. An inconsistent commitment
leaves it unknown. Only two independently available bodies give
`attempt.replay.available`. Authorized reply-only access remains possible
with `project.replay_response(payload=...)`. It cannot establish the exact
request. Removing either body leaves the attempt, measurements, uncertainty
and any separately admitted draft intact.

## Migrate journals and recover offline

For an explicitly approved private journal choose both the gateway flag and
the client retention category. Keep using the exact same profile to read a
compatible record.

```python
journal = dk.LocalReplayGateway(
    path=workspace / "private" / "replies.sqlite3",
    profile="freight-rules-v1",
    gateway=gateway,
    retain_responses=True,
)
policy_with_replies = retention.with_changes(model_responses=True)
config = dk.ClientConfiguration(
    base_dir=workspace,
    inference=policy,
    model_gateway=journal,
    retention=policy_with_replies,
)
```

The example authority must separately grant `RETAIN` for a new reply, `READ`
for historical access and `REMOVE` for deletion. To capture the request
separately grant `RETAIN` for `MODEL_REQUEST` and set `model_requests=True`.
Direct adapters outside a client need their own `InferenceAccess` with a
private state directory, policy and current authority. The standalone
journal's explicit response flag selects writes subject to that access.

- Omitted or false `retain_responses` keeps structural receipts only and
  leaves historical bodies untouched and unreadable. A new capture that
  conflicts with storage permission stops before dispatch.
- The same default applies to `LangGraphDiscoveryGateway`, including
  `stages.sqlite3`, `stage-routes.sqlite3`, `schema-stages.sqlite3` and
  `endpoint-decisions.sqlite3`. Scope shadow, resumable omissions and focused
  omission recovery require explicit retention. Checkpoints may contain
  derived sensitive data. Use owner-only local directories and files
  (typically 0700 and 0600) without additional access grants or links.
  Correct existing permissions outside the SDK before retrying.
- For historical read-only recovery, enable the flag, supply current read
  permission and omit **all** providers, including routed and classifier
  providers. Preserve request identity, selected profile and predictor
  identity. [Checkpoint recovery](../../examples/notebooks/README.md#recover-a-staged-request-offline)
  still requires the exact bound snapshot. A journal hit and a checkpoint
  have different identities. An absent, corrupt, removed or denied exact
  reply cannot authorize replacement inference. Only a genuinely new journal
  key with an authorized delegate can dispatch.
- A proven pre-dispatch failure permits corrected work. Treat post-handoff
  timeout, cancellation, lost response or `DispatchUncertainError` as
  unresolved. Cancellation propagates. Reopen the same workspace and private
  journal. Neither `retry_cancelled` nor a larger attempt limit authorizes
  repetition. Preserve the records and reconcile externally. Keep the same
  operation key when reopening standalone extraction. A new key or an omitted
  key can create a separate run. A genuinely new run has a distinct identity.
  For managed discovery, [inspect recovery and record a decision](discovery-and-reconciliation.md#decide-whether-to-repeat-a-request).

For a client, the [dispatch guard](../../src/domain_kernel/discovery/infrastructure/replay/effect_guard.py)
commits a pending operation in the selected database before handoff. This
claim has no expiry. Workers sharing a SQLite file or PostgreSQL schema
see the same claim even if they have different `base_dir` values. No database
transaction stays open during the call. A confirmed local setup refusal
releases the slot. A committed discovery attempt remains charged. Correct the directory permissions and retry
with the same key. An unresolved handoff blocks another send. Standalone
adapters use only their configured private state directory and must share it
across restarts.

## Remove a managed payload

Use a host identity authorized to remove the selected item. Keep the approved
plan and key in the host's protected job record before calling `remove_data`.

```python
inventory = await project.inspect_retained_data(source_revision=capture.revision)
reply = next(
    entry.reference
    for entry in inventory.items
    if entry.category is dk.DataCategory.MODEL_RESPONSE
    and entry.removal_capability is dk.RemovalCapability.REMOVABLE
)
plan = await project.plan_data_removal(targets=(reply,))
print(plan.consequences)
receipt = await project.remove_data(plan=plan, idempotency_key="contract-42-reply-1")
check = await project.verify_data_removal(removal_id=receipt.id)
if not check.verified:
    raise RuntimeError("Reconcile managed copies before marking the job complete.")
try:
    response = await project.replay_response(payload=reply)
except dk.ReplayUnavailableError:
    print("Exact reply unavailable. No provider was called.")
```

Use the same sequence with `MODEL_REQUEST`, `EXTRACTED_TEXT`,
`EVIDENCE_EXCERPT` or `ORIGINAL`. The latter supports an unshared managed
filesystem original. Inspect each copy and read the consequences first.
A journal body can support several citations. To inspect indexed journal
records by run, pass only `run_id=run.id`. Pre-existing unindexed journals,
unbound stores and uncited calls cannot be discovered by this scoped lookup.
Keep the original bindings for recovery.

For a document acquired more than once, the workspace version includes
each matching original-copy intent, even when acquisition times differ.
Removal checks and clears the selected text or excerpts in those records
as well. An authored `STATEMENT` is structural. Removing `EXTRACTED_TEXT`
cannot remove its text or attribution.

The [removal service](../../src/domain_kernel/_removal.py) commits its
audit intent with workspace changes, then updates each private journal or
file separately. An interrupted job may have an intact old copy or an
already unavailable one. Reopen and repeat **the same plan and key**.
Inspect the verified result and residual limitations. Changed bindings,
versions, shared originals and structural records require renewed inspection.
Serialize host writes to affected files during removal. A citation without
another usable copy can raise `EvidenceUnavailableError`. Publication bytes,
source identity, review attribution and independent quotations remain.

This procedure controls logical availability of selected managed payloads.
It does not erase a person, a project, database free space, snapshots,
provider copies or backups. Comprehensive erasure requires separate design
and host handling. Do not infer regulatory compliance from a removal receipt.

## Provision local assets

Set `parsers.documents` and use `local_processing.asset_root`,
`document_parser_version` and `tokenizer_path` for a pinned document profile.
The parser fingerprint includes the selected package versions, supplied
model digests and chunking settings. Provision approved files outside the
processing run. Hybrid chunking requires the verified `o200k_base` vocabulary.
Missing or substituted data raises `MissingCapabilityError`. Restore the
approved files and repeat the original operation. There is no automatic
tokenizer download or provider switch. A separately chosen hierarchical
profile has a different identity. The host must protect assets from concurrent
replacement and isolate arbitrary extensions.

The [document example](../../examples/config/document-intake.md#provision-assets-and-isolate-work)
shows how to preflight the reviewed hybrid vocabulary and recover a missing
file. Only approved local assets may be used. The SDK stops and reaps its
parser process on timeout or cancellation. The host still controls filesystem
permissions, network egress, process and memory limits, writable scratch,
asset replacement, application logs and non-SDK caches. Filenames, sheet and
section labels, column names and citation coordinates can reveal information
even when retention excludes the original and parsed body.

The current RDFLib adapter runs the selected Python interpreter in isolated
mode with an empty environment and a finite loader timeout. Approved local
imports and contexts must be available. Do not resolve an IRI over the network.
The existing loader and explicit host reasoner have their own limits.

### Reserved profile for the optional reasoning worker

[OwlStruct exchange](https://github.com/prague-engineering/domain-kernel/issues/120)
and the [private SABRINA worker](https://github.com/prague-engineering/domain-kernel/issues/123)
are pending. No worker measurements are claimed here. The approved targets
are CPython 3.13 and 3.14 on Linux x86-64 glibc 2.28+ and macOS 14+ arm64.
Structural import and export use pinned local inputs without inference or
reasoning. An explicit reasoning task must use the private pinned executable,
ignore ambient credentials, overrides, plugins and import paths, and refuse
ROBOT, OWLAPI or downloads as fallbacks. Require sanitized output, cancellation,
child termination and temporary-file cleanup.

| Default | Boundary to measure for #123 |
|---|---|
| 60 seconds | One monotonic deadline from admission through conversion, consistency and query. Reaching it times out. |
| 512 MiB | Peak concurrent resident memory of the owned process tree, excluding the host |
| 64 MiB | All supplied document and resource payloads, imports, query and temporary facts |
| 256 | Total parsed documents and supplied resources |
| 1,000,000 | Materialized input statements |
| 1,000,000 | Independently counted inferred and unsatisfiable entries |
| 16 MiB | Aggregate bytes on all output channels and files before decoding or truncation, counting a shared channel once |

MiB is 1,048,576 bytes. Non-time bounds admit equality. Each setting may be
disabled independently using `None` in the future worker profile. A tighter
host ceiling still applies and an undisclosed ceiling stays unknown. Preserve
isolation and sanitation even with all seven disabled. Disabling time or
memory can allow indefinite work or resource exhaustion. Repeat measurements
with actual runtimes in [#99](https://github.com/prague-engineering/domain-kernel/issues/99).
