---
schema_version: 1
id: dk1-011-discovery-history-62408739
type: verification
created_at: "2026-12-29T11:57:40Z"
producer:
  skill: application-verification
subject:
  work_id: DK1-011
  base_revision: 8428a58f2ea85988798d412645ae9f08fd40432f
  change_reference: "sha256:62408739446393559408d2ade3ee0a3f7d5300ec7eaacede64e8a74de12c4115"
  workspace_state: dirty
tags: [discovery, sqlite, postgresql, recovery, retention, installed-consumer]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/84"}
  - {kind: decision, ref: "https://github.com/prague-engineering/domain-kernel/issues/76#issuecomment-8179663826"}
  - {kind: record, ref: docs/evidence/dk1-004-workspace-ownership.md}
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/86"}
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/85"}
evidence:
  - {kind: contract, ref: docs/architecture/discovery-and-reconciliation.md}
  - {kind: contract, ref: docs/architecture/data-handling.md}
  - {kind: contract, ref: docs/architecture/persistence-and-reliability.md}
  - {kind: test, ref: tests/support/discovery/receipt_oracle.py}
  - {kind: test, ref: tests/integration/discovery/test_discovery_intent.py}
  - {kind: test, ref: tests/integration/discovery/test_managed_receipts.py}
  - {kind: test, ref: tests/integration/discovery/test_attempt_recovery.py}
  - {kind: test, ref: tests/integration/discovery/test_discovery_history.py}
  - {kind: test, ref: tests/integration/discovery/test_connected_pipeline.py}
---

# DK1-011 discovery request history

A developer at a delivery depot can reopen a timed-out run, identify completed steps and
count the possible sends without invoking a provider. The
[inspection example](../architecture/discovery-and-reconciliation.md#inspect-a-possible-send)
shows how to follow a step to its invocation, request and last attempt.

This record covers [#84](https://github.com/prague-engineering/domain-kernel/issues/84)
as updated on 26 December 2026 at 15:06:35 UTC. Its reviewed Markdown had
SHA-256 `bcd9ebc05a7f978808e25e487982a508790b5a08f50a0bd4e7ffea9bfa3faa4b`.
The change reference identifies the source, tests, manifests, architecture
and notebook used for verification. Exclude this report to reproduce the
digest on the corresponding candidate.

```sh
git diff --binary 8428a58f2ea85988798d412645ae9f08fd40432f HEAD -- ':!docs/evidence' | shasum -a 256
```

[The retention decision](https://github.com/prague-engineering/domain-kernel/issues/76#issuecomment-8179663826)
and [the final ownership checks](dk1-004-workspace-ownership.md) apply.
The latter include the corrections in
[#131](https://github.com/prague-engineering/domain-kernel/pull/131) and
[#132](https://github.com/prague-engineering/domain-kernel/pull/132).
The [restored-work hold](../architecture/persistence-and-reliability.md#discovery-attempts-in-ws-1)
still applies. The reader uses the SDK invocation ID and voluntary report
from [#86](https://github.com/prague-engineering/domain-kernel/issues/86).

## Compare the receiver with the installed SDK

The [recording transport][transport] accepted only synthetic loopback
requests. The managed profile selected `depot`. The LiteLLM profile selected
`openai/depot`. Each test captured the compact frame before mapping and the
bytes received over TCP. An [independent encoder][oracle] recomputed the
ordered commitments from those inputs, the selected settings and the
fixture's local key. It checked the reported key version and the final
transport, messages, schema and envelope separately. The key stays private.
The published [vectors][vectors] give exact, reproducible lengths without a key.

On each of Python 3.13.12 and 3.14.3, the receiver counted 62 handoffs
under 20 invocations and 56 logical requests. All 62 transport comparisons
matched. There were 40 successful and 22 invalid outcomes on each version.
The managed draft had 7,957 bytes and the LiteLLM draft had 8,012 bytes
in the unchanged control. The added schema field raised those observations
to 7,997 and 8,052 bytes. Both retries of that changed draft preserved the
respective body. These are measurements of the fixture with its temporary
IDs and deployment settings. Recompute lengths and commitments from each
run's own inputs.

| Controlled change after the invalid draft | Requests per invocation | Attempt ordinals in receiver order | Observed correspondence |
|---|---:|---|---|
| Retry unchanged | 2 | 1, 2, 1 | Same draft request and bytes. The last call reviewed the graph. |
| Add one trailing schema byte | 3 | 1, 1, 1 | Exact schema changed. The parsed HTTP body stayed equal. |
| Add a schema field and retry that change | 3 | 1, 1, 2, 1 | Changed schema and mapped bytes. The changed request had two attempts. |
| Add an ordinal to visible context | 3 | 1, 1, 1 | Both the request and its mapped bytes changed. |
| Append whitespace to the HTTP envelope | 2 | 1, 2, 1 | Only the transport commitment changed on retry. |
| Change mapped instructions, stage instructions, context order, settings or evidence order separately | 3 each | 1, 1, 1 | Each effective change created its own request. |

The first invalid draft occupied 12 UTF-8 bytes. The receiver reported
model `reported`, snapshot `release-2026`, zero input tokens, nine output
tokens, nine total, two reasoning, zero cached and four cache-write tokens.
It reported a cache miss. Missing fields on the next attempt remained
unknown. An interrupted HTTP entity exposed at least 19 bytes and no exact
output count. The byte ceiling applied to the output, independently of
the configured token limit.

The [recovery checks][recovery] used two completed source steps. After
stopping the worker before reservation the independent counter was zero.
At adapter entry it was one and the other client could already read the
same possible attempt. After response capture the persisted usage remained
readable. [Fresh processes][process] compared the two subsequent reads on
each storage backend with capture disabled and enabled. A failed reservation
and a lost commit reply both produced zero entries. Only the lost reply
left a committed reservation. A separate [takeover][takeover] changed
the writer grant while the original invocation and its evidence survived.

## Receipt inputs for DK1-012

Read a single `DiscoveryHistory.version` and merge both step sequences by
`order` and `id`. Correlate the run, invocation ID and issuance with each
logical request, stage, pass, provider and policy. Use the ordered
`reservation_ids` and the matching attempts. Each attempt supplies the
ordinal, predecessor, lease generation, trigger, UTC start, observed end,
monotonic duration, outcome, uncertainty, byte ceiling, measured lengths,
provider report and current replay availability. A missing header leaves
a gap. A journal read refers to a prior attempt. A custom reader can have
opaque internal effects and one separate parent report.

The [fenced writer][writer] records a possible dispatch before handoff.
These facts support [#85](https://github.com/prague-engineering/domain-kernel/issues/85).
They confer no retry authority and establish no charge. The test for
[controlled custom execution][reader] exercises the existing coordinated
proposal owner. Selection through future [#87](https://github.com/prague-engineering/domain-kernel/issues/87)
syntax, budget enforcement, external billing and live provider behavior
are **NOT_APPLICABLE** to this revision. The deferred passage control
supplies a prior omission window at the source checkpoint because the
current compact reader does not originate those windows. The separate
[document capture check][docling] uses actual deferred parser output.

## Reproduce the checks

The commands below use the repository defaults in a fresh checkout. Set
`DK_TEST_POSTGRES_DSN` to a disposable server that permits private test
schemas. Use an owned local temporary directory without symlinked parents
for the maintenance tests. The checks used file-backed SQLite and
PostgreSQL 18.6. No paid inference or customer data was used.

```sh
pnpm install --frozen-lockfile
pnpm python:prepare
export LITELLM_LOCAL_MODEL_COST_MAP=True
mkdir -p local/dk1-011
export DK_TEST_VOCABULARY="$PWD/local/dk1-011/o200k_base.tiktoken"
uv run --locked --no-sync python -m development.consumer_install.vocabulary "$DK_TEST_VOCABULARY"
uv run --locked --no-sync python -c 'from pathlib import Path; from development.consumer_install.vocabulary import provision_vocabulary; provision_vocabulary(root=Path("local/dk1-011"))'
export TIKTOKEN_CACHE_DIR="$PWD/local/dk1-011/vocabulary"
pnpm check:sdk --env-mode=loose --force
pnpm check:notebook --env-mode=loose --force
pnpm --filter @domain-kernel/docs exec playwright install chromium
pnpm check:docs --env-mode=loose --force
(
    export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
    uv sync --locked --group notebook --group notebook-frontend --extra documents --extra ontology
    pnpm --filter @domain-kernel/docs exec playwright test --config playwright.notebook.config.ts
)
pnpm python:prepare
pnpm check:tlc
uv run --locked pre-commit run --all-files
uv build --no-sources --out-dir local/dk1-011/dist
```

For each supported Python version, use a fresh installed environment.
The project stays out of that environment until the built wheel is present.
The core check also exercises a separate source installation and the public
API inventory. Run the following in a subshell for each version, setting
`version` to `3.13` or `3.14`.

```sh
uv run --locked --no-sync python -m development.package_checks --python "$version" \
    --wheel local/dk1-011/dist/*.whl --source local/dk1-011/dist/*.tar.gz --core-only
export UV_PROJECT_ENVIRONMENT="$PWD/local/dk1-011/installed-$version"
uv sync --locked --no-install-project --python "$version" --group dev \
    --extra postgres --extra inference --extra discovery-workflow --extra ontology --extra linkml
py="$UV_PROJECT_ENVIRONMENT/bin/python"
uv pip install --no-deps --python "$py" local/dk1-011/dist/*.whl
"$py" -I -c 'import domain_kernel as dk, sys; from pathlib import Path; p=Path(dk.__file__).resolve(); assert p.is_relative_to(Path(sys.prefix).resolve()) and p.with_name("py.typed").exists()'
"$py" -I -m pytest -q --tb=short \
    tests/unit/discovery/test_execution_framing.py \
    tests/unit/discovery/test_receipt_measurements.py \
    tests/integration/discovery/test_discovery_intent.py \
    tests/integration/discovery/test_discovery_history.py \
    tests/integration/discovery/test_managed_receipts.py \
    tests/integration/discovery/test_attempt_recovery.py \
    tests/integration/discovery/test_discovery_lease_takeover.py \
    tests/integration/discovery/test_connected_pipeline.py \
    tests/integration/discovery/test_checkpoint_integrity.py \
    tests/integration/discovery/test_discovery_recovery.py \
    tests/integration/discovery/test_schema_discovery.py::test_two_outstanding_sources_remain_distinct_after_reopen \
    tests/integration/discovery/test_schema_discovery.py::test_public_discovery_enforces_the_response_byte_boundary \
    tests/integration/discovery/test_schema_discovery.py::test_question_led_review_reopens_only_a_grounded_missing_link \
    tests/integration/sdk/test_maintenance.py::test_restored_receipts_need_no_private_key_or_reader \
    tests/integration/sdk/test_database_compatibility.py \
    tests/integration/shared/infrastructure/test_postgresql.py \
    tests/unit/shared/infrastructure/test_workspace_format.py \
    tests/integration/sources/test_docling_sources.py::test_discovery_resumes_deferred_capture_and_keeps_full_pages
```

The core checks passed for the wheel and source archive on Python 3.13.12
and 3.14.3. The 64 changed SDK source files matched both distributions
byte for byte. On each interpreter the installed wheel passed 262 tests.
Eight PostgreSQL checks skipped their SQLite parameters. Matching each
case by name confirmed that all eight ran and passed on PostgreSQL.

Ruff, BasedPyright and the all-files pre-commit check passed. During development
the original deferred-document control exposed a processing mismatch.
The [new controls][deferred] also failed before the correction and
passed afterwards on both databases. The [existing page check][pages]
passed with the same completed revision. A shape preview exceeded its
parser budget under load on an earlier wheel. Both shape cases passed
on the tested wheel under the original 2,500 ms limit.

All six notebook checks passed, including a restart with zero new calls.
All eight uncached documentation tasks, six site browser tests and four
JupyterLab and Notebook scenarios passed. The local browser runs used
the same tests with the pinned full Chromium on private ports. The
headless shell did not schedule the callbacks needed to load the site.
An earlier notebook restart and two frontend tours exceeded their limits
during simultaneous suites. They passed in separate runs with the
original deadlines and numerical thread counts limited to one.

The [lease model](../../tests/formal/discovery_lease/) explored 15 generated
states, 11 distinct, with none left. Disabling the original-save guard
exposed the expected `NoOriginalSaveAfterTakeover` violation. This bounded
check covers the modeled two-writer ordering. The database and transport
observations above exercise the SDK implementation.

## Acceptance observations

Each row reports the local checks. The requirement numbers in the second
column refer to the groups below. The independent assessments, GitHub
checks and integration result belong to the implementation pull request.

| Check | REQ groups | GE-117 | Observation | Evidence |
|---|---|---|---|---|
| AC-01 | 01 | PASSED | The typed job intent matched the independent calculator for the two-source inventory and equivalent option forms. | [processing][processing], [approvals][approvals], [oracle][oracle] |
| AC-02 | 01–02 | PASSED | Concurrent and repeated starts recovered one job. Each conflicting submission stopped before transport. Experiment and continuation used distinct lineage. | [experiments][experiments], [competing][competing], [scope][scope] |
| AC-03 | 03–04 | PASSED | A separate TCP receiver matched the three deliveries for a malformed draft, retry and whole-graph review to actual SDK frames. Both profiles used stage instructions different from the run prompt. | [handoff][handoff], [oracle][oracle] |
| AC-04 | 03–04 | PASSED | A one-byte schema edit changed logical identity even when the JSON mapping removed that difference. Changing a schema field changed both identities. An equivalent serialization changed only the transport digest. | [handoff][handoff], [reuse][reuse] |
| AC-05 | 03, 05 | PASSED | Owner, issuance, pass, attempt ordinal, predecessor and grant survived recovery. Writer takeover never created a second provider entry. The calibrated probe saw no active transaction during execution. | [takeover][takeover], [fence][fence], [transactions][transactions] |
| AC-06 | 05–06 | PASSED | Zero calls followed both marker failures. Killing a worker after entry preserved one possible call without a fabricated finish, charge or usage. Error and size states survived inspection. | [reservation][reservation], [interruptions][interruptions], [outcomes][outcomes], [limits][limits] |
| AC-07 | 06–07 | PASSED | The first receiver report contained zero input tokens, nine output tokens, two reasoning tokens and a cache miss. Missing fields on the next reply remained unknown. | [outcomes][outcomes], [measure][measure] |
| AC-08 | 08 | PASSED | Each capture category required separate authority. Removing either body revoked exact replay. History and the other body remained available under their own permissions. | [removal][removal], [authority][authority], [handling][handling] |
| AC-09 | 09 | PASSED | The SDK recorded the descriptor and safety declaration before control passed to the reader. A matching report stayed on its parent. Foreign and altered reports failed. | [declaration][declaration], [reports][reports], [scenario][scenario] |
| AC-10 | 05–10 | PASSED | Separate processes agreed before termination and on two later opens. Completed sources, uncertainty and availability stayed attributable without another call. | [process][process], [interruptions][interruptions], [missing][missing] |
| AC-11 | 01–10 | PASSED | The owning storage, checkpoint, lease, journal and discovery checks exercised both databases and the installed SDK. The private key stayed outside the relational backup. Portable wire version 2.0 was unchanged. | [restore][restore], [sqlite][sqlite], [postgres][postgres], [writer][writer] |

## Requirement coverage

Each listed identifier has the observation, evidence and status in its row.
The observations cover the registered DK1-011 scope at the issue revision above.

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-01.1, REQ-01.1.1, REQ-01.1.2, REQ-01.1.3 | PASSED | Changing scope or revising an approved definition changed the binding. Pending alignment alone allowed the identical job to reopen. | [approvals][approvals], [scope][scope] |
| REQ-01.2, REQ-01.2.1, REQ-01.2.2, REQ-01.2.3, REQ-01.2.4, REQ-01.2.5, REQ-01.2.6, REQ-01.2.7 | PASSED | Two PDF fixtures, alternate page selections, ordered questions, instructions, strategy, options and delivery policy matched the independent input frame. Equivalent options matched. A completed deferred capture kept the original intent and pinned its own processing. | [processing][processing], [profiles][profiles], [deferred][deferred], [pages][pages], [oracle][oracle] |
| REQ-01.3, REQ-01.4, REQ-01.5 | PASSED | Null, empty, zero, UTF-8 and shifted field boundaries gave distinct frames. Only object-key iteration order was immaterial. | [vectors][vectors], [frame][frame] |
| REQ-02.1, REQ-02.2, REQ-02.4, REQ-02.5, REQ-02.6 | PASSED | Two simultaneous clients and an acknowledgment loss returned one run. A different project established its own run. Changed inputs produced a conflict with no extra calls or overwritten intent. | [competing][competing], [profiles][profiles], [intent][intent] |
| REQ-02.3, REQ-02.3.1, REQ-02.3.2, REQ-02.7, REQ-02.8, REQ-02.9, REQ-02.10, REQ-02.11 | PASSED | An inspected parent linked only the fresh experiment. A retry that omitted or changed the link failed. Foreign and inaccessible parents were rejected. The unlinked control and experiment read all spans and omitted the old proposal. Continuation retained the original prompt and read only deferred material. | [experiments][experiments], [scope][scope], [model][model] |
| REQ-03.1, REQ-03.2, REQ-03.2.1, REQ-03.2.2, REQ-03.2.3, REQ-03.2.4, REQ-03.2.5, REQ-03.2.6, REQ-03.2.7, REQ-03.2.8, REQ-03.2.9, REQ-03.2.10 | PASSED | The independently recorded stage inputs reproduced the issuance-bound request, including exact schema, ordered context and evidence, pass, output settings, profile and policy. A targeted pass kept the review stage and reader. | [oracle][oracle], [handoff][handoff], [repair][repair] |
| REQ-03.3, REQ-03.4, REQ-03.5, REQ-03.6, REQ-03.7, REQ-03.8 | PASSED | Retry, review and correction preserved the namespace. New work acquired a new one. Foreign witness and local references failed separately. Takeover changed the writer without replacing the issuance. | [reports][reports], [takeover][takeover], [repair][repair] |
| REQ-03.9, REQ-03.10, REQ-03.11 | PASSED | Each significant variation failed when assigned the original ID. The original request remained unchanged. The independent encoder reproduced framed lengths and field ordering. | [reuse][reuse], [frame][frame], [oracle][oracle] |
| REQ-03.12, REQ-03.13 | PASSED | A pure retry kept the model input and logical ID. Deliberately exposing an ordinal, changing the requested answer format or changing the mapped instructions changed logical identity. | [handoff][handoff] |
| REQ-04.1, REQ-04.2, REQ-04.3, REQ-04.4, REQ-04.5, REQ-04.6, REQ-04.7 | PASSED | The loopback receiver matched the final body, mapped messages, response format and client request ID on both adapters. Equivalent serialization changed the transport digest alone. Host transport and provider-side changes stayed unknown. | [handoff][handoff], [oracle][oracle], [history][history] |
| REQ-04.8, REQ-04.9 | PASSED | An old ordinal-bearing v2 entry reopened with its exact input. The new coordinated call used its own entry and left the original readable. | [historical][historical] |
| REQ-05.1, REQ-05.2, REQ-05.2.1, REQ-05.2.2, REQ-05.2.3, REQ-05.2.4, REQ-05.2.5, REQ-05.2.6, REQ-05.3 | PASSED | Each possible send had a distinct ID, matching run, invocation, issuance, stage, trigger, profile and grant. The repeat linked ordinal two to its predecessor. The new lease had a different generation. | [handoff][handoff], [repair][repair], [recovery][recovery] |
| REQ-05.4, REQ-05.5, REQ-05.6, REQ-05.7, REQ-05.8, REQ-05.9 | PASSED | Recovery reused the original invocation. New work linked its preceding invocation. A validated journal read and cached timeout or truncation added no send. The earlier attempts remained unchanged. | [replay][replay], [history][history], [outstanding][outstanding] |
| REQ-05.10, REQ-05.11 | PASSED | A deliberately held transaction activated the probe. No SDK transaction remained at the HTTP or independent reader barrier. A second writer committed unrelated work at each barrier. | [transactions][transactions], [fence][fence], [declaration][declaration] |
| REQ-05.12, REQ-05.13, REQ-05.14, REQ-05.15 | PASSED | Rollback and a lost commit reply produced zero transport entries. Only the durable reservation survived a lost reply. The original writer could not commit after expiry and takeover. A live adapter entry already had a committed marker. | [reservation][reservation], [takeover][takeover], [writer][writer] |
| REQ-06.1, REQ-06.1.1, REQ-06.1.2, REQ-06.1.3, REQ-06.1.4, REQ-06.1.5, REQ-06.1.6, REQ-06.1.7, REQ-06.7 | PASSED | Recorded success, validation failure, length stop, timeout, cancellation, delivery error and process death matched independent counts. Unresolved delivery remained uncertain. | [outcomes][outcomes], [recovery][recovery], [history][history] |
| REQ-06.2, REQ-06.2.1, REQ-06.2.2, REQ-06.2.3, REQ-06.2.4, REQ-06.8, REQ-06.9, REQ-06.10 | PASSED | The 12-second UTC advance and 125-millisecond monotonic interval remained independent. Loss of the process left the end and duration unknown. Complete bodies matched their keyed identities. | [clock][clock], [measure][measure], [oracle][oracle] |
| REQ-06.3, REQ-06.3.1, REQ-06.3.2, REQ-06.3.3, REQ-06.4, REQ-06.5, REQ-06.6 | PASSED | An exact output at 524,288 bytes was within the configured boundary. One byte more produced an oversize attempt without a saved rejected body. A partial HTTP entity gave a lower bound. No observed bytes gave no count. | [limits][limits], [oversize][oversize], [measure][measure], [outcomes][outcomes] |
| REQ-07.1, REQ-07.1.1, REQ-07.1.2, REQ-07.1.3, REQ-07.1.4, REQ-07.1.5, REQ-07.1.6, REQ-07.1.7, REQ-07.1.8 | PASSED | The reported model and snapshot differed from the deployment. Input, output, total, reasoning, cached and cache-write tokens and cache hits preserved each supplied value, including zero and false. | [measure][measure], [outcomes][outcomes] |
| REQ-07.2, REQ-07.3, REQ-07.4, REQ-07.5 | PASSED | A later missing report stayed unknown. The non-success HTTP response retained usage. An interrupted capture preserved its earlier usage. The configured name never filled a missing model. | [outcomes][outcomes], [interruptions][interruptions], [measure][measure] |
| REQ-08.1, REQ-08.1.1, REQ-08.1.2, REQ-08.3, REQ-08.4, REQ-08.5, REQ-08.6 | PASSED | Default capture omitted both bodies. Explicit capture allowed both. Separate removal in both orders revoked exact availability while preserving structural facts and the other body. | [removal][removal], [replay][replay], [authority][authority] |
| REQ-08.2, REQ-08.2.1, REQ-08.2.2, REQ-08.2.3, REQ-08.2.4, REQ-08.2.5, REQ-08.7 | PASSED | Independent checks used the original protected key version and public commitments. Switched bodies failed verification. Missing keys restricted access. Synthetic credential and raw markers stayed out of diagnostics and structural history. | [authority][authority], [oracle][oracle], [transport][transport], [handling][handling] |
| REQ-09.1, REQ-09.1.1, REQ-09.1.2, REQ-09.2, REQ-09.5, REQ-09.6, REQ-09.7 | PASSED | The reader ran through the SDK owner with an independent implementation. Its own internal calls stayed opaque. Only voluntarily routed SDK calls gave per-attempt observations. | [reports][reports], [scenario][scenario], [owner][owner] |
| REQ-09.3, REQ-09.4, REQ-09.8, REQ-09.9, REQ-09.10, REQ-09.15 | PASSED | Safe, unsafe, unknown and absent declarations retained their source. Failures preserved the SDK observations. No declaration caused an automatic second invocation. | [declaration][declaration], [scenario][scenario] |
| REQ-09.11, REQ-09.12, REQ-09.13, REQ-09.14, REQ-09.16, REQ-09.17 | PASSED | One accepted parent report declared 19 requests, zero input, missing output and zero elapsed seconds. Two SDK requests and three observed attempts remained separate. Repeated, changed and foreign returns were distinguished. | [reports][reports], [scenario][scenario] |
| REQ-10.1, REQ-10.1.1, REQ-10.1.2, REQ-10.1.3, REQ-10.1.4, REQ-10.2, REQ-10.7, REQ-10.13, REQ-10.14 | PASSED | Two independent processes reopened each interrupted run. Stable links, orders and counts survived disabled retention, removal and restricted access. Reads left the same saved revision with no reader or provider entry. | [interruptions][interruptions], [process][process], [history][history] |
| REQ-10.3, REQ-10.4, REQ-10.5, REQ-10.6, REQ-10.9 | PASSED | WS-1 owns the changed run. Incompatible family and database versions refused writes. Restoring a backup preserved receipts without the private key. The run writer retained the existing lease, checkpoint, operation and journal owners. | [sqlite][sqlite], [postgres][postgres], [restore][restore], [writer][writer], [family][family], [contract][contract] |
| REQ-10.8 | PASSED | Nine published benign frames give exact byte counts. An independent encoder reproduced the values, with separate input and exact byte domains. | [vectors][vectors], [frame][frame], [oracle][oracle] |
| REQ-10.10, REQ-10.11, REQ-10.12 | PASSED | Two source completions preceded the interrupted request. Two outstanding source operations kept separate identities. A missing marker differed from a proven lack of reservations. Admission, alignment, deferred coverage and outstanding checks remained visible. | [missing][missing], [checkpoint][checkpoint], [outstanding][outstanding], [deferred][deferred] |

[intent]: ../../tests/integration/discovery/test_discovery_intent.py
[model]: ../../src/domain_kernel/modeling/api/model.py
[oracle]: ../../tests/support/discovery/receipt_oracle.py
[vectors]: ../../docs/architecture/discovery-and-reconciliation.md#reproduce-a-discovery-fingerprint
[frame]: ../../tests/unit/discovery/test_execution_framing.py
[recovery]: ../../tests/integration/discovery/test_attempt_recovery.py
[transport]: ../../tests/integration/discovery/test_managed_receipts.py
[takeover]: ../../tests/integration/discovery/test_discovery_lease_takeover.py
[reader]: ../../tests/integration/discovery/test_connected_pipeline.py
[history]: ../../tests/integration/discovery/test_discovery_history.py
[transactions]: ../../tests/support/discovery/transaction_observation.py
[writer]: ../../src/domain_kernel/discovery/application/services/execution_writer.py
[measure]: ../../tests/unit/discovery/test_receipt_measurements.py
[handling]: ../../docs/architecture/data-handling.md#protect-discovery-receipts
[scenario]: ../../tests/support/discovery/reader_scenario.py
[owner]: ../../src/domain_kernel/discovery/api/proposal_invocation.py
[process]: ../../tests/support/discovery/receipt_process.py
[sqlite]: ../../tests/integration/sdk/test_database_compatibility.py
[postgres]: ../../tests/integration/shared/infrastructure/test_postgresql.py
[checkpoint]: ../../tests/integration/discovery/test_checkpoint_integrity.py
[docling]: ../../tests/integration/sources/test_docling_sources.py
[family]: ../../src/domain_kernel/shared/infrastructure/persistence/workspace_format.py
[contract]: ../../docs/architecture/persistence-and-reliability.md#discovery-attempts-in-ws-1
[approvals]: ../../tests/integration/discovery/test_discovery_intent.py#L117-L128
[processing]: ../../tests/integration/discovery/test_discovery_intent.py#L312-L463
[profiles]: ../../tests/integration/discovery/test_discovery_intent.py#L592-L611
[deferred]: ../../tests/integration/discovery/test_discovery_intent.py#L638-L708
[experiments]: ../../tests/integration/discovery/test_discovery_intent.py#L150-L245
[scope]: ../../tests/integration/discovery/test_discovery_intent.py#L528-L589
[reuse]: ../../tests/integration/discovery/test_discovery_intent.py#L466-L525
[competing]: ../../tests/integration/discovery/test_attempt_recovery.py#L120-L143
[clock]: ../../tests/integration/discovery/test_attempt_recovery.py#L420-L471
[interruptions]: ../../tests/integration/discovery/test_attempt_recovery.py#L261-L266
[reservation]: ../../tests/integration/discovery/test_attempt_recovery.py#L38-L101
[outcomes]: ../../tests/integration/discovery/test_managed_receipts.py#L169-L232
[handoff]: ../../tests/integration/discovery/test_managed_receipts.py#L436-L523
[fence]: ../../tests/integration/discovery/test_managed_receipts.py#L526-L582
[limits]: ../../tests/integration/discovery/test_schema_discovery.py#L286-L316
[repair]: ../../tests/integration/discovery/test_schema_discovery.py#L460-L502
[outstanding]: ../../tests/integration/discovery/test_schema_discovery.py#L1709-L1755
[historical]: ../../tests/integration/discovery/test_discovery_history.py#L305-L355
[removal]: ../../tests/integration/discovery/test_discovery_history.py#L102-L156
[authority]: ../../tests/integration/discovery/test_discovery_history.py#L160-L250
[oversize]: ../../tests/integration/discovery/test_discovery_history.py#L253-L302
[declaration]: ../../tests/integration/discovery/test_connected_pipeline.py#L633-L664
[reports]: ../../tests/integration/discovery/test_connected_pipeline.py#L668-L704
[missing]: ../../tests/integration/discovery/test_checkpoint_integrity.py#L331-L365
[restore]: ../../tests/integration/sdk/test_maintenance.py#L1051-L1083
[pages]: ../../tests/integration/sources/test_docling_sources.py#L389-L443
[replay]: ../../tests/integration/discovery/test_attempt_recovery.py#L345-L417
